import pytest

from apps.accounts.models import User
from apps.doctors.models import DoctorProfile, Specialty
from apps.hospitals.models import Chamber, Hospital


def create_approved_doctor(email, specialty="Cardiology"):
    user = User.objects.create_user(
        email=email,
        password="SecurePass123!",
        first_name="Test",
        last_name="Doctor",
        role=User.Role.DOCTOR,
        account_status=User.AccountStatus.ACTIVE,
    )
    doctor = DoctorProfile.objects.create(
        user=user,
        professional_name=f"Dr. {email}",
        qualifications="MD",
        experience_years=8,
        consultation_fee="50.00",
        medical_registration_number=f"REG-{email}",
        verification_status=DoctorProfile.VerificationStatus.APPROVED,
    )
    specialty_record, _ = Specialty.objects.get_or_create(
        name=specialty,
        defaults={"focus_area": f"Diagnosis and treatment related to {specialty}."},
    )
    doctor.specialties.add(specialty_record)
    return doctor


@pytest.mark.django_db
class TestDoctorFilters:
    def test_filter_options_return_specializations_and_hospitals(self, client):
        doctor = create_approved_doctor("cardio@example.com")
        hospital = Hospital.objects.create(
            name="Example Hospital",
            address="Main Street",
            active=True,
        )
        Chamber.objects.create(
            doctor=doctor,
            hospital=hospital,
            chamber_name="Main Chamber",
            active=True,
        )

        response = client.get("/api/v1/doctors/filter-options/")

        assert response.status_code == 200
        specialty = Specialty.objects.get(name="Cardiology")
        expected_specialties = [{
            "id": str(specialty.id),
            "name": "Cardiology",
            "focus_area": specialty.focus_area,
        }]
        assert response.json()["specializations"] == expected_specialties
        assert response.json()["specialties"] == expected_specialties
        assert response.json()["hospitals"] == [
            {"id": str(hospital.id), "name": "Example Hospital"}
        ]

    def test_specialization_alias_filter_is_case_insensitive(self, client):
        doctor = create_approved_doctor("cardio@example.com")
        create_approved_doctor("neuro@example.com", "Neurology")

        response = client.get(
            "/api/v1/doctors/",
            {"specialization": "cardiology"},
        )

        assert response.status_code == 200
        assert response.json()["count"] == 1
        assert response.json()["results"][0]["id"] == str(doctor.id)

    def test_specialties_endpoint_lists_catalog_and_filter_accepts_specialty_id(self, client):
        doctor = create_approved_doctor("cardio-id@example.com")
        specialty = doctor.specialties.get()

        response = client.get("/api/v1/doctors/specialties/")
        assert response.status_code == 200
        assert response.json() == [{
            "id": str(specialty.id),
            "name": specialty.name,
            "focus_area": specialty.focus_area,
        }]

        response = client.get("/api/v1/doctors/", {"specialty": str(specialty.id)})
        assert response.status_code == 200
        assert response.json()["count"] == 1
        assert response.json()["results"][0]["id"] == str(doctor.id)

    def test_filter_accepts_multiple_specialty_ids_without_duplicate_doctors(self, client):
        doctor = create_approved_doctor("multi-filter@example.com")
        additional_specialty, _ = Specialty.objects.get_or_create(name="Neurology")
        doctor.specialties.add(additional_specialty)
        create_approved_doctor("neuro-filter@example.com", "Neurology")
        cardiology = doctor.specialties.get(name="Cardiology")

        response = client.get(
            "/api/v1/doctors/",
            {"specialty": [str(cardiology.id), str(additional_specialty.id)]},
        )

        assert response.status_code == 200
        assert response.json()["count"] == 2
        assert sum(
            result["id"] == str(doctor.id)
            for result in response.json()["results"]
        ) == 1

    def test_hospital_filter_accepts_uuid_and_returns_hospital_details(self, client):
        doctor = create_approved_doctor("cardio@example.com")
        hospital = Hospital.objects.create(
            name="Example Hospital",
            address="Main Street",
            active=True,
        )
        Chamber.objects.create(
            doctor=doctor,
            hospital=hospital,
            chamber_name="Main Chamber",
            address="Main Street",
            active=True,
        )

        response = client.get(
            "/api/v1/doctors/",
            {"hospital": str(hospital.id), "page_size": 10},
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["count"] == 1
        doctor_data = payload["results"][0]
        specialty = doctor.specialties.get()
        assert doctor_data["specialties"] == [
            {
                "id": str(specialty.id),
                "name": specialty.name,
                "focus_area": specialty.focus_area,
            }
        ]
        assert doctor_data["specialty"] == "Cardiology"
        assert doctor_data["specialization"] == {
            "id": str(specialty.id),
            "name": specialty.name,
            "focus_area": specialty.focus_area,
        }
        assert doctor_data["hospitals"] == [
            {"id": str(hospital.id), "name": "Example Hospital"}
        ]
        assert doctor_data["verification_status"] == "APPROVED"

    def test_search_matches_hospital_name(self, client):
        doctor = create_approved_doctor("cardio@example.com")
        hospital = Hospital.objects.create(
            name="City Medical Centre",
            address="Main Street",
            active=True,
        )
        Chamber.objects.create(
            doctor=doctor,
            hospital=hospital,
            chamber_name="Main Chamber",
            active=True,
        )

        response = client.get("/api/v1/doctors/", {"search": "city medical"})

        assert response.status_code == 200
        assert response.json()["count"] == 1
