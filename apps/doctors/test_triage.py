import json
from datetime import time, timedelta
from io import BytesIO
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.appointments.models import AvailabilitySchedule
from apps.doctors.models import DoctorProfile, Specialty
from apps.doctors.triage import iter_visible_text_and_metadata, stream_openrouter
from apps.hospitals.models import Chamber


class SymptomTriageChatTests(TestCase):
    @patch("apps.doctors.triage.urlopen", return_value=BytesIO(b"data: [DONE]\n"))
    def test_openrouter_request_disables_reasoning_to_preserve_answer_tokens(self, mock_urlopen):
        self.assertEqual(list(stream_openrouter([], "test-key")), [])

        request = mock_urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(
            payload["chat_template_kwargs"],
            {"enable_thinking": False},
        )

    def test_metadata_parser_accepts_json_code_fences(self):
        events = list(iter_visible_text_and_metadata([
            "Triage guidance. **Metadata:** ```json\n",
            '{"urgent_care_advised":false}\n```',
        ]))

        self.assertEqual(events, [
            ("text", "Triage guidance."),
            ("metadata", {"urgent_care_advised": False}),
        ])

    def setUp(self):
        self.client = APIClient()
        patient = User.objects.create_user(
            email="patient@example.com",
            password="SecurePass123!",
            first_name="Test",
            last_name="Patient",
            role=User.Role.PATIENT,
            account_status=User.AccountStatus.ACTIVE,
        )
        self.client.force_authenticate(user=patient)

        doctor_user = User.objects.create_user(
            email="doctor@example.com",
            password="SecurePass123!",
            first_name="Cardio",
            last_name="Doctor",
            role=User.Role.DOCTOR,
            account_status=User.AccountStatus.ACTIVE,
        )
        self.doctor = DoctorProfile.objects.create(
            user=doctor_user,
            professional_name="Dr. Cardio",
            medical_registration_number="TRIAGE-REG-1",
            verification_status=DoctorProfile.VerificationStatus.APPROVED,
        )
        self.specialty = Specialty.objects.create(
            name="Cardiology",
            focus_area="Heart and blood vessel conditions.",
        )
        self.doctor.specialties.add(self.specialty)
        chamber = Chamber.objects.create(
            doctor=self.doctor,
            chamber_name="Main Chamber",
            active=True,
        )
        AvailabilitySchedule.objects.create(
            doctor=self.doctor,
            chamber=chamber,
            weekday=timezone.localtime().weekday(),
            start_time=time(0, 0),
            end_time=time(23, 59),
        )

    @override_settings(OPENROUTER_API_KEY="test-openrouter-key")
    def test_streams_tokens_and_only_returns_database_validated_recommendations(self):
        metadata = {
            "urgent_care_advised": True,
            "recommended_specialties": ["Cardiology", "Invented Specialty"],
            "suggested_doctor_ids": [str(self.doctor.id), "not-a-doctor"],
        }
        slot = {
            "chamber": "chamber-id",
            "start_at": timezone.now() + timedelta(days=1),
            "end_at": timezone.now() + timedelta(days=1, minutes=30),
        }
        sent_messages = []

        def fake_openrouter(messages, api_key):
            sent_messages.extend(messages)
            self.assertEqual(api_key, "test-openrouter-key")
            return iter([
                "I can help you find the right care.\nMET",
                "ADATA: " + json.dumps(metadata),
            ])

        with (
            patch(
                "apps.doctors.triage.generate_available_slots",
                return_value=[slot],
            ),
            patch(
                "apps.doctors.triage_views.stream_openrouter",
                side_effect=fake_openrouter,
            ),
        ):
            response = self.client.post(
                "/api/v1/doctors/triage/chat/",
                {
                    "message": (
                        "My name is Ada Patient, phone +8801712345678; "
                        "I feel dizzy."
                    ),
                    "history": [],
                },
                format="json",
                HTTP_ACCEPT="text/event-stream",
            )
            body = b"".join(response.streaming_content).decode("utf-8")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/event-stream")
        self.assertEqual(response["Cache-Control"], "no-cache")
        self.assertEqual(response["X-Accel-Buffering"], "no")
        self.assertNotIn("METADATA:", body)
        self.assertNotIn("Ada Patient", json.dumps(sent_messages))
        self.assertNotIn("+8801712345678", json.dumps(sent_messages))
        self.assertIn("Heart and blood vessel conditions.", sent_messages[0]["content"])
        self.assertIn(str(self.doctor.id), sent_messages[0]["content"])

        emitted_events = []
        for block in body.strip().split("\n\n"):
            lines = block.splitlines()
            event_name = lines[0].removeprefix("event: ")
            event_data = json.loads(lines[1].removeprefix("data: "))
            emitted_events.append((event_name, event_data))

        self.assertEqual(
            [event_name for event_name, _ in emitted_events],
            ["token", "token", "token", "done"],
        )
        done = emitted_events[-1][1]
        self.assertTrue(done["urgent_care_advised"])
        self.assertEqual(
            done["recommended_specialties"],
            [{
                "id": str(self.specialty.id),
                "name": "Cardiology",
                "focus_area": "Heart and blood vessel conditions.",
            }],
        )
        self.assertEqual(
            done["doctors"],
            [{
                "id": str(self.doctor.id),
                "name": "Dr. Cardio",
                "availability": [{
                    "chamber_id": "chamber-id",
                    "start_at": slot["start_at"].isoformat(),
                    "end_at": slot["end_at"].isoformat(),
                }],
            }],
        )
        self.assertIn("call 999", emitted_events[-2][1]["text"])
