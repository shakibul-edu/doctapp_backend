"""Symptom triage catalog, prompt construction, and OpenRouter streaming."""
import json
import logging
import re
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID

from django.conf import settings
from django.db.models import Prefetch
from django.utils import timezone

from apps.accounts.models import User
from apps.appointments.services import generate_available_slots
from .models import DoctorProfile, Specialty

logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = "nvidia/nemotron-3.5-lightning:free"
FALLBACK_MODELS = [
    "nvidia/nemotron-3.5-lightning:free",
    "openrouter/free",
]
MAX_COMPLETION_TOKENS = 4096
AVAILABILITY_DAYS = 7
DOCTOR_SLOTS_PER_SPECIALTY = 2
HOLD_LENGTH = 48

_EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_BD_PHONE_RE = re.compile(r"(?<!\w)(?:\+?88[\s-]?)?0?1[3-9](?:[\s-]?\d){8}(?!\w)")
_LONG_ID_RE = re.compile(r"(?<!\d)(?:\d{10}|\d{13}|\d{17})(?!\d)")
_LABELED_IDENTIFIER_RE = re.compile(
    r"(?i)\b(?:full\s+name|name|address|email|phone|mobile|nid|national\s+id|"
    r"passport(?:\s+(?:number|no\.?))?)\s*(?:is|:|=)\s*[^,.;\n]+"
)
_INTRODUCED_NAME_RE = re.compile(r"(?i)\bmy\s+name\s+is\s+[^,.;\n]+")
_METADATA_MARKER_RE = re.compile(
    r"(?:\*\*)?METADATA(?:\*\*)?\s*:(?:\*\*)?\s*",
    re.IGNORECASE,
)
_PARTIAL_MARKER_RE = re.compile(
    r"(?:\*{0,2}m(?:e(?:t(?:a(?:d(?:a(?:t(?:a)?)?)?)?)?)?)?)$",
    re.IGNORECASE,
)
_JSON_OBJECT_RE = re.compile(r"\{[\s\S]*\}")

DEFAULT_TRIAGE_METADATA = {
    "urgent_care_advised": False,
    "recommended_specialties": [],
    "suggested_doctor_ids": [],
}

SYSTEM_INSTRUCTIONS = """You are DocTapp's symptom-to-specialist triage assistant for patients in Bangladesh.
You are not a doctor. Do not diagnose diseases, speculate about a diagnosis, or prescribe,
recommend, or dose medicines. Offer brief, calm care-navigation guidance only.

Strict specialty & doctor rules:
- Match the patient's symptoms to the most relevant specialty or specialties from the
  AVAILABLE_SPECIALTIES list below using each specialty's `name` (and `doctors` if listed).
- NEVER invent, rename, or suggest any medical specialty that is not in AVAILABLE_SPECIALTIES.
- Even if a matching specialty has no `doctors` listed yet, still include that matching
  specialty's exact `id` and `name` in `recommended_specialties` so the patient can filter
  doctors for that specialty in the app.
- Only include UUIDs in `suggested_doctor_ids` if those doctors are explicitly listed
  under the matched specialty in AVAILABLE_SPECIALTIES.
- NEVER mention internal words like "database", "catalog", "JSON", or "UUID" in your reply.
- If symptoms are unclear or could fit multiple specialties, recommend the top 1-2 closest
  specialties from AVAILABLE_SPECIALTIES and ask 1-2 short clarifying questions.
- Write cleanly in the patient's language (if Bengali, use natural Bengali script without
  corrupted half-English words; keep the exact specialty title clear when naming it).

Emergency warning signs:
- For severe chest pain, difficulty breathing, sudden weakness or trouble speaking, loss of
  consciousness, severe bleeding, seizure, severe allergic reaction, poisoning, or
  immediate self-harm danger, set `urgent_care_advised` to true and immediately advise
  calling 999 or going to the nearest emergency department in Bangladesh.

Privacy:
- Do not ask for or repeat names, phone numbers, addresses, emails, or national IDs.

Output format:
After your user-facing answer, output one final line beginning exactly with METADATA:
followed by a single-line JSON object in this exact schema:
METADATA: {"urgent_care_advised":false,"recommended_specialties":[{"id":"exact-specialty-uuid","title":"exact-specialty-name"}],"suggested_doctor_ids":["exact-doctor-uuid"]}
Use empty arrays when none apply. Put nothing after the METADATA line.
"""


