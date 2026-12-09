from django.urls import path

from .views import PatientReportDetailView, PatientReportListCreateView

app_name = "medical_records"

urlpatterns = [
    path(
        "patients/<uuid:patient_id>/reports/",
        PatientReportListCreateView.as_view(),
        name="patient-report-list",
    ),
    path(
        "patients/<uuid:patient_id>/reports/<uuid:id>/",
        PatientReportDetailView.as_view(),
        name="patient-report-detail",
    ),
]
