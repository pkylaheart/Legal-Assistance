"""Pages for the public and for citizens."""
import calendar
import functools
import datetime

from django.db import IntegrityError, transaction
from django.db.models import OuterRef, Subquery
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.forms.utils import ErrorDict
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods

from . import verification
from .data import HOME_FAQS, PRACTICE_AREAS, get_area
from .forms import (REQUEST_FORMS, SLOT_TAKEN_MSG, BookingForm, CitizenDocumentForm, CitizenFeedbackForm, CodeForm, ContactForm, EmailLoginForm, ForgotPasswordForm,
                    IdForm, MessageForm, NewPasswordForm, ProfileForm, RegisterForm)
from . import supportbot
from .models import (FAQ, Announcement, Attachment, ContactMessage, Feedback, IdVerification, LegalRequest, LoginAttempt, Message, Notification, Profile, StatusHistory,
                     SupportChat, SupportMessage, VerificationCode, get_profile, id_status, notify, notify_staff)
from .textcheck import RUDE_MSG, is_gibberish, is_rude
from .activity import log_activity
from .permissions import staff_role
from .validators import INLINE_TYPES
from .security import client_ip, phone_verified_required, too_many_failed_logins
from .schedule import calendar_payload, month_links, today
from .data import ID_TYPES

KIND_INFO = {
    "ask": {"title": "Ask a legal question", "desc": "Get a reply in your chat. No meeting needed."},
    "complain": {"title": "File a complaint", "desc": "Report something that happened to you."},
    "book": {"title": "Book an appointment", "desc": "Meet Atty. Shine in person or online."},
}


# ---------- Public pages ----------

AREA_PICTURES = {"family": "area-family.webp", "labor": "area-labor.webp", "property": "area-property.webp",
                 "civil": "area-civil.webp", "women": "area-women.webp", "criminal": "area-criminal.webp"}

MAX_ACTIVE_APPOINTMENTS = 2   # stops people from spamming the calendar


def active_appointments(user):
    return user.legal_requests.filter(kind="book", status__in=LegalRequest.ACTIVE_APPOINTMENT).order_by("appointment_date")


def home(request):
    areas = [dict(area, picture=AREA_PICTURES.get(area["icon"], "area-criminal.webp")) for area in PRACTICE_AREAS]
    week_appointments = []
    # Right after logging in, show this week's appointments in a pop-up (only once)
    if request.user.is_authenticated and request.session.pop("show_week_popup", False):
        start = today()
        week_appointments = list(active_appointments(request.user).filter(
            appointment_date__gte=start, appointment_date__lte=start + datetime.timedelta(days=7)))
    return render(request, "core/home.html", {"areas": areas, "home_faqs": HOME_FAQS, "week_appointments": week_appointments})


def about(request):
    return render(request, "core/about.html")


@require_http_methods(["GET", "POST"])
def contact(request):
    if request.method == "POST":
        # A previous success state must not leak into a later invalid submission.
        request.session.pop("contact_sent_name", None)
        form = ContactForm(request.POST)
        if form.is_valid():
            contact_message = form.save()
            notify_staff(f"New contact inquiry from {contact_message.name}: {contact_message.topic}")
            # The value is consumed on the redirected GET, so the confirmation appears once.
            request.session["contact_sent_name"] = contact_message.name.strip().split()[0]
            return redirect("contact")
    else:
        initial = {}
        if request.user.is_authenticated:
            initial = {
                "name": request.user.get_full_name(),
                "email": request.user.email,
                "phone": get_profile(request.user).phone,
            }
        form = ContactForm(initial=initial)

    contact_sent_name = request.session.pop("contact_sent_name", None) if request.method == "GET" else None
    return render(request, "core/contact.html", {
        "form": form,
        "contact_sent": bool(contact_sent_name),
        "contact_sent_name": contact_sent_name or "there",
    })


def area_detail(request, slug):
    area = get_area(slug)
    if area is None:
        raise Http404
    from .topic_data import TOPIC_CASES
    return render(request, "core/area.html", {"area": area, "cases": TOPIC_CASES.get(slug, [])})


def remove_unfinished_signups(email, phone):
    """Delete old sign-ups that never verified their number, so the same email/number can sign up again."""
    unfinished = User.objects.filter(is_staff=False, profile__phone_verified=False)
    unfinished.filter(email__iexact=email).delete()
    unfinished.filter(profile__phone=phone).delete()


def person_verifying(request):
    """The account being verified: the logged-in user, or someone who just signed up."""
    if request.user.is_authenticated:
        return request.user
    pending = request.session.get("pending_user_id")
    return User.objects.filter(pk=pending, is_staff=False).first() if pending else None


@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect("after_login")
    if request.method == "POST":
        form = RegisterForm(request.POST)
        if form.is_valid():
            remove_unfinished_signups(form.cleaned_data["email"], form.cleaned_data["phone"])
            user = form.save()
            # Not logged in yet: the account only works after the number is verified
            request.session["pending_user_id"] = user.pk
            ok, msg = verification.send_code(user, VerificationCode.VERIFY_PHONE, "sms", get_profile(user).phone)
            (messages.success if ok else messages.error)(request, msg)
            return redirect("verify_phone")
    else:
        form = RegisterForm()
    return render(request, "registration/register.html", {"form": form})