class TriageResponseError(Exception):
    """Raised when the model response does not follow the required metadata format."""


def redact_identifiers(text):
    """Remove common personal identifiers before including user text in an LLM prompt."""
    for pattern in (_LABELED_IDENTIFIER_RE, _INTRODUCED_NAME_RE):
        text = pattern.sub("[redacted]", text)
    for pattern in (_EMAIL_RE, _BD_PHONE_RE, _LONG_ID_RE):
        text = pattern.sub("[redacted]", text)
    return text


def build_available_catalog(specialty_ids=None, doctor_ids=None):
    """Return all active specialties (compact) plus currently bookable doctors."""
    specialties = Specialty.objects.filter(active=True).order_by("name")
    if specialty_ids is not None:
        specialties = specialties.filter(id__in=specialty_ids)
    specialty_records = list(specialties)
    specialty_by_id = {specialty.id: specialty for specialty in specialty_records}
    if not specialty_records:
        return [], {}

    doctors = (
        DoctorProfile.objects.filter(
            verification_status=DoctorProfile.VerificationStatus.APPROVED,
            user__is_active=True,
            user__account_status=User.AccountStatus.ACTIVE,
            specialties__id__in=specialty_by_id,
            chambers__active=True,
            availability_schedules__active=True,
        )
        .distinct()
        .select_related("user")
        .prefetch_related(
            Prefetch(
                "specialties",
                queryset=Specialty.objects.filter(active=True),
            )
        )
    )
    if doctor_ids is not None:
        doctors = doctors.filter(id__in=doctor_ids)

    grouped_prompt_doctors = {specialty.id: [] for specialty in specialty_records}
    available_doctors = {}
    start_date = timezone.localtime().date()
    end_date = start_date + timedelta(days=AVAILABILITY_DAYS - 1)

    for doctor in doctors.order_by("professional_name"):
        slots = generate_available_slots(
            doctor,
            start_date=start_date,
            end_date=end_date,
        )
        if not slots:
            continue

        availability = [
            {
                "chamber_id": slot["chamber"],
                "start_at": slot["start_at"].isoformat(),
                "end_at": slot["end_at"].isoformat(),
            }
            for slot in slots[:DOCTOR_SLOTS_PER_SPECIALTY]
        ]
        doctor_specialties = [
            specialty
            for specialty in doctor.specialties.all()
            if specialty.id in specialty_by_id
        ]
        doc_id_str = str(doctor.id)
        available_doctors[doc_id_str] = {
            "id": doc_id_str,
            "name": doctor.professional_name,
            "availability": availability,
            "specialty_ids": {specialty.id for specialty in doctor_specialties},
        }
        compact_doctor = {
            "id": doc_id_str,
            "name": doctor.professional_name,
        }
        for specialty in doctor_specialties:
            grouped_prompt_doctors[specialty.id].append(compact_doctor)

    catalog = []
    for specialty in specialty_records:
        entry = {
            "id": str(specialty.id),
            "name": specialty.name,
        }
        if grouped_prompt_doctors[specialty.id]:
            entry["doctors"] = grouped_prompt_doctors[specialty.id]
        catalog.append(entry)

    return catalog, available_doctors


def build_chat_messages(message, history, catalog):
    """Build the model prompt from redacted recent conversation and compact catalog."""
    system_content = (
        f"{SYSTEM_INSTRUCTIONS}\n"
        f"AVAILABLE_SPECIALTIES (JSON):\n{json.dumps(catalog, ensure_ascii=False)}"
    )
    messages = [{"role": "system", "content": system_content}]
    for item in history[-4:]:
        messages.append({
            "role": item["role"],
            "content": redact_identifiers(item["content"]),
        })
    messages.append({
        "role": "user",
        "content": redact_identifiers(message),
    })
    return messages


