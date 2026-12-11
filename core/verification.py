"""Send and check 6-digit verification codes (phone, email, password reset).

Safety rules:
- A code expires after 5 minutes.
- Only 5 wrong tries per code. After that, the person must ask for a new code.
- They must wait 60 seconds before asking for another code (cooldown).
- At most 5 codes per hour for the same person and purpose.
- Codes are stored hashed, never as plain text.
"""
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .models import VerificationCode
from .sms import send_sms

logger = logging.getLogger(__name__)

CODE_LIFETIME = timedelta(minutes=5)
RESEND_COOLDOWN = timedelta(seconds=60)
MAX_ATTEMPTS = 5
MAX_SENDS_PER_HOUR = 5


def seconds_until_resend(user, purpose):
    """How many seconds the person still has to wait before asking for a new code (0 = they can ask now)."""
    last = VerificationCode.objects.filter(user=user, purpose=purpose).first()
    if last is None:
        return 0
    wait = (last.created_at + RESEND_COOLDOWN) - timezone.now()
    return max(0, int(wait.total_seconds()))


def send_code(user, purpose, channel, sent_to):
    """Create a new code and send it. Returns (ok, message_for_the_user)."""
    wait = seconds_until_resend(user, purpose)
    if wait > 0:
        return False, f"Please wait {wait} seconds before asking for a new code."

    one_hour_ago = timezone.now() - timedelta(hours=1)
    sent_this_hour = VerificationCode.objects.filter(user=user, purpose=purpose, created_at__gte=one_hour_ago).count()
    if sent_this_hour >= MAX_SENDS_PER_HOUR:
        return False, "Too many codes were requested. Please try again after an hour."

    code = f"{secrets.randbelow(1_000_000):06d}"  # random 6 digits, e.g. 048213

    with transaction.atomic():
        # Older codes for the same purpose stop working once a new one is sent
        VerificationCode.objects.filter(user=user, purpose=purpose, used=False).update(used=True)
        VerificationCode.objects.create(
            user=user,
            purpose=purpose,
            channel=channel,
            sent_to=sent_to,
            code_hash=make_password(code),
            expires_at=timezone.now() + CODE_LIFETIME,
        )

    text = f"Your Atty. Shine Legal Assistance code is {code}. It expires in 5 minutes. Do not share this code with anyone."
    try:
        if channel == "sms":
            delivered = send_sms(sent_to, text)
        else:
            delivered = send_mail("Your verification code", text, settings.DEFAULT_FROM_EMAIL, [sent_to]) == 1
    except Exception:  # never show technical errors to the user
        logger.exception("Could not send %s code to user %s", channel, user.pk)
        delivered = False

    if not delivered:
        return False, "We couldn't send the code right now. Please try again in a few minutes."
    if settings.SMS_DEMO_SHOW_CODE:
        return True, f"Demo mode: your code is {code}."
    return True, "We sent you a 6-digit code."


def check_code(user, purpose, code):
    """Check the code the person typed. Returns (ok, message_for_the_user)."""
    code = (code or "").strip()
    if not (code.isdigit() and len(code) == 6):
        return False, "Enter the 6-digit code."

    latest = VerificationCode.objects.filter(user=user, purpose=purpose, used=False).first()
    if latest is None or latest.expires_at < timezone.now():
        return False, "This code has expired. Please ask for a new one."
    if latest.attempts >= MAX_ATTEMPTS:
        return False, "Too many wrong tries. Please ask for a new code."

    # Count this try first (F() makes it safe even if two tries happen at once)
    VerificationCode.objects.filter(pk=latest.pk).update(attempts=F("attempts") + 1)

    if not check_password(code, latest.code_hash):
        tries_left = MAX_ATTEMPTS - (latest.attempts + 1)
        if tries_left <= 0:
            return False, "Too many wrong tries. Please ask for a new code."
        return False, f"Wrong code. You have {tries_left} {'try' if tries_left == 1 else 'tries'} left."

    VerificationCode.objects.filter(pk=latest.pk).update(used=True)
    return True, "Verified."
