from django.db import migrations, models


class Migration(migrations.Migration):
    """Adds the "Cancelled" status and shows meeting types as "Face to face" / "Online"."""

    dependencies = [
        ("core", "0002_verification_tracking_support"),
    ]

    operations = [
        migrations.AlterField(
            model_name="legalrequest",
            name="status",
            field=models.CharField(
                choices=[
                    ("Submitted", "Submitted"),
                    ("Under review", "Under review"),
                    ("Need more info", "Need more info"),
                    ("Scheduled", "Scheduled"),
                    ("Answered", "Answered"),
                    ("Referred to Atty. Shine", "Referred to Atty. Shine"),
                    ("Referred to another office", "Referred to another office"),
                    ("Action in progress", "Action in progress"),
                    ("Completed", "Completed"),
                    ("Resolved", "Resolved"),
                    ("Closed", "Closed"),
                    ("Declined", "Declined"),
                    ("Cancelled", "Cancelled"),
                ],
                default="Submitted",
                max_length=40,
            ),
        ),
        migrations.AlterField(
            model_name="legalrequest",
            name="mode",
            field=models.CharField(
                blank=True,
                choices=[("In person", "Face to face"), ("Online (video call)", "Online")],
                max_length=30,
            ),
        ),
    ]