class SafeLoginView(auth_views.LoginView):
    """Normal Django login, but blocks someone after 5 wrong passwords for 15 minutes."""

    template_name = "registration/login.html"
    redirect_authenticated_user = True
    authentication_form = EmailLoginForm

    def post(self, request, *args, **kwargs):
        username = (request.POST.get("username") or "").strip()[:150]
        ip = client_ip(request)
        if too_many_failed_logins(username, ip):
            form = self.get_form()
            form._errors = ErrorDict()  # show our message without even checking the password
            form.cleaned_data = {}
            form.add_error(None, "Too many wrong tries. Please wait 15 minutes, or reset your password.")
            return self.render_to_response(self.get_context_data(form=form))
        response = super().post(request, *args, **kwargs)
        LoginAttempt.objects.create(username=username, ip_address=ip, success=request.user.is_authenticated)
        return response

    def form_valid(self, form):
        user = form.get_user()
        if not user.is_staff and not get_profile(user).phone_verified:
            # Right password, but the number was never verified: verify first, then they are logged in
            self.request.session["pending_user_id"] = user.pk
            ok, msg = verification.send_code(user, VerificationCode.VERIFY_PHONE, "sms", get_profile(user).phone)
            (messages.success if ok else messages.error)(self.request, msg)
            return redirect("verify_phone")
        return super().form_valid(form)


# ---------- Verification (phone, email) ----------

@require_http_methods(["GET", "POST"])
def verify_phone(request):
    user = person_verifying(request)
    if user is None:
        return redirect("login")
    profile = get_profile(user)
    if profile.phone_verified:
        return redirect("after_login")
    purpose = VerificationCode.VERIFY_PHONE
    form = CodeForm()
    if request.method == "POST":
        if "resend" in request.POST:
            ok, msg = verification.send_code(user, purpose, "sms", profile.phone)
            (messages.success if ok else messages.error)(request, msg)
            return redirect("verify_phone")
        form = CodeForm(request.POST)
        if form.is_valid():
            ok, msg = verification.check_code(user, purpose, form.cleaned_data["code"])
            if ok:
                profile.phone_verified = True
                profile.save(update_fields=["phone_verified"])
                if not request.user.is_authenticated:
                    login(request, user, backend="core.backends.EmailOrUsernameBackend")
                    request.session.pop("pending_user_id", None)
                return redirect("after_login")
            form.add_error("code", msg)
    return render(request, "registration/verify_code.html", {
        "form": form, "title": "Verify your number", "sent_to": profile.phone,
        "intro": "We sent a 6-digit code by text to", "button": "Verify",
        "wait": verification.seconds_until_resend(user, purpose),
        "edit_url": "profile" if request.user.is_authenticated else "register", "edit_text": "Wrong number?",
    })


@login_required
@require_http_methods(["GET", "POST"])
def verify_email(request):
    profile = get_profile(request.user)
    if profile.email_verified:
        return redirect("profile")
    purpose = VerificationCode.VERIFY_EMAIL
    form = CodeForm()
    if request.method == "POST":
        if "resend" in request.POST:
            ok, msg = verification.send_code(request.user, purpose, "email", request.user.email)
            (messages.success if ok else messages.error)(request, msg)
            return redirect("verify_email")
        form = CodeForm(request.POST)
        if form.is_valid():
            ok, msg = verification.check_code(request.user, purpose, form.cleaned_data["code"])
            if ok:
                profile.email_verified = True
                profile.save(update_fields=["email_verified"])
                messages.success(request, "Your email is verified.")
                return redirect("profile")
            form.add_error("code", msg)
    return render(request, "registration/verify_code.html", {
        "form": form, "title": "Verify your email", "sent_to": request.user.email,
        "intro": "We sent a 6-digit code by email to", "button": "Verify",
        "wait": verification.seconds_until_resend(request.user, purpose),
        "edit_url": "profile", "edit_text": "Wrong email?",
    })


# ---------- Forgot password (3 steps) ----------
# We never say whether an account exists, so strangers can't use this page to check who has an account.

@require_http_methods(["GET", "POST"])
def forgot_password(request):
    form = ForgotPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        via = form.cleaned_data["via"]
        if via == "sms":
            target = form.cleaned_data["phone"]
            profile = Profile.objects.filter(phone=target, phone_verified=True).select_related("user").first()
        else:
            target = form.cleaned_data["email"].strip().lower()
            profile = Profile.objects.filter(user__email__iexact=target, email_verified=True).select_related("user").first()

        request.session["reset_user_id"] = profile.user_id if profile and profile.user.is_active else None
        request.session["reset_target"] = target
        request.session["reset_via"] = via
        request.session["reset_ok"] = False
        if request.session["reset_user_id"]:
            # We don't show errors here (like "wait 60 seconds") because that would reveal the account exists.
            ok, msg = verification.send_code(profile.user, VerificationCode.RESET_PASSWORD, via, target)
            if ok and settings.SMS_DEMO_SHOW_CODE:
                messages.success(request, msg)  # demo only: show the code under the boxes
        messages.info(request, "If an account matches, we sent it a 6-digit code. Didn't get it? Wait a minute and try again.")
        return redirect("forgot_code")
    return render(request, "registration/forgot_password.html", {"form": form})


@require_http_methods(["GET", "POST"])
def forgot_code(request):
    target = request.session.get("reset_target")
    if not target:
        return redirect("forgot_password")
    via = request.session.get("reset_via", "sms")
    user = User.objects.filter(pk=request.session.get("reset_user_id")).first()
    if request.method == "POST" and "resend" in request.POST:
        # Same answer whether or not the account exists, so this page can't be used to check who has one
        if user is not None:
            ok, msg = verification.send_code(user, VerificationCode.RESET_PASSWORD, via, target)
            if ok and settings.SMS_DEMO_SHOW_CODE:
                messages.success(request, msg)  # demo only
        messages.info(request, "If an account matches, we sent a new code. Please wait a minute before asking again.")
        return redirect("forgot_code")
    form = CodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if user is None:
            form.add_error("code", "Wrong or expired code.")
        else:
            ok, msg = verification.check_code(user, VerificationCode.RESET_PASSWORD, form.cleaned_data["code"])
            if ok:
                request.session["reset_ok"] = True
                return redirect("forgot_new")
            form.add_error("code", msg)
    return render(request, "registration/verify_code.html", {
        "form": form, "title": "Enter the code", "sent_to": target,
        "intro": "We texted a 6-digit code to" if via == "sms" else "We emailed a 6-digit code to",
        "button": "Continue", "wait": 0, "back_login": True,
    })


