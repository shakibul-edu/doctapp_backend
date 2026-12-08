"""Tests for patient report uploads and access control."""
from datetime import timedelta
from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.appointments.models import Appointment
from apps.doctors.models import DoctorAssistant, DoctorProfile
from apps.hospitals.models import Chamber
from apps.medical_records.models import PatientReport, PatientReportImage
from apps.patients.models import PatientProfile


@pytest.fixture(autouse=True)
def use_in_memory_media_storage(settings):
    settings.STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }


def create_user(email, role):
    return User.objects.create_user(
        email=email,
        password="SecurePass123!",
        first_name=email.split("@")[0],
        last_name="User",
        role=role,
        account_status=User.AccountStatus.ACTIVE,
    )


def create_image(name="report.png"):
    image = Image.new("RGB", (2, 2), color="white")
    content = BytesIO()
    image.save(content, format="PNG")
    return SimpleUploadedFile(name, content.getvalue(), content_type="image/png")


@pytest.fixture
def report_context(db):
    patient_user = create_user("report-patient@example.com", User.Role.PATIENT)
    patient = PatientProfile.objects.create(user=patient_user)
    doctor_user = create_user("report-doctor@example.com", User.Role.DOCTOR)
    doctor = DoctorProfile.objects.create(
        user=doctor_user,
        professional_name="Dr Report",
        medical_registration_number="REG-REPORT",
    )
    chamber = Chamber.objects.create(doctor=doctor, chamber_name="Report clinic")
    Appointment.objects.create(
        patient=patient_user,
        doctor=doctor,
        chamber=chamber,
        start_at=timezone.now(),
        end_at=timezone.now() + timedelta(minutes=30),
        consultation_fee_snapshot="500.00",
    )
    return patient_user, patient, doctor_user, doctor


@pytest.mark.django_db
class TestPatientReports:
    def test_doctor_uploads_multiple_images_and_patient_can_view(self, report_context):
        patient_user, patient, doctor_user, _ = report_context
        doctor_client = APIClient()
        doctor_client.force_authenticate(doctor_user)

        created = doctor_client.post(
            f"/api/v1/medical-records/patients/{patient.user_id}/reports/",
            {
                "label": "Blood test",
                "images": [create_image("blood-1.png"), create_image("blood-2.png")],
            },
            format="multipart",
        )

        assert created.status_code == 201
        assert created.data["label"] == "Blood test"
        assert len(created.data["images"]) == 2
        assert PatientReportImage.objects.filter(report_id=created.data["id"]).count() == 2

        patient_client = APIClient()
        patient_client.force_authenticate(patient_user)
        listed = patient_client.get(
            f"/api/v1/medical-records/patients/{patient.id}/reports/"
        )
        assert listed.status_code == 200
        assert listed.data["count"] == 1
        assert listed.data["results"][0]["label"] == "Blood test"
        assert len(listed.data["results"][0]["images"]) == 2

        forbidden_create = patient_client.post(
            f"/api/v1/medical-records/patients/{patient.id}/reports/",
            {"label": "Patient upload", "files": [create_image()]},
            format="multipart",
        )
        assert forbidden_create.status_code == 403

        forbidden_update = patient_client.patch(
            f"/api/v1/medical-records/patients/{patient.id}/reports/{created.data['id']}/",
            {"label": "Changed by patient"},
            format="json",
        )
        assert forbidden_update.status_code == 403

    def test_active_assistant_can_update_report(self, report_context):
        _, patient, doctor_user, doctor = report_context
        report = PatientReport.objects.create(
            patient=patient,
            uploaded_by=doctor_user,
            label="Initial report",
        )
        assistant = create_user("report-assistant@example.com", User.Role.ASSISTANT)
        DoctorAssistant.objects.create(
            doctor=doctor,
            assistant=assistant,
            active=True,
            can_view_patient_profiles=True,
        )
        client = APIClient()
        client.force_authenticate(assistant)

        updated = client.patch(
            f"/api/v1/medical-records/patients/{patient.id}/reports/{report.id}/",
            {
                "label": "Updated report",
                "files": [create_image("updated.png")],
            },
            format="multipart",
        )

        assert updated.status_code == 200
        assert updated.data["label"] == "Updated report"
        assert len(updated.data["images"]) == 1
        report.refresh_from_db()
        assert report.label == "Updated report"

        DoctorAssistant.objects.filter(doctor=doctor, assistant=assistant).update(active=False)
        assert client.get(
            f"/api/v1/medical-records/patients/{patient.id}/reports/{report.id}/"
        ).status_code == 403

    def test_unrelated_doctor_cannot_view_or_change_reports(self, report_context):
        _, patient, _, _ = report_context
        report = PatientReport.objects.create(patient=patient, label="Private report")
        unrelated_user = create_user("unrelated-doctor@example.com", User.Role.DOCTOR)
        DoctorProfile.objects.create(
            user=unrelated_user,
            professional_name="Dr Unrelated",
            medical_registration_number="REG-UNRELATED",
        )
        client = APIClient()
        client.force_authenticate(unrelated_user)

        url = f"/api/v1/medical-records/patients/{patient.id}/reports/{report.id}/"
        assert client.get(url).status_code == 403
        assert client.patch(url, {"label": "Unauthorized"}, format="json").status_code == 403

    def test_report_requires_at_least_one_image(self, report_context):
        _, patient, doctor_user, _ = report_context
        client = APIClient()
        client.force_authenticate(doctor_user)

        response = client.post(
            f"/api/v1/medical-records/patients/{patient.id}/reports/",
            {"label": "Missing image"},
            format="multipart",
        )

        assert response.status_code == 400
        assert "files" in response.data

    def test_report_rejects_non_image_files(self, report_context):
        _, patient, doctor_user, _ = report_context
        client = APIClient()
        client.force_authenticate(doctor_user)

        response = client.post(
            f"/api/v1/medical-records/patients/{patient.id}/reports/",
            {
                "label": "PDF report",
                "files": [
                    SimpleUploadedFile(
                        "report.pdf",
                        b"%PDF-1.0",
                        content_type="application/pdf",
                    )
                ],
            },
            format="multipart",
        )

        assert response.status_code == 400
        assert "files" in response.data
