"""Send text messages (SMS).

Pick ONE way by setting it in the WSGI file (or environment):

1. Twilio (works on a FREE PythonAnywhere account)
     TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER
2. Semaphore (Philippine SMS service; free PythonAnywhere accounts may block it)
     SEMAPHORE_API_KEY
3. Nothing set: the text is only printed in the server log (for testing).
"""
import base64
import json
import logging
import urllib.parse
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)


def to_international(number):
    """09171234567 -> +639171234567 (Twilio needs the +63 format)."""
    digits = "".join(ch for ch in number if ch.isdigit())
    if digits.startswith("0"):
        digits = "63" + digits[1:]
    return "+" + digits


def send_with_twilio(number, text):
    sid = settings.TWILIO_ACCOUNT_SID
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    data = urllib.parse.urlencode({
        "From": settings.TWILIO_FROM_NUMBER,
        "To": to_international(number),
        "Body": text,
    }).encode()
    login = base64.b64encode(f"{sid}:{settings.TWILIO_AUTH_TOKEN}".encode()).decode()
    req = urllib.request.Request(url, data=data, headers={"Authorization": f"Basic {login}"})
    # urllib uses PythonAnywhere's proxy automatically, so this works on free accounts
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status in (200, 201)


def send_with_semaphore(number, text):
    data = urllib.parse.urlencode({
        "apikey": settings.SEMAPHORE_API_KEY,
        "number": number,
        "message": text,
        "sendername": getattr(settings, "SEMAPHORE_SENDER_NAME", ""),
    }).encode()
    with urllib.request.urlopen("https://api.semaphore.co/api/v4/messages", data=data, timeout=15) as resp:
        body = json.loads(resp.read().decode() or "[]")
    return resp.status == 200 and bool(body)


def send_sms(number, text):
    """Return True if the text was sent (or printed while testing)."""
    try:
        if getattr(settings, "TWILIO_ACCOUNT_SID", ""):
            return send_with_twilio(number, text)
        if getattr(settings, "SEMAPHORE_API_KEY", ""):
            return send_with_semaphore(number, text)
    except Exception:
        logger.exception("SMS sending failed")
        return False
    print(f"\n[SMS to {number}] {text}\n")  # testing only: shows in the server log
    return True
