import uuid

from django.db import migrations, models
from django.db.models.functions.text import Lower


def migrate_legacy_specialties(apps, schema_editor):
    DoctorProfile = apps.get_model("doctors", "DoctorProfile")
    Specialty = apps.get_model("doctors", "Specialty")
    specialties_by_name = {}

    for doctor in DoctorProfile.objects.all().iterator():
        name = doctor.specialty.strip()
        if not name:
            continue
        key = name.casefold()
        specialty = specialties_by_name.get(key)
        if specialty is None:
            specialty = Specialty.objects.create(name=name)
            specialties_by_name[key] = specialty
        doctor.specialties.add(specialty)


def restore_legacy_specialties(apps, schema_editor):
    DoctorProfile = apps.get_model("doctors", "DoctorProfile")
    for doctor in DoctorProfile.objects.all().iterator():
        specialty = doctor.specialties.order_by("name").first()
        doctor.specialty = specialty.name if specialty else ""
        doctor.save(update_fields=["specialty"])


class Migration(migrations.Migration):
    dependencies = [
        ("doctors", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="Specialty",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("name", models.CharField(max_length=100)),
                ("active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "ordering": ["name"],
                "constraints": [
                    models.UniqueConstraint(
                        Lower("name"),
                        name="unique_specialty_name_case_insensitive",
                    )
                ],
            },
        ),
        migrations.AddField(
            model_name="doctorprofile",
            name="specialties",
            field=models.ManyToManyField(
                blank=True,
                related_name="doctors",
                to="doctors.specialty",
            ),
        ),
        migrations.RunPython(migrate_legacy_specialties, restore_legacy_specialties),
        migrations.RemoveField(
            model_name="doctorprofile",
            name="specialty",
        ),
    ]