@require_http_methods(["GET", "POST"])
def forgot_new(request):
    user = User.objects.filter(pk=request.session.get("reset_user_id")).first()
    if user is None or not request.session.get("reset_ok"):
        return redirect("forgot_password")
    form = NewPasswordForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        for key in ("reset_user_id", "reset_target", "reset_ok"):
            request.session.pop(key, None)
        messages.success(request, "Password updated. Log in with your new password.")
        return redirect("login")
    return render(request, "registration/forgot_new.html", {"form": form})


@login_required
def after_login(request):
    """Send staff to the staff dashboard and citizens to Home (citizens have no dashboard, like the prototype)."""
    if request.user.is_staff:
        return redirect("staff_dashboard")
    next_url = request.GET.get("next", "")
    # Only follow "next" if it points to our own site (stops "open redirect" tricks)
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(next_url)
    request.session["show_week_popup"] = True
    return redirect("home")


# ---------- Citizen account pages ----------

@phone_verified_required
def choose_help(request):
    return render(request, "core/choose_help.html", {"kinds": KIND_INFO})


@phone_verified_required
def request_new(request, kind):
    """Ask a question / File a complaint (the 3-step wizard). Booking has its own view: book_new."""
    if kind == "book":
        return book_new(request)
    if kind not in REQUEST_FORMS:
        raise Http404
    FormClass = REQUEST_FORMS[kind]
    profile = get_profile(request.user)

    if request.method == "POST":
        form = FormClass(request.POST, request.FILES)
        if form.is_valid():
            legal_request = form.save(commit=False)
            legal_request.user = request.user
            legal_request.kind = kind
            if kind == "complain":
                legal_request.title = f"Complaint against {legal_request.against}"
            legal_request.save()
            StatusHistory.objects.create(request=legal_request, new_status=legal_request.status, changed_by=request.user, note="Request sent")
            for kind_name in ("valid_id", "evidence"):
                uploaded = getattr(legal_request, kind_name)
                if uploaded:
                    Attachment.objects.create(request=legal_request, kind=kind_name, file=uploaded, uploaded_by=request.user)

            Message.objects.create(request=legal_request, sender=request.user, role="citizen",
                                   text=(legal_request.title + "\n\n" if kind == "ask" else "") + legal_request.details)
            Message.objects.create(request=legal_request, role="system",
                                   text="We received your request. Our staff will review it and message you here.")
            notify(request.user, f'We received your request "{legal_request.title}"', legal_request)
            notify_staff(f'New {legal_request.get_kind_display().lower()} from {request.user.get_full_name() or request.user.username}: "{legal_request.title}"', legal_request)
            return redirect("request_submitted", pk=legal_request.pk)
    else:
        form = FormClass(initial={"practice_area": request.GET.get("area", ""), "title": request.GET.get("title", "")[:200] if kind == "ask" else ""})

    context = {"form": form, "kind": kind, "info": KIND_INFO[kind], "profile": profile}
    return render(request, "core/request_wizard.html", context)


# ---------- Booking (prototype: 4 steps, needs a verified ID first) ----------

BOOK_STEP_OF_FIELD = {"appointment_date": 0, "appointment_time": 1, "mode": 2, "details": 3}
LIMIT_MSG = "You can only have 2 appointments at a time."
PENDING_ONLY = ["Submitted", "Under review", "Need more info"]   # prototype "Pending": the only ones a citizen may edit or cancel


def book_context(request, **extra):
    """Shared context for the booking page (ID gate, the 4-step form and the 'already booked' card)."""
    status = id_status(request.user)
    row = IdVerification.objects.filter(user=request.user).only("status", "reject_reason", "reviewed_by").first()
    ctx = {"id_reject_reason": row.reject_reason if row and row.status == "rejected" else "",
           "id_status": status, "id_types": ID_TYPES, "id_sides": [("front", "Front of your ID"), ("back", "Back of your ID")]}
    ctx.update(extra)
    return ctx


def slot_lost(request, form, moving, wants_new):
    """Someone else took the time between the page check and the save (the database refused the double booking)."""
    if moving:
        moving.refresh_from_db()
    form.add_error("appointment_time", SLOT_TAKEN_MSG)
    payload = calendar_payload(request.user, exclude_pk=moving.pk if moving else None)
    initial = {"date": request.POST.get("appointment_date", ""), "time": "", "mode": request.POST.get("mode") or "In person", "step": 1}
    ctx = book_context(request, form=form, moving=moving, wants_new=wants_new, calendar=payload, initial=initial,
                       moving_label=(f"Editing your {moving.appointment_date:%a, %b} {moving.appointment_date.day} appointment" if moving else
                                     ("Another booking" if wants_new else "")))
    return render(request, "core/book_wizard.html", ctx)