def stream_openrouter(messages, api_key):
    """Yield assistant text deltas from OpenRouter's OpenAI-compatible SSE stream."""
    body = json.dumps({
        "model": OPENROUTER_MODEL,
        "models": FALLBACK_MODELS,
        "messages": messages,
        "stream": True,
        "temperature": 0.2,
        "max_tokens": MAX_COMPLETION_TOKENS,
        "reasoning": {"effort": "none"},
    }).encode("utf-8")
    request = Request(
        OPENROUTER_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "HTTP-Referer": getattr(settings, "OPENROUTER_HTTP_REFERER", "https://doctapp.local"),
            "X-Title": getattr(settings, "OPENROUTER_APP_TITLE", "DocTapp"),
        },
        method="POST",
    )

    yielded_any = False
    last_finish_reason = None

    try:
        response_ctx = urlopen(request, timeout=60)
    except HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        logger.warning(
            "OpenRouter HTTP error (status=%s, model=%s): %s",
            exc.code,
            OPENROUTER_MODEL,
            err_body,
        )
        raise TriageResponseError(f"OpenRouter request failed with status {exc.code}.") from exc
    except URLError as exc:
        logger.warning(
            "OpenRouter connection error (model=%s): %s",
            OPENROUTER_MODEL,
            exc.reason,
        )
        raise TriageResponseError("Unable to reach the triage model service.") from exc

    with response_ctx as response:
        for raw_line in response:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break

            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                logger.debug("Skipping non-JSON SSE data chunk: %r", data[:200])
                continue

            if chunk.get("error"):
                logger.warning("OpenRouter stream payload error: %s", chunk["error"])
                raise TriageResponseError("The triage model returned an error.")

            choices = chunk.get("choices") or []
            if not choices:
                continue

            choice = choices[0]
            if choice.get("finish_reason"):
                last_finish_reason = choice["finish_reason"]

            delta = choice.get("delta") or {}
            content = delta.get("content")
            if isinstance(content, str) and content:
                yielded_any = True
                yield content

    if not yielded_any:
        logger.warning(
            "OpenRouter stream returned no content chunks (model=%s, finish_reason=%s)",
            OPENROUTER_MODEL,
            last_finish_reason,
        )
        yield (
            "Sorry, the free triage model hit its response limit before answering. "
            "Please try again or choose a specialist directly from the list.\n"
            'METADATA: {"urgent_care_advised":false,"recommended_specialties":[],"suggested_doctor_ids":[]}'
        )
        return


def iter_visible_text_and_metadata(text_chunks):
    """Yield safe text chunks while holding back a trailing METADATA line."""
    text_chunks = iter(text_chunks)
    pending = ""
    raw_tail = ""
    metadata = None

    for text in text_chunks:
        raw_tail += text
        pending += text

        marker = _METADATA_MARKER_RE.search(pending)
        if marker is not None:
            visible = pending[:marker.start()].rstrip()
            if visible:
                yield ("text", visible)
            metadata = pending[marker.end():]
            break

        partial = _PARTIAL_MARKER_RE.search(pending)
        hold_length = max(HOLD_LENGTH, len(partial.group(0)) + 8) if partial else HOLD_LENGTH
        if len(pending) > hold_length:
            split_at = len(pending) - hold_length
            yield ("text", pending[:split_at])
            pending = pending[split_at:]

    if metadata is None:
        marker = _METADATA_MARKER_RE.search(pending)
        if marker is not None:
            visible = pending[:marker.start()].rstrip()
            if visible:
                yield ("text", visible)
            metadata = pending[marker.end():]
        else:
            if pending:
                yield ("text", pending)
            logger.warning(
                "Triage stream omitted METADATA marker; using default fallback. Tail sample=%r",
                raw_tail[-400:],
            )
            yield ("metadata", dict(DEFAULT_TRIAGE_METADATA))
            return

    for text in text_chunks:
        raw_tail += text
        metadata += text

    metadata_text = metadata.strip()
    if metadata_text.startswith("```"):
        metadata_text = re.sub(r"^```(?:json)?\s*", "", metadata_text, flags=re.IGNORECASE)
        metadata_text = re.sub(r"\s*```$", "", metadata_text).strip()

    json_match = _JSON_OBJECT_RE.search(metadata_text)
    candidate_json = json_match.group(0) if json_match else metadata_text

    try:
        parsed_metadata = json.loads(candidate_json)
    except json.JSONDecodeError as error:
        logger.warning(
            "Triage stream invalid METADATA JSON; using default fallback: %s | metadata_raw=%r | tail=%r",
            error,
            metadata,
            raw_tail[-400:],
        )
        yield ("metadata", dict(DEFAULT_TRIAGE_METADATA))
        return

    if not isinstance(parsed_metadata, dict):
        logger.warning(
            "Triage stream METADATA was not a JSON object; using default fallback: %r",
            parsed_metadata,
        )
        yield ("metadata", dict(DEFAULT_TRIAGE_METADATA))
        return

    yield ("metadata", parsed_metadata)


