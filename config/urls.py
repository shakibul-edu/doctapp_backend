"""
URL configuration for DocTapp backend.
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)

from apps.common.views import HealthCheckView

urlpatterns = [
    path("admin/", admin.site.urls),

    # API v1
    path("api/v1/accounts/", include("apps.accounts.urls")),
    path("api/v1/patients/", include("apps.patients.urls")),
    path("api/v1/doctors/", include("apps.doctors.urls")),
    path("api/v1/assistants/", include("apps.doctors.assistant_urls")),
    path("api/v1/hospitals/", include("apps.hospitals.urls")),
    path("api/v1/chambers/", include("apps.hospitals.chamber_urls")),
    path("api/v1/appointments/", include("apps.appointments.urls")),
    path("api/v1/medical-records/", include("apps.medical_records.urls")),
    path("api/v1/health/", HealthCheckView.as_view(), name="health-check"),

    # API Documentation
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
