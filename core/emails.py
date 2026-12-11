"""Emails that follow each person's Settings > Notifications choices.

* "Email me when I receive a message" (citizens) / "Email me when a citizen sends a message" (staff):
  every new bell notification is also sent by email.
* Weekly summaries are sent by the `send_weekly_summary` command.
* Appointment reminders (text message for citizens, a daily list for staff) come from `send_reminders`.

While testing, emails are printed in the terminal (EMAIL_BACKEND in settings). Sending never breaks the page that
caused it: a failed email is logged and the notification still exists in the bell.
"""
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.urls import reverse

logger = logging.getLogger(__name__)


def _profile(person):
    from .models import get_profile
    return get_profile(person)


def can_email(person, setting):
    """True when the person has an email address, switched this kind of email on, and (for citizens) verified the address."""
    if not (person.is_active and person.email):
        return False
    profile = _profile(person)
    if not getattr(profile, setting, False):
        return False
    return person.is_staff or profile.email_verified   # citizens must have verified the address first


def link_for(person, legal_request=None):
    base = getattr(settings, "SITE_URL", "").rstrip("/")
    if legal_request is not None:
        path = (reverse("staff_request_detail", args=[legal_request.pk]) if person.is_staff
                else f"{reverse('messages_inbox')}?r={legal_request.pk}")
    else:
        path = reverse("staff_notifications") if person.is_staff else reverse("notifications")
    return f"{base}{path}"


def email_alert(person, text, legal_request=None):
    """Send one bell notification by email, if this person asked for that."""
    if not can_email(person, "notify_messages"):
        return False
    settings_path = reverse("staff_profile") + "?tab=notifications" if person.is_staff else reverse("account_settings")
    body = (f"{text}\n\nOpen it here: {link_for(person, legal_request)}\n\n"
            f"You get this email because it is switched on in your settings. To stop it, go to "
            f"{getattr(settings, 'SITE_URL', '').rstrip('/')}{settings_path}")
    return _send(person, f"Atty. Shine Legal Assistance: {text[:70]}", body)


def _send(person, subject, body):
    try:
        return bool(send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [person.email], fail_silently=False))
    except Exception:
        logger.exception("Could not email %s", person.pk)
        return False