@phone_verified_required
def book_new(request):
    user = request.user
    status = id_status(user)
    active = list(active_appointments(user))

    # Rescheduling one pending appointment (prototype bookMode 'resched', from "Edit")
    moving = None
    move_id = request.POST.get("move") or request.GET.get("move")
    if move_id:
        moving = get_object_or_404(LegalRequest, pk=move_id, user=user, kind="book", status__in=PENDING_ONLY)
    wants_new = request.GET.get("new") == "1" or request.POST.get("new") == "1"

    # 1. ID gate: no booking until staff verified the ID (enforced here, not only in the page)
    if status != "verified":
        if request.method == "POST":
            messages.error(request, "Please verify your ID first.")
        return render(request, "core/book_wizard.html", book_context(request, form=None, id_form=IdForm()))

    # 2. Already has appointments -> show them (prototype bookBlocked)
    if not moving and active and not wants_new:
        return render(request, "core/book_choice.html", {"active": active, "can_add": len(active) < MAX_ACTIVE_APPOINTMENTS})

    if request.method == "POST":
        # 3. The 2-appointment limit is checked first, like the prototype's bookNow
        if not moving and len(active) >= MAX_ACTIVE_APPOINTMENTS:
            messages.error(request, LIMIT_MSG)
            return redirect("request_new", kind="book")
        form = BookingForm(request.POST, moving=moving)
        if form.is_valid():
            day, time, mode = form.cleaned_data["appointment_date"], form.cleaned_data["appointment_time"], form.cleaned_data["mode"]
            if moving:
                old_status = moving.status
                moving.appointment_date, moving.appointment_time, moving.mode = day, time, mode
                moving.status = "Submitted"
                try:
                    with transaction.atomic():
                        moving.save()
                except IntegrityError:
                    return slot_lost(request, form, moving, wants_new)
                StatusHistory.objects.create(request=moving, old_status=old_status, new_status="Submitted",
                                             changed_by=user, note="Time changed by the citizen")
                Message.objects.create(request=moving, role="system",
                                       text=f"You asked to move this appointment to {day:%a, %b} {day.day}, {time}. Staff will confirm it.")
                notify_staff(f'{user.get_full_name() or user.username} asked to move {moving.reference} to {day:%b} {day.day}, {time}', moving)
                return redirect("request_submitted", pk=moving.pk)
            legal_request = form.save(commit=False)
            legal_request.user = user
            legal_request.kind = "book"
            legal_request.practice_area = "Not sure"
            legal_request.title = legal_request.details[:48]
            try:
                with transaction.atomic():
                    legal_request.save()
            except IntegrityError:
                return slot_lost(request, form, moving, wants_new)
            StatusHistory.objects.create(request=legal_request, new_status=legal_request.status, changed_by=user, note="Request sent")
            Message.objects.create(request=legal_request, sender=user, role="citizen", text=legal_request.details)
            Message.objects.create(request=legal_request, role="system",
                                   text="We received your appointment request. Staff will confirm it here.")
            notify(user, f'We received your request "{legal_request.title}"', legal_request)
            notify_staff(f'New appointment request from {user.get_full_name() or user.username}: {legal_request.appointment_date:%b} {legal_request.appointment_date.day}, {legal_request.appointment_time}', legal_request)
            return redirect("request_submitted", pk=legal_request.pk)
        first_bad = min((BOOK_STEP_OF_FIELD.get(f, 0) for f in form.errors), default=0)
    else:
        form, first_bad = BookingForm(moving=moving), 0

    payload = calendar_payload(user, exclude_pk=moving.pk if moving else None)
    bound = request.method == "POST"
    initial = {
        "date": request.POST.get("appointment_date", "") if bound else (moving.appointment_date.isoformat() if moving else ""),
        "time": request.POST.get("appointment_time", "") if bound else "",
        "mode": (request.POST.get("mode") if bound else (moving.mode if moving else "")) or "In person",
        "step": first_bad,
    }
    ctx = book_context(request, form=form, moving=moving, wants_new=wants_new, calendar=payload, initial=initial,
                       moving_label=(f"Editing your {moving.appointment_date:%a, %b} {moving.appointment_date.day} appointment" if moving else
                                     ("Another booking" if wants_new else "")))
    return render(request, "core/book_wizard.html", ctx)


@phone_verified_required
@require_http_methods(["POST"])
def id_submit(request):
    """Save the one-time ID check. Staff review the photos (Staff > ID verification); the citizen is told the result."""
    if id_status(request.user) in ("pending", "verified"):
        return redirect("request_new", kind="book")   # already sent; nothing to change from the page
    form = IdForm(request.POST, request.FILES)
    if not form.is_valid():
        return render(request, "core/book_wizard.html", book_context(request, form=None, id_form=form,
                                                                   id_picked=request.POST.get("id_type", ""),
                                                                   id_how=request.POST.get("id_how", "scan")))
    row = IdVerification.objects.filter(user=request.user).first() or IdVerification(user=request.user)
    row.id_type = form.cleaned_data["id_type"]
    row.how = form.cleaned_data["id_how"]
    row.front, row.back = form.cleaned_data["id_front"], form.cleaned_data["id_back"]
    row.status, row.reject_reason = IdVerification.PENDING, ""
    row.submitted_at, row.reviewed_at, row.reviewed_by = timezone.now(), None, None
    row.save()
    name = request.user.get_full_name() or request.user.username
    notify_staff(f"{name} sent an ID to check ({row.id_type})")
    notify(request.user, "We received your ID. Staff will check it and message you here.")
    messages.success(request, "ID sent. Staff will check it, usually within 1 working day.")
    return redirect("request_new", kind="book")


def private_file_response(fieldfile):
    """Open a private upload. Only photos and PDFs show in the browser; anything else downloads, never runs."""
    import mimetypes
    kind = mimetypes.guess_type(fieldfile.name)[0] or "application/octet-stream"
    inline = kind in INLINE_TYPES
    try:
        handle = fieldfile.open("rb")
    except (FileNotFoundError, ValueError):
        raise Http404   # the record exists but the file is gone from the disk
    response = FileResponse(handle, as_attachment=not inline, content_type=kind if inline else None)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def id_photo(request, pk, side):
    """ID photos are private: staff only (the citizen already has the original)."""
    if side not in ("front", "back") or not staff_role(request.user):
        raise Http404
    row = get_object_or_404(IdVerification, pk=pk)
    if not getattr(row, side):
        raise Http404   # demo mode: no photo was uploaded
    log_activity(request.user, "file_view", row.user.username, f"Opened {side} of ID ({row.id_type})", request)
    return private_file_response(getattr(row, side))


