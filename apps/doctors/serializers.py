from rest_framework import serializers

from apps.accounts.models import User
from .models import DoctorAssistant, DoctorProfile, Specialty


class SpecialtySerializer(serializers.ModelSerializer):
    class Meta:
        model = Specialty
        fields = ("id", "name", "focus_area")
        read_only_fields = fields


class DoctorPublicSerializer(serializers.ModelSerializer):
    hospital_ids = serializers.SerializerMethodField()
    hospitals = serializers.SerializerMethodField()
    chambers = serializers.SerializerMethodField()
    specialties = SpecialtySerializer(many=True, read_only=True)
    specialty = serializers.SerializerMethodField()
    specialization = serializers.SerializerMethodField()
    verification_status = serializers.CharField(read_only=True)

    class Meta:
        model = DoctorProfile
        fields = (
            "id", "professional_name", "profile_picture", "bio", "specialty",
            "specialties", "specialization",
            "qualifications", "experience_years", "consultation_fee",
            "languages", "hospital_ids", "hospitals", "chambers",
            "verification_status", "created_at", "updated_at",
        )
        read_only_fields = fields

    def get_hospital_ids(self, obj):
        return list(
            obj.chambers.filter(active=True, hospital__isnull=False)
            .values_list("hospital_id", flat=True)
            .distinct()
        )

    def get_hospitals(self, obj):
        hospitals = (
            obj.chambers.filter(active=True, hospital__isnull=False)
            .select_related("hospital")
        )
        seen = set()
        result = []
        for chamber in hospitals:
            hospital = chamber.hospital
            if hospital.id in seen:
                continue
            seen.add(hospital.id)
            result.append({"id": str(hospital.id), "name": hospital.name})
        return result

    def get_chambers(self, obj):
        return [
            {
                "id": str(chamber.id),
                "chamber_name": chamber.chamber_name,
                "address": chamber.address,
                "consultation_fee_override": chamber.consultation_fee_override,
                "hospital": (
                    {
                        "id": str(chamber.hospital.id),
                        "name": chamber.hospital.name,
                    }
                    if chamber.hospital else None
                ),
            }
            for chamber in obj.chambers.filter(active=True).select_related("hospital")
        ]

    def get_specialty(self, obj):
        specialty = self._get_first_specialty(obj)
        return specialty.name if specialty else ""

    def get_specialization(self, obj):
        specialty = self._get_first_specialty(obj)
        if specialty is None:
            return None
        return {
            "id": str(specialty.id),
            "name": specialty.name,
            "focus_area": specialty.focus_area,
        }

    def _get_first_specialty(self, obj):
        return next(iter(obj.specialties.all()), None)


class DoctorMeSerializer(DoctorPublicSerializer):
    class Meta(DoctorPublicSerializer.Meta):
        fields = DoctorPublicSerializer.Meta.fields + ("medical_registration_number",)


class DoctorWriteSerializer(serializers.ModelSerializer):
    specialties = serializers.PrimaryKeyRelatedField(
        queryset=Specialty.objects.filter(active=True),
        many=True,
        required=True,
    )

    class Meta:
        model = DoctorProfile
        fields = (
            "professional_name", "profile_picture", "bio", "specialties",
            "qualifications", "experience_years", "medical_registration_number",
            "consultation_fee", "languages",
        )


class DoctorAssistantSerializer(serializers.ModelSerializer):
    assistant_id = serializers.UUIDField(source="assistant.id", read_only=True)
    assistant_email = serializers.EmailField(source="assistant.email", read_only=True)
    assistant_name = serializers.CharField(source="assistant.full_name", read_only=True)

    class Meta:
        model = DoctorAssistant
        fields = (
            "id", "assistant_id", "assistant_email", "assistant_name", "active",
            "can_view_patient_profiles", "can_manage_chambers",
            "created_at", "updated_at",
        )
        read_only_fields = (
            "id", "assistant_id", "assistant_email", "assistant_name",
            "created_at", "updated_at",
        )


class DoctorAssistantCreateSerializer(serializers.Serializer):
    assistant_id = serializers.UUIDField()
    active = serializers.BooleanField(default=True)
    can_view_patient_profiles = serializers.BooleanField(default=False)
    can_manage_chambers = serializers.BooleanField(default=False)

    def validate_assistant_id(self, value):
        try:
            assistant = User.objects.get(id=value)
        except User.DoesNotExist:
            raise serializers.ValidationError("Assistant account does not exist.")
        if assistant.role != User.Role.ASSISTANT:
            raise serializers.ValidationError("The selected user is not an assistant.")
        if not assistant.is_active or assistant.account_status != User.AccountStatus.ACTIVE:
            raise serializers.ValidationError("The assistant account is not active.")
        return assistant
