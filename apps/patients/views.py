import uuid

from rest_framework import generics
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.models import User
from apps.accounts.permissions import IsDoctorOrAssistant, IsPatient
from apps.appointments.models import Appointment
from apps.doctors.models import DoctorAssistant
from .models import PatientProfile
from .permissions import IsPatientProfileOwner
from .serializers import ManagedPatientSerializer, PatientProfileSerializer


class ManagedPatientListView(generics.ListAPIView):
    serializer_class = ManagedPatientSerializer
    permission_classes = (IsDoctorOrAssistant,)

    def get_queryset(self):
        user = self.request.user
        raw_doctor_id = self.request.query_params.get("doctor_id")
        doctor_id = None
        if raw_doctor_id:
            try:
                doctor_id = uuid.UUID(raw_doctor_id)
            except (ValueError, AttributeError) as exc:
                raise ValidationError(
                    {"doctor_id": "Provide a valid doctor profile UUID."}
                ) from exc

        if user.role == User.Role.DOCTOR:
            doctor = getattr(user, "doctor_profile", None)
            if doctor is None:
                return User.objects.none()
            if doctor_id is not None and doctor_id != doctor.id:
                raise PermissionDenied("You can only view patients associated with your appointments.")
        else:
            if doctor_id is None:
                raise ValidationError(
                    {"doctor_id": "This field is required for assistant accounts."}
                )
            relationship = DoctorAssistant.objects.filter(
                doctor_id=doctor_id,
                assistant=user,
                active=True,
                can_view_patient_profiles=True,
            ).first()
            if relationship is None:
                raise PermissionDenied(
                    "You are not authorized to view patients for this doctor."
                )
            doctor = relationship.doctor

        return (
            User.objects.filter(
                role=User.Role.PATIENT,
                appointments__doctor=doctor,
            )
            .distinct()
            .select_related("patient_profile")
            .order_by("first_name", "last_name", "id")
        )


class PatientMeView(generics.RetrieveUpdateAPIView):
    serializer_class = PatientProfileSerializer
    permission_classes = (IsPatient, IsPatientProfileOwner)

    def get_object(self):
        profile, _ = PatientProfile.objects.get_or_create(user=self.request.user)
        self.check_object_permissions(self.request, profile)
        return profile


class PatientDetailView(generics.RetrieveAPIView):
    queryset = PatientProfile.objects.select_related("user")
    serializer_class = PatientProfileSerializer
    permission_classes = (IsPatientProfileOwner,)
    lookup_field = "id"
