import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("core", "0004_profile_city"),
    ]

    operations = [
        migrations.CreateModel(
            name="IdVerification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("id_type", models.CharField(choices=[("PhilSys National ID", "PhilSys National ID"), ("Driver's license", "Driver's license"), ("Passport", "Passport"), ("UMID", "UMID"), ("Postal ID", "Postal ID"), ("Voter's ID", "Voter's ID"), ("PRC ID", "PRC ID"), ("Senior Citizen ID", "Senior Citizen ID"), ("PWD ID", "PWD ID")], max_length=40)),
                ("front", models.FileField(upload_to="id-checks/")),
                ("back", models.FileField(upload_to="id-checks/")),
                ("how", models.CharField(choices=[("scan", "Scanned with phone camera"), ("upload", "Uploaded photos")], default="upload", max_length=10)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("verified", "Verified"), ("rejected", "Rejected")], default="pending", max_length=10)),
                ("reject_reason", models.CharField(blank=True, max_length=200)),
                ("submitted_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("reviewed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="id_check", to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
