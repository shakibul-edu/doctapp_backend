from rest_framework import serializers

from apps.accounts.models import User

from .models import PatientProfile


class ManagedPatientSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    patient_profile_id = serializers.SerializerMethodField()
    date_of_birth = serializers.SerializerMethodField()
    gender = serializers.SerializerMethodField()
    profile_picture = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            "id",
            "patient_profile_id",
            "full_name",
            "email",
            "phone_number",
            "date_of_birth",
            "gender",
            "profile_picture",
        )
        read_only_fields = fields

    def get_patient_profile_id(self, obj):
        profile = getattr(obj, "patient_profile", None)
        return profile.id if profile else None

    def get_date_of_birth(self, obj):
        profile = getattr(obj, "patient_profile", None)
        return profile.date_of_birth if profile else None

    def get_gender(self, obj):
        profile = getattr(obj, "patient_profile", None)
        return profile.gender if profile else ""

    def get_profile_picture(self, obj):
        profile = getattr(obj, "patient_profile", None)
        if not profile or not profile.profile_picture:
            return None
        url = profile.profile_picture.url
        request = self.context.get("request")
        return request.build_absolute_uri(url) if request else url


class PatientProfileSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)

    class Meta:
        model = PatientProfile
        fields = (
            "id", "email", "date_of_birth", "gender", "address",
            "profile_picture", "emergency_contact_name",
            "emergency_contact_phone", "created_at", "updated_at",
        )
        read_only_fields = ("id", "email", "created_at", "updated_at")
