"""Streaming symptom triage API."""
import json
import logging
from http.client import HTTPException
from urllib.error import URLError

from django.conf import settings
from django.db import DatabaseError
from django.http import StreamingHttpResponse
from rest_framework import status
from rest_framework.exceptions import NotAcceptable
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsPatient
from .triage import (
    TriageResponseError,
    build_available_catalog,
    build_chat_messages,
    iter_visible_text_and_metadata,
    stream_openrouter,
    validate_recommendations,
)


logger = logging.getLogger(__name__)
MAX_MESSAGE_LENGTH = 2000
MAX_HISTORY_ITEMS = 10
MAX_HISTORY_CONTENT_LENGTH = 1500


def _sse_event(event, payload):
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _streaming_response(events):
    response = StreamingHttpResponse(events, content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


def _error_event(message):
    yield _sse_event("error", {"message": message})


class SymptomTriageChatView(APIView):
    permission_classes = (IsPatient,)

    def perform_content_negotiation(self, request, force=False):
        try:
            return super().perform_content_negotiation(request, force=force)
        except NotAcceptable:
            if "text/event-stream" not in request.headers.get("Accept", ""):
                raise
            return JSONRenderer(), "application/json"

    def post(self, request):
        data = request.data
        if not isinstance(data, dict):
            return Response(
                {"detail": "A JSON object is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        message = data.get("message")
        history = data.get("history", [])
        if not isinstance(message, str) or not message.strip():
            return Response(
                {"message": "A non-empty message is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(message) > MAX_MESSAGE_LENGTH:
            return Response(
                {"message": f"Message cannot exceed {MAX_MESSAGE_LENGTH} characters."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not isinstance(history, list) or len(history) > MAX_HISTORY_ITEMS:
            return Response(
                {"history": f"Provide at most {MAX_HISTORY_ITEMS} recent messages."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        clean_history = []
        for item in history:
            if not isinstance(item, dict):
                return Response(
                    {"history": "Each history item must contain a role and content."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            role = item.get("role")
            content = item.get("content")
            if role not in ("user", "assistant") or not isinstance(content, str):
                return Response(
                    {"history": "History roles must be user or assistant with text content."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if len(content) > MAX_HISTORY_CONTENT_LENGTH:
                return Response(
                    {
                        "history": (
                            "Each history message cannot exceed "
                            f"{MAX_HISTORY_CONTENT_LENGTH} characters."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            clean_history.append({"role": role, "content": content})

        api_key = settings.OPENROUTER_API_KEY.strip()
        if not api_key:
            return _streaming_response(
                _error_event("The triage service is not configured.")
            )

        def events():
            try:
                catalog, _ = build_available_catalog()
                messages = build_chat_messages(message.strip(), clean_history, catalog)
                metadata = None
                for kind, value in iter_visible_text_and_metadata(
                    stream_openrouter(messages, api_key)
                ):
                    if kind == "text":
                        yield _sse_event("token", {"text": value})
                    else:
                        metadata = value
                if metadata is None:
                    raise TriageResponseError("The model returned no metadata.")

                result = validate_recommendations(metadata)
                if result["urgent_care_advised"]:
                    urgent_advice = (
                        "\nThis may be an emergency. Seek emergency care immediately "
                        "at the nearest hospital or call 999 in Bangladesh."
                    )
                    yield _sse_event("token", {"text": urgent_advice})

                yield _sse_event("done", result)
            except (
                URLError,
                TimeoutError,
                OSError,
                HTTPException,
                DatabaseError,
                TriageResponseError,
                ValueError,
            ) as error:
                logger.warning(
                    "Symptom triage stream failed (%s): %s",
                    type(error).__name__,
                    error,
                )
                yield _sse_event(
                    "error",
                    {"message": "The triage service could not complete this request. Please try again."},
                )

        return _streaming_response(events())
