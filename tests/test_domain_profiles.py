import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.doctors.models import DoctorAssistant, DoctorProfile, Specialty
from apps.hospitals.models import Chamber, Hospital
from apps.patients.models import PatientProfile


def add_specialty(profile, name):
    specialty, _ = Specialty.objects.get_or_create(name=name)
    profile.specialties.add(specialty)


def create_user(email, role):
    return User.objects.create_user(
        email=email,
        password="SecurePass123!",
        first_name=email.split("@")[0],
        last_name="User",
        role=role,
        account_status=User.AccountStatus.ACTIVE,
    )


@pytest.mark.django_db
class TestPatientProfiles:
    def test_patient_can_update_only_own_profile(self):
        owner = create_user("patient@example.com", User.Role.PATIENT)
        other = create_user("other@example.com", User.Role.PATIENT)
        owner_profile = PatientProfile.objects.create(user=owner)
        other_profile = PatientProfile.objects.create(user=other)
        client = APIClient()
        client.force_authenticate(owner)

        response = client.patch(
            "/api/v1/patients/me/",
            {"address": "Dhaka", "emergency_contact_phone": "+8801700000000"},
            format="json",
        )
        assert response.status_code == 200
        assert response.data["address"] == "Dhaka"

        response = client.get(f"/api/v1/patients/{other_profile.id}/")
        assert response.status_code == 403
        assert PatientProfile.objects.get(id=owner_profile.id).address == "Dhaka"


@pytest.mark.django_db
class TestDoctorProfiles:
    def test_pending_doctor_is_not_public_but_owner_can_access_me(self):
        doctor = create_user("doctor@example.com", User.Role.DOCTOR)
        profile = DoctorProfile.objects.create(
            user=doctor,
            professional_name="Dr Test",
            medical_registration_number="REG-1",
            verification_status=DoctorProfile.VerificationStatus.PENDING,
        )
        add_specialty(profile, "Cardiology")
        client = APIClient()
        client.force_authenticate(doctor)

        assert client.get("/api/v1/doctors/").status_code == 200
        assert client.get("/api/v1/doctors/").data["count"] == 0
        assert client.get(f"/api/v1/doctors/{profile.id}/").status_code == 404
        me = client.get("/api/v1/doctors/me/")
        assert me.status_code == 200
        assert me.data["medical_registration_number"] == "REG-1"

    def test_doctor_can_update_multiple_specialties(self):
        doctor = create_user("multi-specialty@example.com", User.Role.DOCTOR)
        profile = DoctorProfile.objects.create(
            user=doctor,
            professional_name="Dr Multi",
            medical_registration_number="REG-MULTI",
        )
        cardiology, _ = Specialty.objects.get_or_create(name="Cardiology")
        neurology, _ = Specialty.objects.get_or_create(name="Neurology")
        client = APIClient()
        client.force_authenticate(doctor)

        updated = client.patch(
            "/api/v1/doctors/me/",
            {"specialties": [str(cardiology.id), str(neurology.id)]},
            format="json",
        )

        assert updated.status_code == 200
        assert {str(specialty_id) for specialty_id in updated.data["specialties"]} == {
            str(cardiology.id),
            str(neurology.id),
        }
        profile.refresh_from_db()
        assert set(profile.specialties.values_list("id", flat=True)) == {
            cardiology.id,
            neurology.id,
        }
        assert client.get("/api/v1/doctors/me/").data["specialties"] == [
            {"id": str(cardiology.id), "name": "Cardiology"},
            {"id": str(neurology.id), "name": "Neurology"},
        ]

    def test_doctor_cannot_select_inactive_specialty(self):
        doctor = create_user("inactive-specialty@example.com", User.Role.DOCTOR)
        DoctorProfile.objects.create(
            user=doctor,
            professional_name="Dr Inactive",
            medical_registration_number="REG-INACTIVE",
        )
        inactive, _ = Specialty.objects.get_or_create(name="Inactive")
        inactive.active = False
        inactive.save(update_fields=["active"])
        client = APIClient()
        client.force_authenticate(doctor)

        response = client.patch(
            "/api/v1/doctors/me/",
            {"specialties": [str(inactive.id)]},
            format="json",
        )

        assert response.status_code == 400
        assert "specialties" in response.data

    def test_only_approved_doctors_appear_in_public_listing(self):
        approved = create_user("approved@example.com", User.Role.DOCTOR)
        rejected = create_user("rejected@example.com", User.Role.DOCTOR)
        approved_profile = DoctorProfile.objects.create(
            user=approved,
            professional_name="Approved Doctor",
            medical_registration_number="REG-APP",
            verification_status=DoctorProfile.VerificationStatus.APPROVED,
        )
        add_specialty(approved_profile, "Dermatology")
        DoctorProfile.objects.create(
            user=rejected,
            professional_name="Rejected Doctor",
            medical_registration_number="REG-REJ",
            verification_status=DoctorProfile.VerificationStatus.REJECTED,
        )

        client = APIClient()
        listing = client.get("/api/v1/doctors/")
        ids = [item["id"] for item in listing.data["results"]]
        assert str(approved_profile.id) in ids
        assert "medical_registration_number" not in listing.data["results"][0]


