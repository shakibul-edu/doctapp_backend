"""Admin configuration for the doctors app."""
from django.contrib import admin

from .models import DoctorAssistant, DoctorProfile, Specialty


@admin.register(DoctorProfile)
class DoctorProfileAdmin(admin.ModelAdmin):
    list_display = (
        "professional_name",
        "verification_status",
        "experience_years",
        "consultation_fee",
    )
    list_filter = ("verification_status", "specialties")
    search_fields = (
        "professional_name",
        "medical_registration_number",
        "user__email",
        "specialties__name",
    )


@admin.register(Specialty)
class SpecialtyAdmin(admin.ModelAdmin):
    list_display = ("name", "active", "updated_at")
    list_filter = ("active",)
    search_fields = ("name", "focus_area")


@admin.register(DoctorAssistant)
class DoctorAssistantAdmin(admin.ModelAdmin):
    list_display = ("doctor", "assistant", "active", "can_manage_chambers")
    list_filter = ("active", "can_manage_chambers")
