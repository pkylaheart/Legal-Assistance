from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0006_unique_booking_slot"),
    ]

    operations = [
        migrations.AddField(model_name="profile", name="barangay", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="profile", name="notify_messages", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="profile", name="notify_reminders", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="profile", name="notify_weekly", field=models.BooleanField(default=False)),
    ]
