from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0003_cancelled_status_mode_labels"),
    ]

    operations = [
        migrations.RenameField(model_name="profile", old_name="barangay", new_name="city"),
        migrations.AlterField(
            model_name="profile",
            name="city",
            field=models.CharField(blank=True, max_length=80),
        ),
    ]