@phone_verified_required
def request_submitted(request, pk):
    legal_request = get_object_or_404(LegalRequest, pk=pk, user=request.user)
    # Ask / complaint use the standalone "Sent!" page from the prototype; booking keeps its own screen.
    template = "core/request_sent.html" if legal_request.kind in ("ask", "complain") else "core/request_submitted.html"
    return render(request, template, {"req": legal_request})


@phone_verified_required
def my_requests(request):
    # Prototype: segmented filter (All / Legal questions / Complaints / Appointments) above one grouped list
    kinds = [("all", "All"), ("ask", "Legal questions"), ("complain", "Complaints"), ("book", "Appointments")]
    pick = request.GET.get("kind", "all")
    if pick not in dict(kinds):
        pick = "all"
    items = request.user.legal_requests.all()
    if pick != "all":
        items = items.filter(kind=pick)
    return render(request, "core/my_requests.html",
                  {"requests": items, "tabs": [{"key": k, "label": l, "on": k == pick} for k, l in kinds]})


MAX_DOCUMENTS_PER_REQUEST = 10


@phone_verified_required
def request_detail(request, pk):
    legal_request = get_object_or_404(LegalRequest, pk=pk, user=request.user)
    request.user.notifications.filter(request=legal_request, is_read=False).update(is_read=True)
    feedback = Feedback.objects.filter(request=legal_request).first()
    return render(request, "core/request_detail.html", {"req": legal_request, "last": legal_request.last_message(),
                                                         "documents": legal_request.attachments.all(),
                                                         "can_send_document": legal_request.is_open,
                                                         "feedback": feedback,
                                                         "can_rate": feedback is None and legal_request.status in LegalRequest.RATEABLE})


@phone_verified_required
@require_http_methods(["POST"])
def request_rate(request, pk):
    """The citizen rates a finished request once. It shows up on the staff Feedback page and in the analytics."""
    legal_request = get_object_or_404(LegalRequest, pk=pk, user=request.user)
    back = redirect("request_detail", pk=pk)
    if legal_request.status not in LegalRequest.RATEABLE:
        messages.error(request, "You can rate a request after the office has finished it.")
        return back
    form = CitizenFeedbackForm(request.POST)
    if not form.is_valid():
        messages.error(request, next(iter(form.errors.values()))[0])
        return back
    try:
        with transaction.atomic():
            Feedback.objects.create(request=legal_request, rating=form.cleaned_data["rating"], comment=form.cleaned_data["comment"])
    except IntegrityError:   # a second tab already sent one
        messages.info(request, "You already rated this request. Thank you!")
        return back
    who = request.user.get_full_name() or request.user.username
    stars = form.cleaned_data["rating"]
    notify_staff(f"{who} rated {legal_request.reference} {stars} out of 5", legal_request)
    messages.success(request, "Thank you for your feedback!")
    return back


@phone_verified_required
@require_http_methods(["POST"])
def request_add_document(request, pk):
    """The citizen sends one more document (for example after staff asked for it). Photos and PDFs up to 5 MB."""
    legal_request = get_object_or_404(LegalRequest, pk=pk, user=request.user)
    back = redirect("request_detail", pk=pk)
    if not legal_request.is_open:
        messages.error(request, "This request is closed, so it can't take more documents.")
        return back
    if legal_request.attachments.count() >= MAX_DOCUMENTS_PER_REQUEST:
        messages.error(request, f"You can send up to {MAX_DOCUMENTS_PER_REQUEST} documents for one request. Please message the office instead.")
        return back
    form = CitizenDocumentForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, form.errors["file"][0])
        return back
    uploaded = form.cleaned_data["file"]
    with transaction.atomic():
        item = Attachment.objects.create(request=legal_request, kind="document", file=uploaded, uploaded_by=request.user)
        Message.objects.create(request=legal_request, sender=request.user, role="citizen", text=f"I sent a document: {item.filename}")
        legal_request.save()   # moves the request up in the staff list
        notify_staff(f"{legal_request.reference}: the citizen sent a new document", legal_request)
    messages.success(request, "Document sent. The office will review it.")
    return back


def _convo_time(dt):
    """Prototype list time: today -> clock time, otherwise 'Nov 20'."""
    dt = timezone.localtime(dt)
    return f"{dt.hour % 12 or 12}:{dt:%M %p}" if dt.date() == timezone.localdate() else f"{dt:%b} {dt.day}"


def _full_time(dt):
    dt = timezone.localtime(dt)
    return f"{dt:%b} {dt.day}, {dt.hour % 12 or 12}:{dt:%M %p}"


SUPPORT_ROLE = {"user": "You", "bot": "Support \u00b7 AI helper", "staff": "Support \u00b7 Legal Assistance"}


def support_faqs():
    return list(FAQ.for_chat().values("question", "answer", "keywords")[:FAQ.CHAT_LIMIT])


def support_chat_for(request, create=False):
    """This visitor's open support chat (the floating chat and the Messages page share it).

    Found by the logged-in person first, so it survives logging out and in again; the session only
    remembers a chat started before logging in. A chat started as a guest is claimed at login.
    """
    user = request.user if request.user.is_authenticated else None
    chat = None
    chat_id = request.session.get("support_chat_id")
    if chat_id:
        chat = SupportChat.objects.filter(pk=chat_id, is_closed=False).first()
        if chat and chat.user_id and (user is None or chat.user_id != user.pk):
            chat = None                      # somebody else's chat left in this browser
        elif chat and user and chat.user_id is None:
            chat.user = user
            chat.save(update_fields=["user"])
    if chat is None and user:
        chat = SupportChat.objects.filter(user=user, is_closed=False).order_by("-updated_at").first()
    if chat is None and create:
        chat = SupportChat.objects.create(user=user)
        SupportMessage.objects.create(chat=chat, sender="bot", text=supportbot.GREETING)   # the widget's first line
    if chat is not None:
        request.session["support_chat_id"] = chat.pk
    return chat


