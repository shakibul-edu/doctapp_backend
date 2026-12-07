"""Admin configuration for the medical_records app."""
from django.contrib import admin

from .models import PatientReport, PatientReportImage


@admin.register(PatientReport)
class PatientReportAdmin(admin.ModelAdmin):
	pass


@admin.register(PatientReportImage)
class PatientReportImageAdmin(admin.ModelAdmin):
	pass