def validate_recommendations(metadata):
    """Re-query recommendations and return validated specialty {id, title} objects and doctors."""
    urgent = metadata.get("urgent_care_advised")
    raw_specialties = metadata.get("recommended_specialties", [])
    suggested_ids = metadata.get("suggested_doctor_ids", [])

    if not isinstance(urgent, bool):
        urgent = False
    if raw_specialties is None:
        raw_specialties = []
    if suggested_ids is None:
        suggested_ids = []
    if not isinstance(raw_specialties, list):
        raise TriageResponseError("The model returned invalid specialty metadata.")
    if not isinstance(suggested_ids, list) or not all(
        isinstance(doctor_id, str) for doctor_id in suggested_ids
    ):
        raise TriageResponseError("The model returned invalid doctor metadata.")

    active_specialties = list(Specialty.objects.filter(active=True))
    specialty_by_id = {str(specialty.id): specialty for specialty in active_specialties}
    specialty_by_name = {
        specialty.name.casefold(): specialty
        for specialty in active_specialties
    }

    recommended_specialties = []
    seen_specialty_ids = set()

    for entry in raw_specialties:
        specialty = None
        if isinstance(entry, dict):
            raw_id = str(entry.get("id") or "").strip()
            raw_title = str(entry.get("title") or entry.get("name") or "").strip()
            if raw_id and raw_id in specialty_by_id:
                specialty = specialty_by_id[raw_id]
            elif raw_title:
                specialty = specialty_by_name.get(raw_title.casefold())
        elif isinstance(entry, str):
            cleaned = entry.strip()
            specialty = specialty_by_id.get(cleaned) or specialty_by_name.get(cleaned.casefold())

        if specialty is not None and specialty.id not in seen_specialty_ids:
            recommended_specialties.append(specialty)
            seen_specialty_ids.add(specialty.id)

    parsed_doctor_ids = []
    for raw_id in suggested_ids[:10]:
        try:
            doctor_id = UUID(raw_id)
        except (ValueError, TypeError, AttributeError):
            continue
        if doctor_id not in parsed_doctor_ids:
            parsed_doctor_ids.append(doctor_id)

    _, available_doctors = build_available_catalog(
        specialty_ids=seen_specialty_ids,
        doctor_ids=parsed_doctor_ids,
    )
    doctors = []
    for doctor_id in parsed_doctor_ids:
        doctor = available_doctors.get(str(doctor_id))
        if doctor is not None and doctor["specialty_ids"] & seen_specialty_ids:
            doctors.append({
                "id": doctor["id"],
                "name": doctor["name"],
                "availability": doctor["availability"],
            })

    return {
        "urgent_care_advised": urgent,
        "recommended_specialties": [
            {
                "id": str(specialty.id),
                "title": specialty.name,
            }
            for specialty in recommended_specialties
        ],
        "doctors": doctors,
    }