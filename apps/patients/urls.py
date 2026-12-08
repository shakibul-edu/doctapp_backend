from django.urls import path

from .views import ManagedPatientListView, PatientDetailView, PatientMeView

app_name = "patients"

urlpatterns = [
    path("me/", PatientMeView.as_view(), name="patient-me"),
    path("managed/", ManagedPatientListView.as_view(), name="managed-patient-list"),
    path("<uuid:id>/", PatientDetailView.as_view(), name="patient-detail"),
]
