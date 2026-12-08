"""Tests for doctor and assistant patient management."""
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.appointments.models import Appointment
from apps.doctors.models import DoctorAssistant, DoctorProfile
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


def create_appointment(patient, doctor, chamber, start_at):
    return Appointment.objects.create(
        patient=patient,
        doctor=doctor,
        chamber=chamber,
        start_at=start_at,
        end_at=start_at + timedelta(minutes=30),
        consultation_fee_snapshot="500.00",
    )


@pytest.fixture
def patient_management_setup(db):
    doctor_user = create_user("management-doctor@example.com", User.Role.DOCTOR)
    doctor = DoctorProfile.objects.create(
        user=doctor_user,
        professional_name="Dr Management",
        medical_registration_number="REG-MANAGEMENT",
    )
    chamber = Chamber.objects.create(doctor=doctor, chamber_name="Management clinic")
    patient_one = create_user("management-patient-one@example.com", User.Role.PATIENT)
    patient_two = create_user("management-patient-two@example.com", User.Role.PATIENT)
    PatientProfile.objects.create(user=patient_one, gender="Female")
    PatientProfile.objects.create(user=patient_two, gender="Male")

    start = timezone.now() + timedelta(days=1)
    create_appointment(patient_one, doctor, chamber, start)
    create_appointment(patient_one, doctor, chamber, start + timedelta(hours=1))
    create_appointment(patient_two, doctor, chamber, start + timedelta(hours=2))

    other_doctor_user = create_user("other-management-doctor@example.com", User.Role.DOCTOR)
    other_doctor = DoctorProfile.objects.create(
        user=other_doctor_user,
        professional_name="Other Doctor",
        medical_registration_number="REG-OTHER-MANAGEMENT",
    )
    other_chamber = Chamber.objects.create(doctor=other_doctor, chamber_name="Other clinic")
    other_patient = create_user("other-management-patient@example.com", User.Role.PATIENT)
    create_appointment(
        other_patient,
        other_doctor,
        other_chamber,
        start + timedelta(hours=3),
    )
    return doctor_user, doctor, patient_one, patient_two, other_doctor, other_patient


@pytest.mark.django_db
class TestManagedPatients:
    def test_doctor_lists_distinct_patients_from_own_appointments(
        self, patient_management_setup
    ):
        doctor_user, _, patient_one, patient_two, _, other_patient = patient_management_setup
        client = APIClient()
        client.force_authenticate(doctor_user)

        response = client.get("/api/v1/patients/managed/")

        assert response.status_code == 200
        patients = response.data["results"]
        patient_ids = [item["id"] for item in patients]
        assert set(patient_ids) == {str(patient_one.id), str(patient_two.id)}
        assert len(patient_ids) == 2
        assert str(other_patient.id) not in patient_ids
        patient_one_data = next(item for item in patients if item["id"] == str(patient_one.id))
        assert patient_one_data["patient_profile_id"]
        assert patient_one_data["email"] == patient_one.email
        assert patient_one_data["gender"] == "Female"

    def test_assistant_needs_patient_view_permission_and_doctor_id(
        self, patient_management_setup
    ):
        _, doctor, patient_one, patient_two, _, _ = patient_management_setup
        assistant = create_user("management-assistant@example.com", User.Role.ASSISTANT)
        relationship = DoctorAssistant.objects.create(
            doctor=doctor,
            assistant=assistant,
            active=True,
            can_view_patient_profiles=False,
        )
        client = APIClient()
        client.force_authenticate(assistant)

        denied = client.get(
            f"/api/v1/patients/managed/?doctor_id={doctor.id}"
        )
        assert denied.status_code == 403

        relationship.can_view_patient_profiles = True
        relationship.save(update_fields=("can_view_patient_profiles",))
        missing_doctor = client.get("/api/v1/patients/managed/")
        assert missing_doctor.status_code == 400

        response = client.get(f"/api/v1/patients/managed/?doctor_id={doctor.id}")
        assert response.status_code == 200
        assert {item["id"] for item in response.data["results"]} == {
            str(patient_one.id),
            str(patient_two.id),
        }

    def test_patient_cannot_access_managed_patient_list(self, patient_management_setup):
        _, _, patient_one, *_ = patient_management_setup
        client = APIClient()
        client.force_authenticate(patient_one)

        response = client.get("/api/v1/patients/managed/")

        assert response.status_code == 403

    def test_assistant_can_only_list_patients_for_assigned_doctor(
        self, patient_management_setup
    ):
        _, doctor, _, _, other_doctor, _ = patient_management_setup
        assistant = create_user("scoped-assistant@example.com", User.Role.ASSISTANT)
        DoctorAssistant.objects.create(
            doctor=doctor,
            assistant=assistant,
            active=True,
            can_view_patient_profiles=True,
        )
        client = APIClient()
        client.force_authenticate(assistant)

        response = client.get(
            f"/api/v1/patients/managed/?doctor_id={other_doctor.id}"
        )

        assert response.status_code == 403