def hand_to_staff(chat):
    """'Talk to a real person': saved once, with the same two lines the chat widget shows."""
    if chat.handed_to_staff:
        return
    chat.handed_to_staff = True
    chat.save(update_fields=["handed_to_staff", "updated_at"])
    SupportMessage.objects.create(chat=chat, sender="sys", text=supportbot.HANDOFF_SYS)
    SupportMessage.objects.create(chat=chat, sender="staff", text=supportbot.HANDOFF_STAFF)
    who = (chat.user.get_full_name() or chat.user.username) if chat.user_id else "A visitor"
    notify_staff(f"{who} asked to talk to a real person")


@phone_verified_required
def messages_inbox(request):
    """Messages (prototype): 'Support' row (if the person used the support chat) + one conversation per request."""
    user = request.user
    last_text = Subquery(Message.objects.filter(request=OuterRef("pk")).order_by("-created_at").values("text")[:1])
    mine = list(user.legal_requests.annotate(last_text=last_text))
    unread_ids = set(user.notifications.filter(is_read=False, request__isnull=False).values_list("request_id", flat=True))
    chat = support_chat_for(request)
    sup_msgs = list(chat.messages.all()) if chat else []
    has_support = any(m.sender in ("user", "staff") for m in sup_msgs)
    wanted = request.GET.get("r") or request.POST.get("r")
    on_support = has_support and (wanted == "support" or (not wanted and not mine))
    current = None
    if not on_support:
        if wanted and wanted != "support":
            current = get_object_or_404(LegalRequest, pk=wanted, user=user)
        elif mine:
            current = mine[0]
    draft, warn = "", False
    if request.method == "POST" and (current or on_support):
        text = (request.POST.get("text") or "").strip()
        if text and is_rude(text):
            draft, warn = text, True
        elif text and on_support:
            SupportMessage.objects.create(chat=chat, sender="user", text=text[:500])
            if not chat.handed_to_staff:   # still with the AI helper: it answers here too, like in the chat widget
                reply, _ = supportbot.bot_reply(text, support_faqs())
                SupportMessage.objects.create(chat=chat, sender="bot", text=reply)
            chat.save(update_fields=["updated_at"])
            return redirect(f"{request.path}?r=support")
        elif text:
            Message.objects.create(request=current, sender=user, role="citizen", text=text[:2000])
            current.save()  # updates "updated_at" so staff see it on top
            notify_staff(f'{user.get_full_name() or user.username} replied on "{current.title}"', current)
            return redirect(f"{request.path}?r={current.pk}")
    if current:
        user.notifications.filter(request=current, is_read=False).update(is_read=True)
        unread_ids.discard(current.pk)
    # Support is "unread" when staff wrote something newer than the last time the person opened it
    last_staff = max((m.pk for m in sup_msgs if m.sender == "staff"), default=0)
    if on_support:
        request.session["support_seen"] = last_staff
    support_unread = last_staff > request.session.get("support_seen", 0)
    convos = []
    if has_support:
        last = [m for m in sup_msgs if m.sender != "sys"][-1]
        convos.append({"key": "support", "title": "Support", "time": _convo_time(chat.updated_at), "on": on_support,
                       "preview": ("You: " if last.sender == "user" else "") + last.text, "unread": support_unread})
    for r in mine:
        convos.append({"key": r.pk, "title": r.title, "time": _convo_time(r.updated_at), "unread": r.pk in unread_ids,
                       "on": bool(current and r.pk == current.pk), "preview": r.last_text or ""})
    if on_support:
        staff = chat.handed_to_staff
        pane = {"title": "Support", "initials": "S", "support": True,
                "sub": "Legal Assistance Team \u00b7 Mon \u2013 Fri, 9 AM \u2013 5 PM" if staff else "AI helper \u00b7 ask for a real person anytime",
                "msgs": [{"sys": True, "text": m.text, "time": _full_time(m.created_at)} if m.sender == "sys" else
                         {"me": m.sender == "user", "label": SUPPORT_ROLE[m.sender], "text": m.text, "cls": m.sender} for m in sup_msgs]}
    elif current:
        msgs = []
        for m in current.messages.all():
            t = _full_time(m.created_at)
            if m.role == "system":
                msgs.append({"sys": True, "text": m.text, "time": t})
            else:
                msgs.append({"me": m.role == "citizen", "label": t if m.role == "citizen" else f"{m.sender_name} \u00b7 {t}",
                             "text": m.text, "cls": "me" if m.role == "citizen" else m.role})
        pane = {"title": current.title, "initials": "AS", "sub": f"Atty. Shine's office \u00b7 {current.reference}", "msgs": msgs}
    else:
        pane = None
    return render(request, "core/messages.html", {"convos": convos, "pane": pane, "draft": draft, "warn": warn, "rude_msg": RUDE_MSG})


ANNOUNCEMENT_COLORS = {"Event": "#ec1c6b", "Office closed": "#b3123f"}  # any other type: #5c3d63


PUBLIC_ANNOUNCEMENTS = 10   # newest live announcements on the banner (one dot each)


def _ann_date(day):
    return f"{day:%b} {day.day}, {day.year}"   # "Dec 5, 2026" on every platform


