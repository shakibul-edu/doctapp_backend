"""Serializers for patient medical reports."""
from django.db import transaction
from rest_framework import serializers

from .models import PatientReport, PatientReportImage


class RepeatedImageField(serializers.ListField):
    def get_value(self, dictionary):
        if hasattr(dictionary, "getlist"):
            for field_name in (self.field_name, "images", "image"):
                values = dictionary.getlist(field_name)
                if values:
                    return values
        return super().get_value(dictionary)


class PatientReportImageSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = PatientReportImage
        fields = ("id", "url", "created_at")
        read_only_fields = fields

    def get_url(self, obj):
        url = obj.image.url
        request = self.context.get("request")
        return request.build_absolute_uri(url) if request else url


class PatientReportSerializer(serializers.ModelSerializer):
    patient_id = serializers.UUIDField(read_only=True)
    uploaded_by = serializers.UUIDField(source="uploaded_by_id", read_only=True)
    uploaded_by_name = serializers.CharField(source="uploaded_by.full_name", read_only=True)
    images = PatientReportImageSerializer(many=True, read_only=True)
    files = RepeatedImageField(
        child=serializers.ImageField(),
        write_only=True,
        required=False,
        allow_empty=False,
    )

    class Meta:
        model = PatientReport
        fields = (
            "id",
            "patient_id",
            "label",
            "images",
            "files",
            "uploaded_by",
            "uploaded_by_name",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "patient_id",
            "images",
            "uploaded_by",
            "uploaded_by_name",
            "created_at",
            "updated_at",
        )

    def validate_label(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("A report label is required.")
        return value

    def validate(self, attrs):
        if self.instance is None and not attrs.get("files"):
            raise serializers.ValidationError(
                {
                    "files": (
                        "Upload at least one image using multipart/form-data; "
                        "repeat the 'files' field for multiple images."
                    )
                }
            )
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        files = validated_data.pop("files")
        report = PatientReport.objects.create(**validated_data)
        PatientReportImage.objects.bulk_create(
            [PatientReportImage(report=report, image=image) for image in files]
        )
        return report

    @transaction.atomic
    def update(self, instance, validated_data):
        files = validated_data.pop("files", [])
        report = super().update(instance, validated_data)
        if files:
            PatientReportImage.objects.bulk_create(
                [PatientReportImage(report=report, image=image) for image in files]
            )
        return report
