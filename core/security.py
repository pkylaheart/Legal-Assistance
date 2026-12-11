"""Small security helpers: login limits and the 'phone must be verified' rule."""
from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.utils import timezone

from .models import LoginAttempt, get_profile

MAX_FAILED_LOGINS = 5
LOCKOUT_TIME = timedelta(minutes=15)


def client_ip(request):
    """The visitor's IP address. (On PythonAnywhere the real IP is in X-Real-IP.)"""
    ip = request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR")
    return ip or None


def too_many_failed_logins(username, ip):
    since = timezone.now() - LOCKOUT_TIME
    by_user = LoginAttempt.objects.filter(username__iexact=username, success=False, created_at__gte=since).count()
    by_ip = LoginAttempt.objects.filter(ip_address=ip, success=False, created_at__gte=since).count() if ip else 0
    # A bit higher limit per IP, since many people can share one IP (school, cafe)
    return by_user >= MAX_FAILED_LOGINS or by_ip >= MAX_FAILED_LOGINS * 4


def phone_verified_required(view):
    """Like @login_required, but citizens must also have verified their mobile number."""

    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_staff and not get_profile(request.user).phone_verified:
            messages.info(request, "Please verify your mobile number first.")
            return redirect("verify_phone")
        return view(request, *args, **kwargs)

    return wrapper