def announcements(request):
    """Only published announcements whose date has come (drafts, archived and future-dated ones stay hidden)."""
    from django.templatetags.static import static
    live = Announcement.objects.filter(status="published", published_on__lte=timezone.localdate()).order_by("-published_on", "-pk")
    items = [{
        "date": _ann_date(a.published_on), "type": a.type, "title": a.title, "body": a.summary,
        "color": ANNOUNCEMENT_COLORS.get(a.type, "#5c3d63"), "img": static(a.image),
        "paras": a.paragraphs() or [a.summary], "details": [{"k": k, "v": v} for k, v in a.detail_pairs()],
    } for a in live[:PUBLIC_ANNOUNCEMENTS]]
    return render(request, "core/announcements.html", {"items": items, "first": items[0] if items else None})


@phone_verified_required
def appointments(request):
    # Prototype: "Upcoming" cards (active, today or later) + "Appointment history" (everything else, newest first)
    mine = list(request.user.legal_requests.filter(kind="book"))
    now = today()
    upcoming = sorted([a for a in mine if a.is_active_appointment and a.appointment_date and a.appointment_date >= now],
                      key=lambda a: (a.appointment_date, a.pk))
    upcoming_ids = {a.pk for a in upcoming}
    history = sorted([a for a in mine if a.pk not in upcoming_ids],
                     key=lambda a: (a.appointment_date or datetime.date.min, a.pk), reverse=True)
    return render(request, "core/appointments.html", {"upcoming": upcoming, "history": history,
                                                        "deco_days": range(8, 23)})  # prototype's decorative DEC 2026 mini calendar


@phone_verified_required
@require_http_methods(["POST"])
def cancel_appointment(request, pk):
    appointment = get_object_or_404(LegalRequest, pk=pk, user=request.user, kind="book")
    if appointment.status not in LegalRequest.ACTIVE_APPOINTMENT:
        messages.error(request, "This appointment can't be cancelled anymore.")
        return redirect("appointments")
    if appointment.status not in PENDING_ONLY:
        # Prototype: a confirmed appointment can't be cancelled online ("To change or cancel, message the office.")
        messages.error(request, "This appointment is confirmed. To change or cancel, message the office.")
        return redirect("appointments")
    old_status = appointment.status
    appointment.status = "Cancelled"
    appointment.save()
    StatusHistory.objects.create(request=appointment, old_status=old_status, new_status="Cancelled",
                                 changed_by=request.user, note="Cancelled by the citizen")
    Message.objects.create(request=appointment, role="system", text="You cancelled this appointment.")
    notify_staff(f"{request.user.get_full_name() or request.user.username} cancelled appointment {appointment.reference}", appointment)
    messages.success(request, "Your appointment was cancelled.")
    if request.POST.get("back") == "book":
        return redirect("request_new", kind="book")
    return redirect("appointments")


@phone_verified_required
def notifications(request):
    return render(request, "core/notifications.html", {"items": request.user.notifications.all()[:50]})


@phone_verified_required
@require_POST
def notifications_read_all(request):
    request.user.notifications.filter(is_read=False).update(is_read=True)
    nxt = request.POST.get("next") or request.META.get("HTTP_REFERER") or ""
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        nxt = reverse("notifications")
    return redirect(nxt)


@phone_verified_required
def open_notification(request, pk):
    item = get_object_or_404(Notification, pk=pk, user=request.user)
    item.is_read = True
    item.save()
    if item.request:
        if request.user.is_staff and item.request.user != request.user:
            return redirect("staff_request_detail", pk=item.request.pk)
        return redirect(f"{reverse('messages_inbox')}?r={item.request.pk}")
    return redirect("staff_notifications" if request.user.is_staff else "notifications")


ID_STATUS_TEXT = {"verified": ("Approved", "ok", False), "pending": ("Being checked by staff", "warn", False), "rejected": ("Rejected, please try again", "bad", True), "none": ("Not verified yet", "bad", True)}


@login_required
def profile(request):
    """My profile (prototype): details form with unsaved-changes bar + Verification card."""
    user = request.user
    prof = get_profile(user)
    initial = {"full_name": user.get_full_name(), "email": user.email, "phone": prof.phone, "city": prof.city,
               "address": prof.address, "barangay": prof.barangay}
    if request.method == "POST":
        form = ProfileForm(request.POST, user=user, initial=initial)
        if form.is_valid():
            d = form.cleaned_data
            first, _, last = d["full_name"].strip().rpartition(" ")
            if not first:
                first, last = last, ""
            email_changed = d["email"] != (user.email or "").lower()
            user.first_name, user.last_name, user.email = first, last, d["email"]
            user.save()
            prof.city, prof.address, prof.barangay = d["city"], d["address"], d["barangay"]
            if email_changed:
                prof.email_verified = False
            prof.save()
            return redirect(reverse("profile") + "?saved=1")
    else:
        form = ProfileForm(user=user, initial=initial)
    err = next(iter(form.errors.values()))[0] if form.errors else ""
    idv = IdVerification.objects.filter(user=user).first()
    id_text, id_tone, id_needs = ID_STATUS_TEXT[idv.status if idv else "none"]
    name = user.get_full_name() or user.username
    ctx = {"form": form, "profile": prof, "err": err, "saved": bool(request.GET.get("saved")) and not form.errors,
           "initials": "".join(w[0] for w in name.split()[:2]).upper(), "name": name,
           "ver": {"id_text": id_text, "id_tone": id_tone, "id_needs": id_needs, "id_type": idv.id_type if idv else ""}}
    return render(request, "core/profile.html", ctx)


