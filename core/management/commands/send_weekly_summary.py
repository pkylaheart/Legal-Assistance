"""Weekly summary emails. Run once a week (PythonAnywhere: Tasks tab, e.g. every Monday 07:00).

    python manage.py send_weekly_summary

* Citizens with "Email me a weekly summary of my requests" on and a verified email: where each open request stands.
* Staff with "Email me a weekly summary of requests" on: new requests, waiting for a reply, upcoming appointments and the average rating.
"""
import datetime

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db.models import Avg
from django.utils import timezone

from core.emails import _send, can_email
from core.live import staff_queue_counts
from core.models import Feedback, LegalRequest
from core.schedule import today


class Command(BaseCommand):
    help = "Email the weekly summary to everyone who switched it on."

    def handle(self, *args, **options):
        week_ago = timezone.now() - datetime.timedelta(days=7)
        sent = 0
        User = get_user_model()

        queue = staff_queue_counts()
        new_requests = LegalRequest.objects.filter(created_at__gte=week_ago).count()
        upcoming = LegalRequest.objects.filter(kind="book", status="Scheduled", appointment_date__gte=today(),
                                               appointment_date__lte=today() + datetime.timedelta(days=7)).count()
        avg = Feedback.objects.filter(created_at__gte=week_ago).aggregate(a=Avg("rating"))["a"]
        for person in User.objects.filter(is_staff=True, is_active=True):
            if not can_email(person, "notify_weekly"):
                continue
            body = (f"Your week at a glance\n\nNew requests this week: {new_requests}\n"
                    f"Waiting for our reply now: {queue['requests']}\nNew appointment requests to confirm: {queue['appointments']}\n"
                    f"Confirmed appointments in the next 7 days: {upcoming}\n"
                    f"Average rating this week: {round(avg, 1) if avg else 'no ratings yet'}\n")
            sent += _send(person, "Weekly summary: Legal Assistance", body)

        for person in User.objects.filter(is_staff=False, is_active=True):
            if not can_email(person, "notify_weekly"):
                continue
            open_items = [r for r in person.legal_requests.all() if r.is_open]
            if not open_items:
                continue
            lines = "\n".join(f"- {r.reference} {r.title[:60]}: {r.status}" for r in open_items[:15])
            sent += _send(person, "Your weekly summary: Atty. Shine Legal Assistance",
                          f"Here is where your open requests stand this week:\n\n{lines}\n\nLog in to see the details and reply to the office.")
        self.stdout.write(self.style.SUCCESS(f"Weekly summaries sent: {sent}."))
