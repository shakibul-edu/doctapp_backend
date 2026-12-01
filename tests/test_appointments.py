from datetime import datetime, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.appointments.models import (
    Appointment,
    AvailabilitySchedule,
    ScheduleException,
)
from apps.appointments.services import generate_available_slots
from apps.doctors.models import DoctorAssistant, DoctorProfile, Specialty
from apps.hospitals.models import Chamber
from apps.patients.models import PatientProfile


def create_user(email, role):
    return User.objects.create_user(
        email=email,
        password="SecurePass123!",
        first_name=email.split("@")[0],
        last_name="User",
        role=role,
        account_status=User.AccountStatus.ACTIVE,
    )


@pytest.fixture
def appointment_setup(db):
    doctor_user = create_user("schedule-doctor@example.com", User.Role.DOCTOR)
    patient_user = create_user("schedule-patient@example.com", User.Role.PATIENT)
    PatientProfile.objects.create(user=patient_user)
    doctor = DoctorProfile.objects.create(
        user=doctor_user,
        professional_name="Dr Schedule",
        medical_registration_number="REG-SCHEDULE",
        consultation_fee="600.00",
        verification_status=DoctorProfile.VerificationStatus.APPROVED,
    )
    specialty, _ = Specialty.objects.get_or_create(name="General")
    doctor.specialties.add(specialty)
    chamber = Chamber.objects.create(
        doctor=doctor,
        chamber_name="Main",
        consultation_fee_override="750.00",
        active=True,
    )
    day = timezone.localtime(timezone.now() + timedelta(days=2)).date()
    AvailabilitySchedule.objects.create(
        doctor=doctor,
        chamber=chamber,
        weekday=day.weekday(),
        start_time="09:00",
        end_time="11:00",
        appointment_duration_minutes=30,
        break_start="10:00",
        break_end="10:30",
        active=True,
    )
    return doctor_user, patient_user, doctor, chamber, day


@pytest.mark.django_db
class TestAppointmentScheduling:
    def test_slots_exclude_break_and_are_future(self, appointment_setup):
        _, _, doctor, chamber, day = appointment_setup
        slots = generate_available_slots(
            doctor,
            chamber=chamber,
            start_date=day,
            end_date=day,
        )
        assert slots
        assert all(slot["start_at"] > timezone.now() for slot in slots)
        for slot in slots:
            local_time = timezone.localtime(slot["start_at"]).time()
            assert not (
                datetime.strptime("10:00", "%H:%M").time()
                <= local_time
                < datetime.strptime("10:30", "%H:%M").time()
            )

    def test_holiday_exception_returns_no_slots(self, appointment_setup):
        _, _, doctor, chamber, day = appointment_setup
        ScheduleException.objects.create(
            doctor=doctor,
            chamber=chamber,
            exception_type=ScheduleException.ExceptionType.HOLIDAY,
            date=day,
        )
        assert generate_available_slots(
            doctor,
            chamber=chamber,
            start_date=day,
            end_date=day,
        ) == []

    def test_patient_can_book_and_cannot_double_book(self, appointment_setup):
        _, patient, doctor, chamber, day = appointment_setup
        slots = generate_available_slots(
            doctor,
            chamber=chamber,
            start_date=day,
            end_date=day,
        )
        client = APIClient()
        client.force_authenticate(patient)
        payload = {
            "doctor": str(doctor.id),
            "chamber": str(chamber.id),
            "start_at": slots[0]["start_at"].isoformat(),
        }
        first = client.post("/api/v1/appointments/", payload, format="json")
        assert first.status_code == 201
        assert str(first.data["consultation_fee_snapshot"]) == "750.00"

        second = client.post("/api/v1/appointments/", payload, format="json")
        assert second.status_code == 400

        me = client.get("/api/v1/appointments/me/")
        assert me.status_code == 200
        assert me.data["count"] == 1

    def test_cancellation_requires_owner_and_reason(self, appointment_setup):
        _, patient, doctor, chamber, _ = appointment_setup
        appointment = Appointment.objects.create(
            patient=patient,
            doctor=doctor,
            chamber=chamber,
            start_at=timezone.now() + timedelta(days=3),
            end_at=timezone.now() + timedelta(days=3, minutes=30),
            consultation_fee_snapshot="750.00",
        )
        client = APIClient()
        client.force_authenticate(patient)
        cancelled = client.post(
            f"/api/v1/appointments/{appointment.id}/cancel/",
            {"reason": "Schedule conflict"},
            format="json",
        )
        assert cancelled.status_code == 200
        assert cancelled.data["status"] == "CANCELLED"

        other = create_user("other-patient@example.com", User.Role.PATIENT)
        PatientProfile.objects.create(user=other)
        client.force_authenticate(other)
        denied = client.post(
            f"/api/v1/appointments/{appointment.id}/cancel/",
            {"reason": "Unauthorized"},
            format="json",
        )
        assert denied.status_code == 403

    def test_assistant_can_confirm_associated_appointment(self, appointment_setup):
        _, patient, doctor, chamber, _ = appointment_setup
        assistant = create_user("schedule-assistant@example.com", User.Role.ASSISTANT)
        DoctorAssistant.objects.create(
            doctor=doctor,
            assistant=assistant,
            active=True,
        )
        appointment = Appointment.objects.create(
            patient=patient,
            doctor=doctor,
            chamber=chamber,
            start_at=timezone.now() + timedelta(days=3),
            end_at=timezone.now() + timedelta(days=3, minutes=30),
            consultation_fee_snapshot="750.00",
        )
        client = APIClient()
        client.force_authenticate(assistant)
        confirmed = client.post(
            f"/api/v1/appointments/{appointment.id}/confirm/",
            {},
            format="json",
        )
        assert confirmed.status_code == 200
        assert confirmed.data["status"] == "CONFIRMED"