@login_required
def account_settings(request):
    """Settings (prototype): Security (new password), Notifications, Your data."""
    user = request.user
    prof = get_profile(user)
    pw_form = NewPasswordForm(user)
    if request.method == "POST":
        data = request.POST
        if data.get("new_password1") or data.get("new_password2"):
            pw_form = NewPasswordForm(user, data)
        if not pw_form.is_bound or pw_form.is_valid():
            if pw_form.is_bound:
                pw_form.save()
                update_session_auth_hash(request, user)  # keep the person signed in after the change
            prof.notify_messages = "notify_messages" in data
            prof.notify_reminders = "notify_reminders" in data
            prof.notify_weekly = "notify_weekly" in data
            prof.save(update_fields=["notify_messages", "notify_reminders", "notify_weekly"])
            return redirect(reverse("account_settings") + "?saved=1")
    prefs = [("notify_messages", "Email me when I receive a message", prof.notify_messages),
             ("notify_reminders", "Text me appointment reminders", prof.notify_reminders),
             ("notify_weekly", "Email me a weekly summary of my requests", prof.notify_weekly)]
    return render(request, "core/settings.html", {"pw_form": pw_form, "prefs": prefs, "saved": bool(request.GET.get("saved")) and not pw_form.errors})


@login_required
def download_my_data(request):
    user = request.user
    prof = get_profile(user)
    out = {"name": user.get_full_name(), "email": user.email, "phone": prof.phone, "city": prof.city, "address": prof.address,
           "barangay": prof.barangay, "requests": [
               {"reference": r.reference, "type": r.kind, "title": r.title, "status": r.status, "created": r.created_at.isoformat(),
                "messages": [{"from": m.role, "text": m.text, "at": m.created_at.isoformat()} for m in r.messages.all()]}
               for r in user.legal_requests.all()]}
    resp = JsonResponse(out, json_dumps_params={"indent": 2})
    resp["Content-Disposition"] = 'attachment; filename="my-data.json"'
    return resp


@login_required
@require_http_methods(["POST"])
def request_account_deletion(request):
    """Goes to the office as a Contact message; staff delete the account (some case records must be kept by law)."""
    user = request.user
    ContactMessage.objects.create(name=user.get_full_name() or user.username, email=user.email, phone=get_profile(user).phone,
                                  topic="General question", message="Account deletion request.")
    notify_staff(f"{user.get_full_name() or user.username} asked the office to delete their account")
    messages.success(request, "We received your request. The office will contact you.")
    return redirect("account_settings")


@login_required
@require_http_methods(["POST"])
def send_email_code(request):
    ok, msg = verification.send_code(request.user, VerificationCode.VERIFY_EMAIL, "email", request.user.email)
    (messages.success if ok else messages.error)(request, msg)
    return redirect("verify_email" if ok else "profile")


@login_required
def attachment_file(request, pk):
    """Uploaded IDs and evidence are private: only the owner and staff can open them."""
    item = get_object_or_404(Attachment.objects.select_related("request"), pk=pk)
    is_staff = bool(staff_role(request.user))
    if not (is_staff or item.request.user_id == request.user.id):
        raise Http404  # same answer as "not found", so nobody learns which files exist
    if is_staff and item.request.user_id != request.user.id:
        log_activity(request.user, "file_view", item.request.reference, f"Opened {item.get_kind_display().lower()} file", request)
    return private_file_response(item.file)


# ---------- Floating support chat ----------

def support_login_required(view):
    """The floating support chat is for signed-in people only: signed-out requests get a 401 and nothing is saved."""
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"ok": False, "login_required": True, "messages": [], "handed": False,
                                 "error": "Please create an account or log in to use support chat."}, status=401)
        return view(request, *args, **kwargs)
    return wrapper


@require_http_methods(["GET"])
@support_login_required
def support_history(request):
    """What was already said in this person's support chat, so the chat widget shows it again after a reload or a new login."""
    chat = support_chat_for(request)
    if chat is None:
        return JsonResponse({"handed": False, "messages": []})
    who = {"user": "me", "bot": "them", "staff": "staff", "sys": "sys"}
    rows = list(chat.messages.order_by("-created_at", "-pk")[:200])[::-1]
    return JsonResponse({"handed": chat.handed_to_staff, "messages": [{"who": who.get(m.sender, "them"), "text": m.text} for m in rows]})


@require_http_methods(["POST"])
@support_login_required
def support_handoff(request):
    """'Talk to a real person': open a support chat that staff can answer."""
    hand_to_staff(support_chat_for(request, create=True))
    return JsonResponse({"ok": True})


@require_http_methods(["POST"])
@support_login_required
def support_send(request):
    """Save what the person typed in the chat. Every line is kept, so the Messages page shows the same thread.

    With the AI helper the answer comes back in the same call; after "Talk to a real person" the message waits for staff.
    Limited to 60 saved lines per 10 minutes.
    """
    text = (request.POST.get("text") or "").strip()[:500]
    if not text:
        return JsonResponse({"ok": False, "error": "Type a message first."}, status=400)
    if is_rude(text):
        return JsonResponse({"ok": False, "error": RUDE_MSG}, status=400)
    if len(text) > 6 and is_gibberish(text, 1):
        return JsonResponse({"ok": False, "error": supportbot.GIBBERISH_MSG}, status=400)
    chat = support_chat_for(request, create=True)
    recent = chat.messages.filter(created_at__gte=timezone.now() - datetime.timedelta(minutes=10)).count()
    if recent >= 60:
        return JsonResponse({"ok": False, "error": "You're sending messages too fast. Please wait a few minutes."}, status=429)
    SupportMessage.objects.create(chat=chat, sender="user", text=text)
    out = {"ok": True, "staff": chat.handed_to_staff}
    if not chat.handed_to_staff:
        reply, show_faq = supportbot.bot_reply(text, support_faqs())
        SupportMessage.objects.create(chat=chat, sender="bot", text=reply)
        out.update(reply=reply, faq=show_faq)
    chat.save(update_fields=["updated_at"])
    return JsonResponse(out)


@login_required
def live_pulse(request):
    """Open pages ask this every few seconds; they re-fetch only when the answer changes (see static/js/live-refresh.js)."""
    from .live import fingerprint
    return JsonResponse({"v": fingerprint()})
