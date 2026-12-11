from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0005_idverification"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="legalrequest",
            constraint=models.UniqueConstraint(
                condition=models.Q(("kind", "book"), models.Q(("status__in", ["Declined", "Closed", "Cancelled"])), _negated=True),
                fields=("appointment_date", "appointment_time"),
                name="one_live_booking_per_slot",
            ),
        ),
    ]
