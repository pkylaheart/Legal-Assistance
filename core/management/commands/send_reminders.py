"""Appointment reminders. Run once a day in the morning (PythonAnywhere: Tasks tab, e.g. 07:00).

    python manage.py send_reminders

* Citizens with "Text me appointment reminders" on: a text message and a bell notification the day before a confirmed
  appointment.
* Staff with "Remind me about appointments for the day" on: one bell notification listing today's confirmed appointments.

Safe to run more than once a day: the same reminder is never sent twice.
"""
import datetime

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import LegalRequest, Notification, get_profile, notify
from core.schedule import today
from core.sms import send_sms


def _time_label(a):
    return f"{a.appointment_date:%A, %B} {a.appointment_date.day} at {a.appointment_time}"


def _already(user, legal_request, text):
    return Notification.objects.filter(user=user, request=legal_request, text=text, created_at__date=timezone.localdate()).exists()


class Command(BaseCommand):
    help = "Send appointment reminders (citizens: the day before; staff: the day's list)."

    def handle(self, *args, **options):
        now = today()
        tomorrow = now + datetime.timedelta(days=1)
        sent_citizens = sent_staff = 0

        for appt in (LegalRequest.objects.filter(kind="book", status="Scheduled", appointment_date=tomorrow)
                     .select_related("user")):
            profile = get_profile(appt.user)
            if not profile.notify_reminders:
                continue
            text = f"Reminder: your appointment with Atty. Shine is tomorrow, {_time_label(appt)}."
            if _already(appt.user, appt, text):
                continue
            notify(appt.user, text, appt)
            if profile.phone and profile.phone_verified:
                send_sms(profile.phone, text + " Please arrive 15 minutes early and bring a valid ID.")
            sent_citizens += 1

        todays = list(LegalRequest.objects.filter(kind="book", status="Scheduled", appointment_date=now)
                      .select_related("user").order_by("appointment_time"))
        if todays:
            lines = "; ".join(f"{a.appointment_time} {a.user.get_full_name() or a.user.username}" for a in todays)
            text = f"Today you have {len(todays)} appointment{'s' if len(todays) != 1 else ''}: {lines}"[:200]
            for person in get_user_model().objects.filter(is_staff=True, is_active=True):
                if get_profile(person).notify_reminders and not _already(person, None, text):
                    notify(person, text)
                    sent_staff += 1

        self.stdout.write(self.style.SUCCESS(f"Reminders sent: {sent_citizens} citizen(s), {sent_staff} staff."))