@pytest.mark.django_db
class TestAssistantRelationships:
    def test_assistant_authorization_and_revocation(self):
        doctor = create_user("owner@example.com", User.Role.DOCTOR)
        assistant = create_user("assistant@example.com", User.Role.ASSISTANT)
        profile = DoctorProfile.objects.create(
            user=doctor,
            professional_name="Owner Doctor",
            medical_registration_number="REG-OWNER",
            verification_status=DoctorProfile.VerificationStatus.APPROVED,
        )
        add_specialty(profile, "General")
        doctor_client = APIClient()
        doctor_client.force_authenticate(doctor)

        created = doctor_client.post(
            "/api/v1/doctors/me/assistants/",
            {
                "assistant_id": str(assistant.id),
                "active": True,
                "can_manage_chambers": True,
            },
            format="json",
        )
        assert created.status_code == 201
        relationship_id = created.data["id"]

        assistant_client = APIClient()
        assistant_client.force_authenticate(assistant)
        associated = assistant_client.get("/api/v1/assistants/me/doctors/")
        assert associated.status_code == 200
        assert str(profile.id) in [item["id"] for item in associated.data["results"]]

        deleted = doctor_client.delete(
            f"/api/v1/doctors/me/assistants/{relationship_id}/"
        )
        assert deleted.status_code == 204
        assert DoctorAssistant.objects.filter(id=relationship_id).count() == 0
        associated = assistant_client.get("/api/v1/assistants/me/doctors/")
        assert associated.data["count"] == 0


@pytest.mark.django_db
class TestHospitalAndChamberRelationships:
    def test_doctor_cannot_create_chamber_for_another_doctor(self):
        owner = create_user("hospital-owner@example.com", User.Role.DOCTOR)
        other = create_user("other-doctor@example.com", User.Role.DOCTOR)
        owner_profile = DoctorProfile.objects.create(
            user=owner,
            professional_name="Owner",
            medical_registration_number="REG-H-1",
        )
        add_specialty(owner_profile, "Surgery")
        other_profile = DoctorProfile.objects.create(
            user=other,
            professional_name="Other",
            medical_registration_number="REG-H-2",
        )
        add_specialty(other_profile, "Surgery")
        hospital = Hospital.objects.create(name="Test Hospital", address="Dhaka")

        client = APIClient()
        client.force_authenticate(owner)
        response = client.post(
            "/api/v1/chambers/",
            {
                "doctor_id": str(other_profile.id),
                "hospital": str(hospital.id),
                "chamber_name": "Cross-account chamber",
                "address": "Dhaka",
            },
            format="json",
        )
        assert response.status_code in (400, 403)
        assert Chamber.objects.filter(doctor=owner_profile).count() == 0
