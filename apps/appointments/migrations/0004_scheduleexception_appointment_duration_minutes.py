from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("appointments", "0003_reconcile_legacy_schema"),
    ]

    operations = [
        migrations.AddField(
            model_name="scheduleexception",
            name="appointment_duration_minutes",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