@pytest.mark.django_db
class TestDoctorScheduleExceptions:
    endpoint = "/api/v1/doctors/me/schedule-exceptions/"

    def test_schedule_exception_crud(self, appointment_setup):
        doctor_user, _, doctor, chamber, day = appointment_setup
        client = APIClient()
        client.force_authenticate(doctor_user)

        assert client.get(self.endpoint).status_code == 200
        created = client.post(
            self.endpoint,
            {
                "chamber": str(chamber.id),
                "date": day.isoformat(),
                "exception_type": "MODIFIED_WORKING_HOURS",
                "start_time": "12:00",
                "end_time": "14:00",
                "appointment_duration": 45,
                "reason": None,
                "active": True,
            },
            format="json",
        )
        assert created.status_code == 201
        exception_id = created.data["id"]
        assert ScheduleException.objects.get(id=exception_id).exception_type == (
            ScheduleException.ExceptionType.MODIFIED_HOURS
        )
        assert created.data["exception_type"] == "MODIFIED_WORKING_HOURS"
        assert created.data["appointment_duration"] == 45
        assert str(created.data["chamber"]) == str(chamber.id)

        updated = client.patch(
            f"{self.endpoint}{exception_id}/",
            {"active": False},
            format="json",
        )
        assert updated.status_code == 200
        assert updated.data["active"] is False
        assert str(updated.data["chamber"]) == str(chamber.id)

        deleted = client.delete(f"{self.endpoint}{exception_id}/")
        assert deleted.status_code == 204
        assert not ScheduleException.objects.filter(doctor=doctor, id=exception_id).exists()

    def test_validation_rejects_invalid_exception_data(self, appointment_setup):
        doctor_user, _, _, chamber, day = appointment_setup
        client = APIClient()
        client.force_authenticate(doctor_user)
        base_payload = {
            "chamber": str(chamber.id),
            "date": day.isoformat(),
            "exception_type": "MODIFIED_WORKING_HOURS",
            "start_time": "12:00",
            "end_time": "14:00",
        }

        missing_hours = {**base_payload}
        del missing_hours["end_time"]
        assert client.post(self.endpoint, missing_hours, format="json").status_code == 400
        assert client.post(
            self.endpoint,
            {**base_payload, "end_time": "11:00"},
            format="json",
        ).status_code == 400
        assert client.post(
            self.endpoint,
            {**base_payload, "appointment_duration": 0},
            format="json",
        ).status_code == 400
        assert client.post(
            self.endpoint,
            {**base_payload, "exception_type": "NOT_AN_EXCEPTION"},
            format="json",
        ).status_code == 400
        legacy_value = client.post(
            self.endpoint,
            {**base_payload, "exception_type": "MODIFIED_HOURS"},
            format="json",
        )
        assert legacy_value.status_code == 201
        assert legacy_value.data["exception_type"] == "MODIFIED_WORKING_HOURS"

    def test_authentication_role_and_cross_doctor_isolation(self, appointment_setup):
        doctor_user, _, doctor, chamber, day = appointment_setup
        exception = ScheduleException.objects.create(
            doctor=doctor,
            chamber=chamber,
            exception_type=ScheduleException.ExceptionType.HOLIDAY,
            date=day,
        )

        anonymous = APIClient().get(self.endpoint)
        assert anonymous.status_code == 401

        patient = create_user("exceptions-patient@example.com", User.Role.PATIENT)
        forbidden = APIClient()
        forbidden.force_authenticate(patient)
        assert forbidden.get(self.endpoint).status_code == 403

        other_user = create_user("exceptions-other-doctor@example.com", User.Role.DOCTOR)
        other_doctor = DoctorProfile.objects.create(
            user=other_user,
            professional_name="Dr Other",
            medical_registration_number="REG-EXCEPTIONS-OTHER",
        )
        other_chamber = Chamber.objects.create(doctor=other_doctor, chamber_name="Other")
        other_exception = ScheduleException.objects.create(
            doctor=other_doctor,
            chamber=other_chamber,
            exception_type=ScheduleException.ExceptionType.HOLIDAY,
            date=day,
        )

        client = APIClient()
        client.force_authenticate(doctor_user)
        results = client.get(self.endpoint).data["results"]
        assert [item["id"] for item in results] == [str(exception.id)]
        assert client.get(f"{self.endpoint}{other_exception.id}/").status_code == 404
        assert client.post(
            self.endpoint,
            {
                "chamber": str(other_chamber.id),
                "date": day.isoformat(),
                "exception_type": "HOLIDAY",
            },
            format="json",
        ).status_code == 400
