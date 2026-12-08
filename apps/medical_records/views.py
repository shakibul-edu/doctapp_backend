"""Views for patient medical reports."""
from django.shortcuts import get_object_or_404
from rest_framework import generics
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser

from apps.accounts.models import User
from apps.accounts.permissions import IsAccountActive, IsDoctorOrAssistant
from apps.appointments.models import Appointment
from apps.doctors.models import DoctorAssistant
from apps.patients.models import PatientProfile

from .models import PatientReport
from .serializers import PatientReportSerializer


class PatientReportAccessMixin:
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def get_permissions(self):
        if self.request.method in ("POST", "PUT", "PATCH"):
            return (IsDoctorOrAssistant(),)
        return (IsAccountActive(),)

    def get_patient_profile(self):
        if not hasattr(self, "_patient_profile"):
            patient_id = self.kwargs["patient_id"]
            patient = (
                PatientProfile.objects.select_related("user")
                .filter(id=patient_id)
                .first()
            )
            patient_user = (
                patient.user
                if patient is not None
                else get_object_or_404(
                    User,
                    id=patient_id,
                    role=User.Role.PATIENT,
                )
            )
            user = self.request.user
            if user.role == User.Role.PATIENT:
                allowed = patient_user.id == user.id
            elif user.role == User.Role.DOCTOR:
                doctor = getattr(user, "doctor_profile", None)
                allowed = bool(
                    doctor
                    and Appointment.objects.filter(
                        patient=patient_user,
                        doctor=doctor,
                    ).exists()
                )
            elif user.role == User.Role.ASSISTANT:
                doctor_ids = DoctorAssistant.objects.filter(
                    assistant=user,
                    active=True,
                    can_view_patient_profiles=True,
                ).values("doctor_id")
                allowed = Appointment.objects.filter(
                    patient=patient_user,
                    doctor_id__in=doctor_ids,
                ).exists()
            else:
                allowed = False

            if not allowed:
                raise PermissionDenied("You do not have access to this patient's reports.")
            if patient is None:
                patient, _ = PatientProfile.objects.get_or_create(user=patient_user)
            self._patient_profile = patient
        return self._patient_profile

    def get_queryset(self):
        return (
            PatientReport.objects.filter(patient=self.get_patient_profile())
            .select_related("patient", "uploaded_by")
            .prefetch_related("images")
        )


class PatientReportListCreateView(PatientReportAccessMixin, generics.ListCreateAPIView):
    serializer_class = PatientReportSerializer

    def perform_create(self, serializer):
        serializer.save(
            patient=self.get_patient_profile(),
            uploaded_by=self.request.user,
        )


class PatientReportDetailView(PatientReportAccessMixin, generics.RetrieveUpdateAPIView):
    serializer_class = PatientReportSerializer
    lookup_field = "id"
