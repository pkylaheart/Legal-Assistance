"""Pages for Atty. Shine and her staff (admin side)."""
import calendar
import datetime
from collections import Counter
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.http import Http404, HttpResponse, JsonResponse
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Avg, Case, Count, IntegerField, Max, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Concat
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from . import reports
from .activity import log_activity
from .data import PRACTICE_AREAS
from .forms import (FeedbackFilterForm, ReportFilterForm, StaffNotifyForm, StaffPasswordForm, StaffProfileForm,
                    AppointmentReasonForm, AppointmentRescheduleForm, AssignForm, BlockedSlotForm, ChatReplyForm, ClosureForm,
                    AnnouncementForm, ContactReplyForm, DocumentRequestForm, EscalateForm, FAQForm, FlagForm, IdReviewForm, MessageForm,
                    MoreInfoForm, StatusForm)
from .models import (FAQ, ActivityLog, Feedback, Announcement, Attachment, BlockedSlot, ContactMessage, IdVerification, LegalRequest, Message, OfficeClosure,
                     StatusHistory, SupportChat, SupportMessage, get_profile, notify)
from .permissions import attorney_required, staff_required
from .data import HOLIDAYS, TIME_CHOICES
from .schedule import slot_problem, today, unavailable_reason

PENDING = ["Submitted", "Under review", "Need more info"]
RESOLVED = ["Answered", "Completed", "Resolved", "Closed"]        # finished in a good way
FINISHED = RESOLVED + ["Declined", "Cancelled"]                   # nothing left for staff to do


def last_sender_role():
    """Subquery: who wrote the newest chat message of a request (citizen, staff, attorney, system)."""
    return Subquery(Message.objects.filter(request=OuterRef("pk")).order_by("-created_at").values("role")[:1])



ANALYTICS_RANGES = {            # key: (label, how far back)
    "30d": ("Last 30 days", {"days": 30}),
    "90d": ("Last 90 days", {"days": 90}),
    "6m": ("Last 6 months", {"months": 6}),
    "12m": ("Last 12 months", {"months": 12}),
    "all": ("All time", {}),
}
DEFAULT_RANGE = "6m"


def _month_start(day, back):
    """First day of the month, `back` months before `day`'s month."""
    index = day.year * 12 + day.month - 1 - back
    return datetime.date(index // 12, index % 12 + 1, 1)


def _aware(day):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))


def _period_start(key, first_request_day):
    """First day covered by the range (None cannot happen: 'all' starts at the first request)."""
    now = timezone.localdate()
    spec = ANALYTICS_RANGES[key][1]
    if "days" in spec:
        return now - datetime.timedelta(days=spec["days"] - 1)
    if "months" in spec:
        return _month_start(now, spec["months"] - 1)
    return first_request_day or now


def _trend(start, created_days):
    """Requests per day (up to 31 days), per week (up to 100 days) or per month. Everything comes from the database."""
    end = timezone.localdate()
    span = (end - start).days + 1
    if span <= 31:
        unit, keys = "day", [start + datetime.timedelta(days=i) for i in range(span)]
        bucket = lambda d: d
        label = lambda k: f"{k:%b} {k.day}"
    elif span <= 100:
        unit = "week"
        first = start - datetime.timedelta(days=start.weekday())
        keys = [first + datetime.timedelta(weeks=i) for i in range((end - first).days // 7 + 1)]
        bucket = lambda d: d - datetime.timedelta(days=d.weekday())
        label = lambda k: f"{k:%b} {k.day}"
    else:
        unit, keys = "month", []
        cursor = start.replace(day=1)
        while cursor <= end:
            keys.append(cursor)
            cursor = _month_start(cursor, -1)
        keys = keys[-36:]                      # never more than three years of bars
        bucket = lambda d: d.replace(day=1)
        label = lambda k: f"{k:%b %Y}"
    counts = Counter(bucket(d) for d in created_days)
    return {"unit": unit, "labels": [label(k) for k in keys], "counts": [counts.get(k, 0) for k in keys]}


def analytics_data(key):
    """Every number on the analytics page, for one period. Used by the page, the live refresh and the CSV."""
    if key not in ANALYTICS_RANGES:
        key = DEFAULT_RANGE
    everything = LegalRequest.objects.all()
    first = everything.order_by("created_at").values_list("created_at", flat=True).first()
    start = _period_start(key, timezone.localtime(first).date() if first else None)
    in_range = everything.filter(created_at__gte=_aware(start))
    total = in_range.count()

    # The same length of time just before this period, so "up or down" means something
    previous = None
    if key != "all":
        length = (timezone.localdate() - start).days + 1
        previous = everything.filter(created_at__gte=_aware(start - datetime.timedelta(days=length)),
                                     created_at__lt=_aware(start)).count()
    delta = round((total - previous) * 100 / previous) if previous else None

    resolved = in_range.filter(status__in=RESOLVED).count()
    pairs = in_range.exclude(first_response_at=None).values_list("created_at", "first_response_at")
    hours = [(done - made).total_seconds() / 3600 for made, done in pairs]
    ratings = Feedback.objects.filter(request__in=in_range).aggregate(avg=Avg("rating"), n=Count("pk"))

    kind_names = dict(LegalRequest.KIND_CHOICES)
    kinds = Counter({kind_names.get(k, k): n for k, n in in_range.order_by().values_list("kind").annotate(n=Count("pk"))})
    areas = Counter(dict(in_range.order_by().values_list("practice_area").annotate(n=Count("pk"))))
    cities = Counter()
    for city, n in in_range.order_by().values_list("user__profile__city").annotate(n=Count("pk")):
        cities[(city or "").strip() or "Not set"] += n
    created_days = [timezone.localtime(c).date() for c in in_range.values_list("created_at", flat=True)]

    def ranked(counter, limit=None):
        return [[name, n] for name, n in sorted(counter.items(), key=lambda x: (-x[1], x[0]))[:limit]]

    return {
        "range": key,
        "label": ANALYTICS_RANGES[key][0],
        "since": f"{start:%b} {start.day}, {start.year}",
        "updated": timezone.localtime().strftime("%I:%M %p").lstrip("0"),
        "total": total,
        "previous_total": previous,
        "change_pct": delta,
        "resolved": resolved,
        "resolved_pct": round(resolved * 100 / total) if total else None,
        "avg_reply_hours": round(sum(hours) / len(hours), 1) if hours else None,
        "rating_avg": round(ratings["avg"], 1) if ratings["avg"] else None,
        "rating_count": ratings["n"],
        "trend": _trend(start, created_days),
        "kinds": ranked(kinds),
        "areas": ranked(areas),
        "cities": ranked(cities, 8),
    }


@staff_required
def staff_dashboard(request):
    """Analytics for Atty. Shine: trends and breakdowns only. Work queues live on their own pages."""
    data = analytics_data(request.GET.get("range", DEFAULT_RANGE))
    return render(request, "staff/dashboard.html", {
        "data": data,
        "ranges": [(k, v[0]) for k, v in ANALYTICS_RANGES.items()],
    })


@staff_required
@require_GET
@never_cache
def staff_analytics_data(request):
    """JSON for the live refresh and the period picker on the analytics page."""
    return JsonResponse(analytics_data(request.GET.get("range", DEFAULT_RANGE)))


@staff_required
def staff_notifications(request):
    """The staff member's own alerts: citizen activity on their requests, assignments, escalations."""
    if request.method == "POST":
        if request.POST.get("action") == "read_all":
            request.user.notifications.filter(is_read=False).update(is_read=True)
        return redirect("staff_notifications")
    page = Paginator(request.user.notifications.select_related("request"), 20).get_page(request.GET.get("page"))
    keep = request.GET.copy()
    keep.pop("page", None)
    return render(request, "staff/notifications.html", {"page": page, "querystring": keep.urlencode()})


SORTS = {
    "updated": ("-updated_at", "Recently updated"),
    "oldest": ("created_at", "Oldest first"),
    "newest": ("-created_at", "Newest first"),
    "reference": ("reference", "Reference number"),
}


def _date(value):
    try:
        return datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


@staff_required
def staff_requests(request):
    items = (LegalRequest.objects.select_related("user", "assigned_to")
             .annotate(last_role=last_sender_role(),
                       citizen_name=Concat("user__first_name", Value(" "), "user__last_name")))
    g = request.GET
    kind, status, q = g.get("kind", ""), g.get("status", ""), g.get("q", "").strip()
    assigned, sort = g.get("assigned", ""), g.get("sort", "updated")
    date_from, date_to = _date(g.get("date_from")), _date(g.get("date_to"))
    needs_reply = g.get("needs_reply") == "1"

    if kind in dict(LegalRequest.KIND_CHOICES):
        items = items.filter(kind=kind)
    else:
        kind = ""
    if status in dict(LegalRequest.STATUS_CHOICES):
        items = items.filter(status=status)
    else:
        status = ""
    if q:
        items = items.filter(Q(reference__icontains=q) | Q(title__icontains=q) | Q(citizen_name__icontains=q) |
                             Q(user__username__icontains=q))
    if date_from:
        items = items.filter(created_at__date__gte=date_from)
    if date_to:
        items = items.filter(created_at__date__lte=date_to)
    if assigned == "me":
        items = items.filter(assigned_to=request.user)
    elif assigned == "none":
        items = items.filter(assigned_to=None)
    elif assigned.isdigit():
        items = items.filter(assigned_to_id=int(assigned))
    else:
        assigned = ""
    if needs_reply:
        items = items.exclude(status__in=FINISHED).filter(last_role="citizen")
    if sort not in SORTS:
        sort = "updated"
    items = items.order_by(SORTS[sort][0], "-pk")

    page = Paginator(items, 20).get_page(g.get("page"))
    keep = g.copy()
    keep.pop("page", None)
    context = {
        "page": page, "kind": kind, "status": status, "q": q, "assigned": assigned, "sort": sort,
        "date_from": g.get("date_from", "") if date_from else "", "date_to": g.get("date_to", "") if date_to else "",
        "needs_reply": needs_reply, "sorts": [(k, v[1]) for k, v in SORTS.items()],
        "kinds": LegalRequest.KIND_CHOICES, "statuses": LegalRequest.STATUS_CHOICES,
        "people": User.objects.filter(is_staff=True, is_active=True).order_by("first_name", "username"),
        "querystring": keep.urlencode(),
    }
    return render(request, "staff/requests.html", context)


def _who(role):
    return "Atty. Shine" if role == "attorney" else "The Legal Assistance Team"


def _change_status(legal_request, new_status, user, note=""):
    """Save a new status, the history row, and the first-reply time. Returns the old status."""
    old_status = legal_request.status
    legal_request.status = new_status
    if legal_request.first_response_at is None:
        legal_request.first_response_at = timezone.now()
    legal_request.save()
    StatusHistory.objects.create(request=legal_request, old_status=old_status, new_status=new_status,
                                 changed_by=user, note=note)
    return old_status


ASK_PREFIX = "Additional information needed: "


def _ask_for_info(request, legal_request, text, notice, log_action, log_detail):
    """Ask the citizen for something: a chat message, status 'Need more info', a notification and a log line.
    The caller has already checked that the request is still open and that the text is valid."""
    role = request.staff_role
    with transaction.atomic():
        Message.objects.create(request=legal_request, sender=request.user, role=role, text=ASK_PREFIX + text)
        if legal_request.status != "Need more info":
            _change_status(legal_request, "Need more info", request.user, "Additional information requested")
        else:
            if legal_request.first_response_at is None:
                legal_request.first_response_at = timezone.now()
            legal_request.save()
        notify(legal_request.user, notice[:200], legal_request)
        log_activity(request.user, log_action, legal_request.reference, log_detail, request)


@staff_required
def staff_request_detail(request, pk):
    legal_request = get_object_or_404(LegalRequest.objects.select_related("user__profile", "assigned_to"), pk=pk)
    role = request.staff_role   # "staff" or "attorney", set by @staff_required

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "reply":
            form = MessageForm(request.POST)
            if form.is_valid():
                with transaction.atomic():
                    Message.objects.create(request=legal_request, sender=request.user, role=role, text=form.cleaned_data["text"])
                    if legal_request.status == "Submitted":
                        _change_status(legal_request, "Under review", request.user, "First reply from staff")
                    else:
                        if legal_request.first_response_at is None:
                            legal_request.first_response_at = timezone.now()
                        legal_request.save()   # moves the request to the top of the list
                    notify(legal_request.user, f'{_who(role)} replied to "{legal_request.title}"', legal_request)
                    log_activity(request.user, "request_reply", legal_request.reference, "Replied in the request chat", request)
                messages.success(request, "Reply sent.")
            else:
                messages.error(request, "Please type a message before sending.")

        elif action == "more_info":
            form = MoreInfoForm(request.POST)
            if not legal_request.is_open:
                messages.error(request, "This request is already closed, so more information can't be requested.")
            elif form.is_valid():
                _ask_for_info(request, legal_request, form.cleaned_data["text"],
                              f'{_who(role)} needs more information for "{legal_request.title}"',
                              "request_status", "Requested additional information")
                messages.success(request, "The citizen was asked for more information.")
            else:
                messages.error(request, "Please write what information you need (up to 1,000 characters).")

        elif action == "status":
            form = StatusForm(request.POST)
            if form.is_valid():
                new_status = form.cleaned_data["status"]
                if new_status == legal_request.status:   # prototype: nothing happens when the status did not change
                    return redirect("staff_request_detail", pk=pk)
                if new_status == "Scheduled" and legal_request.kind == "book":
                    problem = slot_problem(legal_request.appointment_date, legal_request.appointment_time,
                                           exclude_pk=legal_request.pk, allow_today=True) if legal_request.appointment_date else "This request has no appointment day."
                    if problem:
                        messages.error(request, f"Can't confirm this appointment. {problem}")
                        return redirect("staff_request_detail", pk=pk)
                with transaction.atomic():
                    old_status = _change_status(legal_request, new_status, request.user)
                    text = f"Status changed to: {new_status}"
                    if new_status == "Scheduled" and legal_request.appointment_date:
                        text = (f"Your appointment is confirmed for {legal_request.appointment_date:%A, %B %d, %Y} "
                                f"at {legal_request.appointment_time}. Please arrive 15 minutes early and bring a valid ID.")
                    Message.objects.create(request=legal_request, role="system", text=text)
                    notify(legal_request.user, f'"{legal_request.title}": {new_status}', legal_request)
                    log_activity(request.user, "appointment" if legal_request.kind == "book" else "request_status",
                                 legal_request.reference, f"{old_status} \u2192 {new_status}", request)
                messages.success(request, "Status updated.")
            else:
                messages.error(request, "That status is not valid.")

        elif action == "assign":
            form = AssignForm(request.POST)
            if form.is_valid():
                person = form.cleaned_data["staff"]
                if person != legal_request.assigned_to:
                    with transaction.atomic():
                        legal_request.assigned_to = person
                        legal_request.save(update_fields=["assigned_to"])   # does not change "last updated"
                        name = (person.get_full_name() or person.username) if person else "nobody"
                        log_activity(request.user, "request_assign", legal_request.reference, f"Assigned to {name}", request)
                        if person and person != request.user:
                            notify(person, f"{legal_request.reference} was assigned to you", legal_request)
                messages.success(request, "Assignment updated.")
            else:
                messages.error(request, "Please choose a staff member from the list.")

        return redirect("staff_request_detail", pk=pk)

    context = {
        "req": legal_request,
        "citizen_profile": get_profile(legal_request.user),
        "form": MessageForm(),
        "status_form": StatusForm(initial={"status": legal_request.status}),
        "assign_form": AssignForm(initial={"staff": legal_request.assigned_to_id}),
        "more_info_form": MoreInfoForm(),
        "history": legal_request.history.select_related("changed_by").order_by("-created_at"),
        "my_role": role,
    }
    return render(request, "staff/request_detail.html", context)


# ---------- Appointments ----------

APPT_PENDING = ["Submitted", "Under review", "Need more info"]
APPT_DONE = ["Completed", "Declined", "Cancelled", "Closed"]


def _appt_text(a):
    return f"{a.appointment_date:%A, %B} {a.appointment_date.day}, {a.appointment_date.year} at {a.appointment_time}"


def _tell_citizen(appt, text, note_for_notification=None):
    """Same text in the request chat and as a notification, so the citizen sees it wherever they look."""
    Message.objects.create(request=appt, role="system", text=text)
    notify(appt.user, note_for_notification or text, appt)


def _appt_back(request):
    """Where to return after an action: the New requests tab if the action came from there."""
    return "staff_appointment_requests" if request.POST.get("back") == "requests" else "staff_appointments"


@staff_required
def staff_appointments(request):
    """Upcoming confirmed appointments. New (unconfirmed) requests have their own tab."""
    live = (LegalRequest.objects.filter(kind="book", status__in=LegalRequest.ACTIVE_APPOINTMENT, appointment_date__isnull=False)
            .select_related("user__profile").order_by("appointment_date", "appointment_time"))
    now = today()
    confirmed, conflicts, past_open = [], [], []
    for a in live:
        if a.appointment_date < now:
            past_open.append(a)
            continue
        if a.status in APPT_PENDING:
            continue  # shown in the New requests tab
        a.problem = unavailable_reason(a.appointment_date, a.appointment_time)
        (conflicts if a.problem else confirmed).append(a)
    return render(request, "staff/appointments.html", {
        "confirmed": confirmed, "conflicts": conflicts, "past_open": past_open,
        "reason_form": AppointmentReasonForm(), "today": now, "tab": "upcoming"})


@staff_required
def staff_appointment_requests(request):
    """New appointment requests that still need to be confirmed, moved or declined."""
    live = (LegalRequest.objects.filter(kind="book", status__in=APPT_PENDING, appointment_date__gte=today())
            .select_related("user__profile").order_by("appointment_date", "appointment_time"))
    rows = list(live)
    for a in rows:
        a.problem = unavailable_reason(a.appointment_date, a.appointment_time)
    return render(request, "staff/appointment_requests.html", {
        "rows": rows, "today": today(), "tab": "requests"})


@staff_required
@require_POST
def staff_appointment_action(request, pk):
    action = request.POST.get("action", "")
    with transaction.atomic():
        appt = get_object_or_404(LegalRequest.objects.select_for_update().select_related("user"), pk=pk, kind="book")
        if appt.status not in LegalRequest.ACTIVE_APPOINTMENT or not appt.appointment_date:
            messages.error(request, "This appointment is already closed, so it can't be changed.")
            return redirect(_appt_back(request))
        ref = appt.reference

        if action == "confirm":
            if appt.status not in APPT_PENDING:
                messages.error(request, "This appointment is already confirmed.")
            elif (problem := slot_problem(appt.appointment_date, appt.appointment_time, exclude_pk=appt.pk, allow_today=True)):
                messages.error(request, f"Can't confirm {ref}. {problem} Move it to another time instead.")
            else:
                old = _change_status(appt, "Scheduled", request.user, "Appointment confirmed")
                _tell_citizen(appt, f"Your appointment is confirmed for {_appt_text(appt)}. Please arrive 15 minutes early and bring a valid ID.",
                              f"Your appointment on {appt.appointment_date:%b} {appt.appointment_date.day} at {appt.appointment_time} is confirmed")
                log_activity(request.user, "appointment", ref, f"{old} \u2192 Scheduled (confirmed {appt.appointment_date:%b %d}, {appt.appointment_time})", request)
                messages.success(request, f"{ref} confirmed. The citizen was notified.")

        elif action in ("decline", "cancel"):
            allowed = APPT_PENDING if action == "decline" else ["Scheduled"]
            form = AppointmentReasonForm(request.POST)
            if appt.status not in allowed:
                messages.error(request, "That can't be done at this stage.")
            elif not form.is_valid():
                messages.error(request, form.errors["reason"][0])
            else:
                reason = form.cleaned_data["reason"]
                new_status = "Declined" if action == "decline" else "Cancelled"
                _change_status(appt, new_status, request.user, reason[:200])
                verb = "declined" if action == "decline" else "cancelled"
                _tell_citizen(appt, f"Your appointment for {_appt_text(appt)} was {verb} by the office. Reason: {reason} You can book another time.",
                              f"Your appointment on {appt.appointment_date:%b} {appt.appointment_date.day} was {verb}")
                log_activity(request.user, "appointment", ref, f"{verb.capitalize()}: {reason[:120]}", request)
                messages.success(request, f"{ref} {verb}. The citizen was notified.")

        elif action == "complete":
            if appt.status != "Scheduled" or appt.appointment_date > today():
                messages.error(request, "Only a confirmed appointment that has already happened can be marked completed.")
            else:
                _change_status(appt, "Completed", request.user, "Consultation done")
                _tell_citizen(appt, "Your consultation is marked as completed. Thank you for coming.", "Your consultation is marked as completed")
                log_activity(request.user, "appointment", ref, "Scheduled \u2192 Completed", request)
                messages.success(request, f"{ref} marked as completed.")
        else:
            messages.error(request, "Unknown action.")
    return redirect(_appt_back(request))


@staff_required
def staff_appointment_reschedule(request, pk):
    appt = get_object_or_404(LegalRequest.objects.select_related("user__profile"), pk=pk, kind="book")
    back = "requests" if (request.POST.get("back") or request.GET.get("back")) == "requests" else ""
    if appt.status not in LegalRequest.ACTIVE_APPOINTMENT:
        messages.error(request, "This appointment is already closed, so it can't be moved.")
        return redirect("staff_appointment_requests" if back else "staff_appointments")
    if request.method == "POST":
        form = AppointmentRescheduleForm(request.POST, appointment=appt)
        if form.is_valid():
            day, time, note = form.cleaned_data["date"], form.cleaned_data["time"], form.cleaned_data["note"].strip()
            before = _appt_text(appt) if appt.appointment_date else "no time"
            try:
                with transaction.atomic():
                    appt.appointment_date, appt.appointment_time = day, time
                    appt.save()
                    StatusHistory.objects.create(request=appt, old_status=appt.status, new_status=appt.status, changed_by=request.user,
                                                 note=f"Moved to {day:%b} {day.day}, {time}" + (f" ({note})" if note else ""))
                    _tell_citizen(appt, f"The office moved your appointment to {_appt_text(appt)}." + (f" {note}." if note else "")
                                  + (" Staff will confirm the new time." if appt.status != "Scheduled" else ""),
                                  f"Your appointment was moved to {day:%b} {day.day}, {time}")
                    log_activity(request.user, "appointment", appt.reference, f"Moved from {before} to {_appt_text(appt)}", request)
            except IntegrityError:
                messages.error(request, "Someone just took that time. Please pick another.")
                return render(request, "staff/appointment_reschedule.html", {"appt": appt, "form": form, "tab": "requests" if back else "upcoming", "back": back})
            messages.success(request, f"{appt.reference} moved. The citizen was notified.")
            return redirect("staff_appointment_requests" if back else "staff_appointments")
    else:
        form = AppointmentRescheduleForm(appointment=appt, initial={"date": appt.appointment_date, "time": ""})
    history = appt.history.select_related("changed_by").order_by("-created_at")
    return render(request, "staff/appointment_reschedule.html", {"appt": appt, "form": form, "history": history, "tab": "requests" if back else "upcoming", "back": back})


@staff_required
def staff_appointment_history(request):
    """Finished appointments (completed, declined, cancelled) with who decided and why."""
    items = (LegalRequest.objects.filter(kind="book", status__in=APPT_DONE).select_related("user__profile")
             .prefetch_related("history__changed_by").order_by("-appointment_date", "-appointment_time", "-pk"))
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    date_from, date_to = request.GET.get("date_from", ""), request.GET.get("date_to", "")
    if q:
        items = items.filter(Q(reference__icontains=q) | Q(user__first_name__icontains=q) | Q(user__last_name__icontains=q)
                             | Q(user__username__icontains=q) | Q(details__icontains=q))
    if status in APPT_DONE:
        items = items.filter(status=status)
    else:
        status = ""
    try:
        if date_from:
            items = items.filter(appointment_date__gte=datetime.date.fromisoformat(date_from))
        if date_to:
            items = items.filter(appointment_date__lte=datetime.date.fromisoformat(date_to))
    except ValueError:
        date_from = date_to = ""
    page = Paginator(items, 20).get_page(request.GET.get("page"))
    for a in page:
        changes = list(a.history.all())
        a.last_change = changes[-1] if changes else None
        a.times_moved = sum(1 for h in changes if h.old_status == h.new_status and h.note.startswith("Moved"))
    keep = request.GET.copy()
    keep.pop("page", None)
    return render(request, "staff/appointment_history.html", {
        "page": page, "q": q, "status": status, "statuses": APPT_DONE, "date_from": date_from, "date_to": date_to,
        "querystring": keep.urlencode(), "tab": "history"})


def _parse_month(text):
    """'YYYY-MM' -> first day of that month. Anything invalid or out of range gives None."""
    try:
        y, m = text.split("-")
        day = datetime.date(int(y), int(m), 1)
    except (ValueError, AttributeError):
        return None
    return day if 2000 <= day.year <= 2100 else None


def _parse_day(text):
    """'YYYY-MM-DD' -> that date. Anything invalid or out of range gives None."""
    try:
        day = datetime.date.fromisoformat(text)
    except (ValueError, TypeError):
        return None
    return day if 2000 <= day.year <= 2100 else None


def _monday(day):
    return day - datetime.timedelta(days=day.weekday())


def _hour_label(hour):
    return f"{hour % 12 or 12}:00 {'AM' if hour < 12 else 'PM'}"


def _slot_position(time_text):
    """'9:00 AM' -> (row on the week grid starting at 9 AM, '9:00 AM – 10:00 AM'). None when the text is not a time."""
    try:
        hour = datetime.datetime.strptime(time_text, "%I:%M %p").hour
    except (ValueError, TypeError):
        return None
    if not 9 <= hour <= 16:
        return None
    return hour - 9, f"{_hour_label(hour)} \u2013 {_hour_label(hour + 1)}"


WEEK_HOURS = [{"label": f"{h % 12 or 12} {'AM' if h < 12 else 'PM'}", "lunch": h == 12} for h in range(9, 17)]


def _calendar_url(request):
    """Calendar address that keeps the week or month the staff member was looking at."""
    base = reverse("staff_schedule")
    if request.POST.get("view") == "week":
        week = _parse_day(request.POST.get("week", ""))
        if week:
            return f"{base}?week={_monday(week):%Y-%m-%d}"
    month = _parse_month(request.POST.get("month", ""))
    if not month:
        return base
    day = _parse_day(request.POST.get("day", ""))
    return f"{base}?month={month:%Y-%m}" + (f"&day={day:%Y-%m-%d}" if day else "")


@staff_required
def staff_schedule(request):
    """Days the office is closed and single time slots staff blocked. The booking calendar reads both."""
    closure_form, slot_form = ClosureForm(), BlockedSlotForm()
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "add_closure":
            closure_form = ClosureForm(request.POST)
            if closure_form.is_valid():
                day, reason = closure_form.cleaned_data["date"], closure_form.cleaned_data["reason"]
                with transaction.atomic():
                    OfficeClosure.objects.create(date=day, reason=reason)
                    affected = list(LegalRequest.objects.filter(kind="book", appointment_date=day, status__in=LegalRequest.ACTIVE_APPOINTMENT)
                                    .select_related("user"))
                    for a in affected:
                        _tell_citizen(a, f"The office will be closed on {day:%A, %B} {day.day} ({reason}). Staff will contact you to move your appointment.",
                                      f"The office is closed on {day:%b} {day.day}. Your appointment needs a new time")
                    log_activity(request.user, "closure", f"{day:%Y-%m-%d}", f"Closed: {reason}; {len(affected)} appointment(s) affected", request)
                messages.success(request, f"{day:%b} {day.day} is now closed to bookings."
                                 + (f" {len(affected)} citizen(s) with an appointment that day were notified. Move them from the Upcoming tab." if affected else ""))
                return redirect(_calendar_url(request))
        elif action == "add_slot":
            slot_form = BlockedSlotForm(request.POST)
            if slot_form.is_valid():
                d = slot_form.cleaned_data
                with transaction.atomic():
                    BlockedSlot.objects.create(date=d["date"], time=d["time"], reason=d["reason"], created_by=request.user)
                    log_activity(request.user, "closure", f"{d['date']:%Y-%m-%d} {d['time']}",
                                 f"Time blocked: {d['reason']}", request)
                messages.success(request, f"{d['date']:%b} {d['date'].day}, {d['time']} is blocked.")
                return redirect(_calendar_url(request))
        elif action in ("remove_closure", "remove_slot"):
            model = OfficeClosure if action == "remove_closure" else BlockedSlot
            row = model.objects.filter(pk=request.POST.get("pk", "").strip() or 0).first() if request.POST.get("pk", "").isdigit() else None
            if row:
                label = f"{row.date:%Y-%m-%d}" + (f" {row.time}" if action == "remove_slot" else "")
                row.delete()
                log_activity(request.user, "closure", label, "Opened again", request)
                messages.success(request, "Opened again for bookings.")
            else:
                messages.error(request, "That entry no longer exists.")
            return redirect(_calendar_url(request))
        else:
            messages.error(request, "Unknown action.")
            return redirect(_calendar_url(request))
    now = today()
    view = "month" if ("month" in request.GET or request.GET.get("view") == "month") else "week"
    week_given = _parse_day(request.GET.get("week", ""))
    week_start = _monday(week_given or now)
    month = _parse_month(request.GET.get("month", "")) if view == "month" else None
    month = month or (week_start.replace(day=1) if view == "week" and week_given else now.replace(day=1))
    if view == "month":
        weeks_dates = calendar.Calendar(firstweekday=0).monthdatescalendar(month.year, month.month)
        first, last = weeks_dates[0][0], weeks_dates[-1][-1]
    else:
        weeks_dates = []
        first, last = week_start, week_start + datetime.timedelta(days=6)
    order = {t: i for i, (t, _label) in enumerate(TIME_CHOICES)}

    closures = list(OfficeClosure.objects.filter(date__range=(first, last)))
    closed = {c.date for c in closures}
    entries = []
    for a in LegalRequest.objects.filter(kind="book", status="Scheduled", appointment_date__range=(first, last)).select_related("user__profile"):
        entries.append((a.appointment_date, 0, order.get(a.appointment_time, 99), {"kind": "appt", "a": a}))
    for c in closures:
        entries.append((c.date, -2, 0, {"kind": "closure", "c": c}))
    for sl in BlockedSlot.objects.filter(date__range=(first, last)).select_related("created_by"):
        entries.append((sl.date, 0, order.get(sl.time, 99), {"kind": "slot", "s": sl}))
    for d, n in HOLIDAYS.items():
        if first <= d <= last and d not in closed:
            entries.append((d, -1, 0, {"kind": "holiday", "name": n}))
    entries.sort(key=lambda e: (e[0], e[1], e[2]))
    by_day = {}
    for d, _a, _b, item in entries:
        by_day.setdefault(d, []).append(item)

    weeks = [[{"date": d, "in_month": d.month == month.month, "weekend": d.weekday() >= 5, "today": d == now,
               "closed": any(i["kind"] in ("closure", "holiday") for i in by_day.get(d, [])), "items": by_day.get(d, []), "shown": by_day.get(d, [])[:3], "more": max(len(by_day.get(d, [])) - 3, 0)}
              for d in week] for week in weeks_dates]
    days = [{"date": d, "items": by_day[d]} for d in sorted(by_day) if d.month == month.month]

    # Week grid: Monday to Friday columns (Saturday and Sunday only when something is on them), one row per office hour.
    week_days = []
    if view == "week":
        for i in range(7):
            d = week_start + datetime.timedelta(days=i)
            items = by_day.get(d, [])
            blocks, allday = [], []
            for it in items:
                if it["kind"] in ("appt", "slot"):
                    pos = _slot_position(it["a"].appointment_time if it["kind"] == "appt" else it["s"].time)
                    if pos:
                        blocks.append({**it, "row": pos[0], "range": pos[1]})
                    else:
                        allday.append(it)      # a time outside the 9 to 5 grid still shows up, never hidden
                else:
                    allday.append(it)          # closed day or holiday
            off = next((it for it in items if it["kind"] in ("closure", "holiday")), None)
            week_days.append({"date": d, "today": d == now, "items": items, "blocks": blocks, "allday": allday, "off": off,
                              "off_label": (off.get("name") or off["c"].reason) if off else "", "show": i < 5 or bool(items)})
    dialog_days = ([{"date": c["date"], "today": c["today"], "items": c["items"]} for w in weeks for c in w if c["items"]]
                   if view == "month" else [d for d in week_days if d["items"]])
    # Everything in the visible month or week, in date order, listed under the calendar.
    list_days = ([d for d in days] if view == "month" else [{"date": d["date"], "items": d["items"]} for d in week_days if d["items"]])
    appt_count = sum(1 for d in list_days for it in d["items"] if it["kind"] == "appt")
    has_allday = any(d["allday"] for d in week_days)
    week_cols = sum(1 for d in week_days if d["show"])
    sel = _parse_day(request.GET.get("day", ""))
    if not sel or not first <= sel <= last:
        sel = now if first <= now <= last and now.month == month.month else month
    sel_items = by_day.get(sel, []) if view == "month" else []
    week_title = f"{week_start:%b} {week_start.day} \u2013 {week_start + datetime.timedelta(days=4):%b} {(week_start + datetime.timedelta(days=4)).day}, {(week_start + datetime.timedelta(days=4)).year}"
    prev_month = (month - datetime.timedelta(days=1)).replace(day=1)
    next_month = (month + datetime.timedelta(days=31)).replace(day=1)
    prev_week, next_week = week_start - datetime.timedelta(days=7), week_start + datetime.timedelta(days=7)
    first_of_month = month if month != now.replace(day=1) else now
    return render(request, "staff/schedule.html", {
        "closure_form": closure_form, "slot_form": slot_form, "days": days, "today": now, "weeks": weeks, "month": month,
        "view": view, "sel": sel, "sel_items": sel_items, "week_start": week_start, "week_days": week_days, "week_hours": WEEK_HOURS, "week_title": week_title,
        "dialog_days": dialog_days, "list_days": list_days, "appt_count": appt_count, "has_allday": has_allday, "week_cols": week_cols,
        "prev_week": prev_week if prev_week.year >= 2000 else None, "next_week": next_week if next_week.year <= 2100 else None,
        "is_this_week": week_start == _monday(now),
        "week_link": _monday(first_of_month), "month_link": week_start.replace(day=1),
        "prev_month": prev_month if prev_month.year >= 2000 else None,
        "next_month": next_month if next_month.year <= 2100 else None,
        "is_this_month": month == now.replace(day=1)})


@staff_required
def staff_activity(request):
    """Who did what, and when. Read-only for everyone, newest first."""
    items = ActivityLog.objects.select_related("actor")
    action = request.GET.get("action", "")
    who = request.GET.get("who", "")
    q = request.GET.get("q", "").strip()
    if action in dict(ActivityLog.ACTION_CHOICES):
        items = items.filter(action=action)
    else:
        action = ""
    if who.isdigit():
        items = items.filter(actor_id=int(who))
    else:
        who = ""
    if q:
        items = items.filter(Q(target__icontains=q) | Q(detail__icontains=q) | Q(actor_name__icontains=q))
    page = Paginator(items, 25).get_page(request.GET.get("page"))
    keep = request.GET.copy()
    keep.pop("page", None)
    context = {
        "page": page, "action": action, "who": who, "q": q,
        "actions": ActivityLog.ACTION_CHOICES,
        "people": User.objects.filter(is_staff=True, is_active=True).order_by("first_name", "username"),
        "querystring": keep.urlencode(),
    }
    return render(request, "staff/activity.html", context)


# ---------- ID verification ----------

@staff_required
def staff_id_checks(request):
    """Every submitted ID, waiting ones first."""
    g = request.GET
    status, q = g.get("status", ""), g.get("q", "").strip()
    items = (IdVerification.objects.select_related("user", "reviewed_by")
             .annotate(order=Case(When(status="pending", then=Value(0)), default=Value(1), output_field=IntegerField())))
    counts = dict(IdVerification.objects.values_list("status").annotate(n=Count("pk")))
    if status in dict(IdVerification.STATUS_CHOICES):
        items = items.filter(status=status)
    else:
        status = ""
    if q:
        items = items.filter(Q(user__first_name__icontains=q) | Q(user__last_name__icontains=q) |
                             Q(user__username__icontains=q) | Q(user__email__icontains=q))
    page = Paginator(items.order_by("order", "-submitted_at"), 20).get_page(g.get("page"))
    keep = g.copy()
    keep.pop("page", None)
    context = {
        "page": page, "status": status, "q": q, "querystring": keep.urlencode(),
        "tabs": [("", "All", sum(counts.values()))] + [(v, label, counts.get(v, 0)) for v, label in IdVerification.STATUS_CHOICES],
    }
    return render(request, "staff/id_checks.html", context)


@staff_required
def staff_id_check_detail(request, pk):
    row = get_object_or_404(IdVerification.objects.select_related("user__profile", "reviewed_by"), pk=pk)

    if request.method == "POST":
        form = IdReviewForm(request.POST)
        if not form.is_valid():
            messages.error(request, next(iter(form.errors.values()))[0])
            return redirect("staff_id_check_detail", pk=pk)
        with transaction.atomic():
            row = IdVerification.objects.select_for_update().select_related("user").get(pk=pk)
            if row.status != form.cleaned_data["seen_status"]:
                messages.error(request, "Someone already reviewed this ID while you had it open. Please check the new result.")
                return redirect("staff_id_check_detail", pk=pk)
            approve = form.cleaned_data["decision"] == "approve"
            new_status = IdVerification.VERIFIED if approve else IdVerification.REJECTED
            if new_status == row.status and (approve or row.reject_reason == form.cleaned_data["reason"]):
                messages.info(request, "Nothing changed: the ID already has this result.")
                return redirect("staff_id_check_detail", pk=pk)
            row.status, row.reject_reason = new_status, form.cleaned_data["reason"]
            row.reviewed_at, row.reviewed_by = timezone.now(), request.user
            row.save(update_fields=["status", "reject_reason", "reviewed_at", "reviewed_by"])
            if approve:
                notify(row.user, "Your ID was approved. You can book a consultation now.")
                detail = f"Approved {row.id_type}"
            else:
                notify(row.user, f"Your ID was not approved: {row.reject_reason[:120]} Please send a new one.")
                detail = f"Rejected {row.id_type}: {row.reject_reason}"
            log_activity(request.user, "id_decision", row.user.username, detail, request)
        messages.success(request, "ID approved. The citizen was notified." if approve else "ID rejected. The citizen was notified with your reason.")
        return redirect("staff_id_check_detail", pk=pk)

    context = {
        "row": row, "citizen": row.user, "citizen_profile": get_profile(row.user),
        "sides": [("front", "Front of ID", row.front), ("back", "Back of ID", row.back)],
        "decisions": ActivityLog.objects.filter(action="id_decision", target=row.user.username).select_related("actor")[:10],
    }
    return render(request, "staff/id_check_detail.html", context)


# ---------- Documents (Module 5) ----------

DOC_TABS = [("todo", "To review"), ("done", "Reviewed"), ("waiting", "Waiting for documents")]


def _doc_back(request):
    """Return to the Documents tab, search and page the staff member was on. Only a plain query string is accepted,
    and it is added to our own path, so nobody can use it to send a staff member to another site."""
    citizen = request.POST.get("citizen", "")
    if citizen.isdigit() and _citizens().filter(pk=int(citizen)).exists():   # the action came from a citizen's page
        return reverse("staff_citizen_detail", args=[int(citizen)]) + "?tab=documents"
    qs = request.POST.get("back", "")
    ok = qs.startswith("?") and len(qs) <= 300 and "\n" not in qs and "\r" not in qs
    return reverse("staff_documents") + (qs if ok else "")


def _citizen_name_q(prefix):
    return Concat(f"{prefix}first_name", Value(" "), f"{prefix}last_name")


@staff_required
def staff_documents(request):
    """Every file citizens uploaded for a request. Staff check each one once, or ask for a missing document."""
    g = request.GET
    tab = g.get("tab") if g.get("tab") in dict(DOC_TABS) else "todo"
    q = g.get("q", "").strip()
    kind = g.get("kind", "") if g.get("kind", "") in dict(Attachment.KIND_CHOICES) else ""

    if tab == "waiting":
        asked = Message.objects.filter(request=OuterRef("pk"), text__startswith=ASK_PREFIX).order_by("-created_at")
        items = (LegalRequest.objects.filter(status="Need more info").select_related("user", "assigned_to")
                 .annotate(citizen_name=_citizen_name_q("user__"), asked_text=Subquery(asked.values("text")[:1]),
                           asked_at=Subquery(asked.values("created_at")[:1])))
        if q:
            items = items.filter(Q(reference__icontains=q) | Q(title__icontains=q) | Q(citizen_name__icontains=q) | Q(user__username__icontains=q))
        items = items.order_by("updated_at", "pk")
    else:
        items = (Attachment.objects.filter(reviewed=(tab == "done"))
                 .select_related("request__user", "request__assigned_to", "uploaded_by", "reviewed_by")
                 .annotate(citizen_name=_citizen_name_q("request__user__")))
        if kind:
            items = items.filter(kind=kind)
        if q:
            items = items.filter(Q(request__reference__icontains=q) | Q(request__title__icontains=q) | Q(citizen_name__icontains=q) |
                                 Q(request__user__username__icontains=q) | Q(file__icontains=q))
        items = items.order_by("-reviewed_at" if tab == "done" else "uploaded_at", "-pk" if tab == "done" else "pk")

    page = Paginator(items, 20).get_page(g.get("page"))
    if tab == "waiting":
        for r in page:   # did the citizen already send something after we asked?
            r.asked_text = (r.asked_text or "")[len(ASK_PREFIX):]
            r.new_docs = Attachment.objects.filter(request=r, uploaded_at__gt=r.asked_at).count() if r.asked_at else 0
    keep = g.copy()
    keep.pop("page", None)
    counts = {"todo": Attachment.objects.filter(reviewed=False).count(), "done": Attachment.objects.filter(reviewed=True).count(),
              "waiting": LegalRequest.objects.filter(status="Need more info").count()}
    tabs_keep = {k: v for k, v in (("q", q), ("kind", kind if tab != "waiting" else "")) if v}
    context = {"page": page, "tab": tab, "q": q, "kind": kind, "kinds": Attachment.KIND_CHOICES,
               "tabs": [(key, label, counts[key], urlencode({"tab": key, **tabs_keep})) for key, label in DOC_TABS],
               "querystring": keep.urlencode(), "back": ("?" + request.GET.urlencode()) if request.GET else "",
               "ask_form": DocumentRequestForm()}
    return render(request, "staff/documents.html", context)


@staff_required
@require_POST
def staff_document_review(request, pk):
    """Mark one file as checked, or put it back to 'to review'. Doing the same thing twice changes nothing."""
    item = get_object_or_404(Attachment.objects.select_related("request"), pk=pk)
    done = request.POST.get("reviewed") == "1"
    with transaction.atomic():
        if item.reviewed != done:
            item.reviewed, item.reviewed_by, item.reviewed_at = done, (request.user if done else None), (timezone.now() if done else None)
            item.save(update_fields=["reviewed", "reviewed_by", "reviewed_at"])
            log_activity(request.user, "document", item.request.reference,
                         f"{'Reviewed' if done else 'Put back to review'}: {item.get_kind_display().lower()} {item.filename}", request)
    messages.success(request, "Marked as reviewed." if done else "Put back in the review list.")
    return redirect(_doc_back(request))


@staff_required
@require_POST
def staff_document_request(request, pk):
    """Ask the citizen for a missing document (pk is the request). Uses the same 'Need more info' flow as the request page."""
    legal_request = get_object_or_404(LegalRequest.objects.select_related("user"), pk=pk)
    form = DocumentRequestForm(request.POST)
    if not legal_request.is_open:
        messages.error(request, "This request is already closed, so a document can't be requested.")
    elif not form.is_valid():
        messages.error(request, "Please write what the citizen should send (5 to 500 characters).")
    else:
        text = form.cleaned_data["text"]
        _ask_for_info(request, legal_request, "Missing document. " + text,
                      f'{_who(request.staff_role)} needs a document for "{legal_request.title[:100]}"',
                      "document", f"Asked for a missing document: {text}")
        messages.success(request, "The citizen was asked to send the document.")
    return redirect(_doc_back(request))


# ---------- Citizens (Module 5) ----------

def _citizens():
    """Citizen accounts only. Staff and attorney accounts are not listed here and never opened here."""
    return User.objects.filter(is_staff=False, is_superuser=False)


@staff_required
def staff_citizens(request):
    g = request.GET
    q, idf = g.get("q", "").strip(), g.get("id", "")
    flagged = g.get("flagged") == "1"
    items = (_citizens().select_related("profile", "id_check")
             .annotate(n_requests=Count("legal_requests", distinct=True), last_request=Max("legal_requests__created_at"),
                       full_name=_citizen_name_q("")))
    if q:
        items = items.filter(Q(full_name__icontains=q) | Q(username__icontains=q) | Q(email__icontains=q) | Q(profile__phone__icontains=q))
    if idf == "none":
        items = items.filter(id_check__isnull=True)
    elif idf in dict(IdVerification.STATUS_CHOICES):
        items = items.filter(id_check__status=idf)
    else:
        idf = ""
    if flagged:
        items = items.filter(profile__flagged_for_attorney=True)
    page = Paginator(items.order_by("-profile__flagged_for_attorney", "-date_joined", "-pk"), 20).get_page(g.get("page"))
    keep = g.copy()
    keep.pop("page", None)
    return render(request, "staff/citizens.html", {
        "page": page, "q": q, "idf": idf, "flagged": flagged, "querystring": keep.urlencode(),
        "id_options": [("none", "Not sent")] + list(IdVerification.STATUS_CHOICES)})


CITIZEN_TABS = [("overview", "Overview"), ("requests", "Requests"), ("documents", "Documents")]


@staff_required
def staff_citizen_detail(request, pk):
    person = get_object_or_404(_citizens().select_related("id_check"), pk=pk)
    profile = get_profile(person)
    tab = request.GET.get("tab") if request.GET.get("tab") in dict(CITIZEN_TABS) else "overview"
    requests_qs = person.legal_requests.all()
    docs_qs = Attachment.objects.filter(request__user=person).select_related("request", "reviewed_by")
    context = {"person": person, "profile": profile, "tab": tab, "tabs": CITIZEN_TABS, "my_role": request.staff_role,
               "n_requests": requests_qs.count(), "n_open": requests_qs.exclude(status__in=FINISHED).count(),
               "last_login": person.last_login, "flag_form": FlagForm(), "ask_form": DocumentRequestForm()}
    if tab == "requests":
        context["page"] = Paginator(requests_qs.order_by("-created_at"), 20).get_page(request.GET.get("page"))
    elif tab == "documents":
        context["page"] = Paginator(docs_qs.order_by("-uploaded_at"), 20).get_page(request.GET.get("page"))
    context["querystring"] = f"tab={tab}"
    context["back"] = f"?tab={tab}"
    context["citizen_id"] = person.pk
    return render(request, "staff/citizen_detail.html", context)


def _attorneys():
    return User.objects.filter(is_active=True, is_staff=True).filter(Q(is_superuser=True) | Q(profile__role="attorney"))


@staff_required
@require_POST
def staff_citizen_flag(request, pk):
    """Staff flag a citizen for Atty. Shine. Internal only: the citizen is not told."""
    person = get_object_or_404(_citizens(), pk=pk)
    profile = get_profile(person)
    form = FlagForm(request.POST)
    if profile.flagged_for_attorney:
        messages.info(request, "This citizen is already flagged for Atty. Shine.")
    elif not form.is_valid():
        messages.error(request, "Please tell Atty. Shine why (5 to 300 characters).")
    else:
        reason = form.cleaned_data["reason"]
        name = person.get_full_name() or person.username
        with transaction.atomic():
            profile.flagged_for_attorney, profile.flag_reason = True, reason
            profile.flagged_by, profile.flagged_at = request.user, timezone.now()
            profile.save(update_fields=["flagged_for_attorney", "flag_reason", "flagged_by", "flagged_at"])
            log_activity(request.user, "citizen", person.username, f"Flagged for attorney review: {reason}", request)
            who = request.user.get_full_name() or request.user.username
            for atty in _attorneys().exclude(pk=request.user.pk):
                notify(atty, f"{who} flagged {name} for your review"[:200])
        messages.success(request, "Flagged. Atty. Shine will see it on this citizen's page.")
    return redirect("staff_citizen_detail", pk=pk)


@attorney_required
@require_POST
def staff_citizen_unflag(request, pk):
    """Only Atty. Shine clears a flag: it is her decision."""
    person = get_object_or_404(_citizens(), pk=pk)
    profile = get_profile(person)
    if profile.flagged_for_attorney:
        flagger = profile.flagged_by
        with transaction.atomic():
            profile.flagged_for_attorney, profile.flag_reason, profile.flagged_by, profile.flagged_at = False, "", None, None
            profile.save(update_fields=["flagged_for_attorney", "flag_reason", "flagged_by", "flagged_at"])
            log_activity(request.user, "citizen", person.username, "Cleared the attorney review flag", request)
            if flagger and flagger.pk != request.user.pk:
                notify(flagger, f"Atty. Shine reviewed {person.get_full_name() or person.username} and cleared your flag"[:200])
        messages.success(request, "Flag cleared.")
    return redirect("staff_citizen_detail", pk=pk)


# ---------- Messages: the support chat (Module 6) ----------

CHAT_TABS = [("needs", "Needs a person"), ("ai", "With the AI helper"), ("done", "Resolved")]


def _person(chat):
    return (chat.user.get_full_name() or chat.user.username) if chat.user else "Guest"


def _chat_note(user, text):
    """Tell the citizen something about their chat: one notification, not one per message."""
    if user and not user.notifications.filter(text=text, is_read=False).exists():
        notify(user, text)


@staff_required
def staff_messages(request):
    g = request.GET
    tab = g.get("tab") if g.get("tab") in dict(CHAT_TABS) else "needs"
    q, show = g.get("q", "").strip(), g.get("show", "")
    last = SupportMessage.objects.filter(chat=OuterRef("pk")).exclude(sender="sys").order_by("-created_at")
    base = (SupportChat.objects.annotate(n_user=Count("messages", filter=Q(messages__sender="user")), last_sender=Subquery(last.values("sender")[:1]),
                                         last_text=Subquery(last.values("text")[:1]), person=_citizen_name_q("user__"))
            .filter(n_user__gt=0).select_related("user", "assigned_to"))
    counts = {"needs": base.filter(is_closed=False, handed_to_staff=True).count(),
              "ai": base.filter(is_closed=False, handed_to_staff=False).count(), "done": base.filter(is_closed=True).count()}
    items = {"needs": base.filter(is_closed=False, handed_to_staff=True), "ai": base.filter(is_closed=False, handed_to_staff=False),
             "done": base.filter(is_closed=True)}[tab]
    if q:
        items = items.filter(Q(person__icontains=q) | Q(user__username__icontains=q) | Q(user__email__icontains=q))
    if show == "mine":
        items = items.filter(assigned_to=request.user)
    elif show == "none":
        items = items.filter(assigned_to=None)
    elif show == "escalated":
        items = items.filter(escalated=True)
    else:
        show = ""
    items = items.order_by("updated_at" if tab == "needs" else "-updated_at", "pk")
    page = Paginator(items, 20).get_page(g.get("page"))
    keep = g.copy()
    keep.pop("page", None)
    return render(request, "staff/messages.html", {
        "page": page, "tab": tab, "q": q, "show": show, "querystring": keep.urlencode(),
        "tabs": [(key, label, counts[key]) for key, label in CHAT_TABS]})


@staff_required
def staff_message_detail(request, pk):
    chat = get_object_or_404(SupportChat.objects.select_related("user", "assigned_to", "escalated_by", "resolved_by"), pk=pk)
    return render(request, "staff/message_detail.html", {
        "chat": chat, "thread": chat.messages.select_related("staff"), "person": _person(chat), "my_role": request.staff_role,
        "reply_form": ChatReplyForm(), "escalate_form": EscalateForm(),
        "can_resolve": request.staff_role == "attorney" or not chat.escalated,
        "can_take": not chat.assigned_to_id or chat.assigned_to_id == request.user.pk or request.staff_role == "attorney"})


def _open_chat_or_back(request, pk):
    chat = get_object_or_404(SupportChat.objects.select_related("user"), pk=pk)
    if chat.is_closed:
        messages.error(request, "This conversation is already resolved.")
        return chat, redirect("staff_message_detail", pk=pk)
    return chat, None


@staff_required
@require_POST
def staff_message_reply(request, pk):
    chat, back = _open_chat_or_back(request, pk)
    if back:
        return back
    form = ChatReplyForm(request.POST)
    if not chat.handed_to_staff:
        messages.error(request, "Take over from the AI helper first, then reply.")
    elif not form.is_valid():
        messages.error(request, "Please type a message first (up to 1,000 characters).")
    else:
        with transaction.atomic():
            SupportMessage.objects.create(chat=chat, sender="staff", staff=request.user, text=form.cleaned_data["text"])
            if not chat.assigned_to_id:
                chat.assigned_to = request.user
            chat.save()
            _chat_note(chat.user, "The Legal Assistance Team replied in your support chat")
            log_activity(request.user, "message", f"Chat #{chat.pk}", f"Replied to {_person(chat)}", request)
        messages.success(request, "Reply sent.")
    return redirect("staff_message_detail", pk=pk)


@staff_required
@require_POST
def staff_message_takeover(request, pk):
    """Take a chat over from the AI helper (or pick up one that is waiting). The AI stops answering."""
    chat, back = _open_chat_or_back(request, pk)
    if back:
        return back
    if chat.assigned_to_id and chat.assigned_to_id != request.user.pk and request.staff_role != "attorney":
        messages.error(request, f"This chat is with {chat.assigned_to.get_full_name() or chat.assigned_to.username}.")
        return redirect("staff_message_detail", pk=pk)
    with transaction.atomic():
        was_ai = not chat.handed_to_staff
        chat.handed_to_staff, chat.assigned_to = True, request.user
        chat.save()
        if was_ai:
            SupportMessage.objects.create(chat=chat, sender="sys", text="A member of the Legal Assistance Team joined the chat.")
        log_activity(request.user, "message", f"Chat #{chat.pk}", f"Took over the chat with {_person(chat)}" if was_ai else f"Picked up the chat with {_person(chat)}", request)
    messages.success(request, "You are now handling this chat.")
    return redirect("staff_message_detail", pk=pk)


@staff_required
@require_POST
def staff_message_escalate(request, pk):
    """Pass the chat to Atty. Shine, with a reason only staff can read."""
    chat, back = _open_chat_or_back(request, pk)
    if back:
        return back
    form = EscalateForm(request.POST)
    if chat.escalated:
        messages.info(request, "This chat is already with Atty. Shine.")
    elif not form.is_valid():
        messages.error(request, "Please tell Atty. Shine why (5 to 300 characters).")
    else:
        reason = form.cleaned_data["reason"]
        with transaction.atomic():
            chat.escalated, chat.escalated_by, chat.escalated_at, chat.escalation_reason = True, request.user, timezone.now(), reason
            chat.handed_to_staff = True   # a person is on it now, so the AI stops answering
            chat.save()
            SupportMessage.objects.create(chat=chat, sender="sys", text="Your conversation was passed to Atty. Shine for her attention.")
            who = request.user.get_full_name() or request.user.username
            for atty in _attorneys().exclude(pk=request.user.pk):
                notify(atty, f"{who} passed a support chat with {_person(chat)} to you"[:200])
            log_activity(request.user, "message", f"Chat #{chat.pk}", f"Escalated to Atty. Shine: {reason}", request)
        messages.success(request, "Passed to Atty. Shine.")
    return redirect("staff_message_detail", pk=pk)


@staff_required
@require_POST
def staff_message_resolve(request, pk):
    """Close the conversation. An escalated chat is Atty. Shine's to close."""
    chat, back = _open_chat_or_back(request, pk)
    if back:
        return back
    if chat.escalated and request.staff_role != "attorney":
        raise PermissionDenied
    with transaction.atomic():
        chat.is_closed, chat.resolved_by, chat.resolved_at = True, request.user, timezone.now()
        chat.save()
        SupportMessage.objects.create(chat=chat, sender="sys", text="This conversation was marked resolved. Start a new chat any time you need us.")
        if chat.user:
            notify(chat.user, "Your support chat was marked resolved")
        log_activity(request.user, "message", f"Chat #{chat.pk}", f"Marked resolved: {_person(chat)}", request)
    messages.success(request, "Marked as resolved.")
    return redirect("staff_message_detail", pk=pk)


# ---------- Contact inquiries (Module 6) ----------

CONTACT_TABS = [("new", "New"), ("handled", "Handled")]
DELETION_TEXT = "Account deletion request."


@staff_required
def staff_contacts(request):
    g = request.GET
    tab = g.get("tab") if g.get("tab") in dict(CONTACT_TABS) else "new"
    q = g.get("q", "").strip()
    topic = g.get("topic", "") if g.get("topic", "") in dict(ContactMessage.TOPIC_CHOICES) else ""
    items = ContactMessage.objects.select_related("handled_by", "replied_by").filter(is_handled=(tab == "handled"))
    if topic:
        items = items.filter(topic=topic)
    if q:
        items = items.filter(Q(name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q) | Q(message__icontains=q))
    items = items.order_by("-handled_at" if tab == "handled" else "created_at", "-pk" if tab == "handled" else "pk")
    page = Paginator(items, 20).get_page(g.get("page"))
    keep = g.copy()
    keep.pop("page", None)
    counts = {"new": ContactMessage.objects.filter(is_handled=False).count(), "handled": ContactMessage.objects.filter(is_handled=True).count()}
    return render(request, "staff/contacts.html", {
        "page": page, "tab": tab, "q": q, "topic": topic, "topics": ContactMessage.TOPIC_CHOICES, "querystring": keep.urlencode(),
        "tabs": [(key, label, counts[key]) for key, label in CONTACT_TABS]})


@staff_required
def staff_contact_detail(request, pk):
    item = get_object_or_404(ContactMessage.objects.select_related("handled_by", "replied_by"), pk=pk)
    account = User.objects.filter(email__iexact=item.email, is_staff=False).first()
    return render(request, "staff/contact_detail.html", {
        "item": item, "account": account, "reply_form": ContactReplyForm(), "is_deletion": item.message.strip() == DELETION_TEXT})


@staff_required
@require_POST
def staff_contact_reply(request, pk):
    """Answer by email (and as a notification when the sender has an account). Saves the reply and marks it handled."""
    item = get_object_or_404(ContactMessage, pk=pk)
    form = ContactReplyForm(request.POST)
    if item.replied_at:
        messages.info(request, "This inquiry already has a reply.")
    elif not form.is_valid():
        messages.error(request, "Please write your reply (5 to 1,500 characters).")
    else:
        text = form.cleaned_data["text"]
        with transaction.atomic():
            item.reply, item.replied_by, item.replied_at = text, request.user, timezone.now()
            item.is_handled, item.handled_by, item.handled_at = True, request.user, item.replied_at
            item.save()
            account = User.objects.filter(email__iexact=item.email, is_staff=False).first()
            if account:
                notify(account, f"The office replied to your message about {item.topic.lower()}. Check your email."[:200])
            log_activity(request.user, "contact", f"Inquiry #{item.pk}", f"Replied to {item.name} ({item.topic})", request)
        try:
            send_mail(f"Re: {item.topic} - Atty. Shine Legal Assistance",
                      f"Hello {item.name},\n\n{text}\n\nAtty. Shine's Legal Assistance Team\n\n---\nYour message:\n{item.message}",
                      django_settings.DEFAULT_FROM_EMAIL, [item.email], fail_silently=False)
            messages.success(request, f"Reply saved and emailed to {item.email}.")
        except Exception:
            messages.warning(request, "Reply saved, but the email could not be sent. Please contact the citizen another way.")
    return redirect("staff_contact_detail", pk=pk)


@staff_required
@require_POST
def staff_contact_handle(request, pk):
    """Mark an inquiry handled without a reply (for example after a phone call), or put it back to New."""
    item = get_object_or_404(ContactMessage, pk=pk)
    done = request.POST.get("handled") == "1"
    with transaction.atomic():
        if item.is_handled != done:
            item.is_handled = done
            item.handled_by, item.handled_at = (request.user, timezone.now()) if done else (None, None)
            item.save(update_fields=["is_handled", "handled_by", "handled_at"])
            log_activity(request.user, "contact", f"Inquiry #{item.pk}", f"{'Marked handled' if done else 'Put back to new'}: {item.name}", request)
    messages.success(request, "Marked as handled." if done else "Put back in the new list.")
    return redirect("staff_contact_detail", pk=pk) if request.POST.get("stay") else redirect("staff_contacts")


# ---------- Announcements and FAQ (Module 7) ----------
# Staff and the attorney may create, edit, publish and archive. Nothing is ever hard-deleted.

def _list_back(request, url_name):
    """Back to the list tab, search and page the staff member came from. Only a plain query string on our own path."""
    qs = request.POST.get("back", "")
    ok = qs.startswith("?") and len(qs) <= 300 and "\n" not in qs and "\r" not in qs
    return reverse(url_name) + (qs if ok else "")


def _short(text, n=60):
    return text if len(text) <= n else text[:n - 1] + "…"


ANN_TABS = [("published", "Published"), ("draft", "Drafts"), ("archived", "Archived")]


@staff_required
def staff_announcements(request):
    g = request.GET
    tab = g.get("tab") if g.get("tab") in dict(ANN_TABS) else "published"
    q = g.get("q", "").strip()[:100]
    kind = g.get("type", "") if g.get("type", "") in dict(Announcement.TYPE_CHOICES) else ""
    items = Announcement.objects.filter(status=tab).select_related("updated_by", "created_by")
    if kind:
        items = items.filter(type=kind)
    if q:
        items = items.filter(Q(title__icontains=q) | Q(summary__icontains=q) | Q(content__icontains=q))
    items = items.order_by("-published_on", "-pk") if tab == "published" else items.order_by("-updated_at", "-pk")
    page = Paginator(items, 20).get_page(g.get("page"))
    keep = g.copy()
    keep.pop("page", None)
    counts = dict(Announcement.objects.order_by().values_list("status").annotate(n=Count("pk")))
    tabs_keep = {k: v for k, v in (("q", q), ("type", kind)) if v}
    return render(request, "staff/announcements.html", {
        "page": page, "tab": tab, "q": q, "kind": kind, "types": Announcement.TYPE_CHOICES, "today": today(),
        "tabs": [(key, label, counts.get(key, 0), urlencode({"tab": key, **tabs_keep})) for key, label in ANN_TABS],
        "querystring": keep.urlencode(), "back": ("?" + g.urlencode()) if g else ""})


@staff_required
def staff_announcement_edit(request, pk=None):
    """Write a new announcement (pk=None) or change one. Archived ones must be restored first."""
    item = get_object_or_404(Announcement, pk=pk) if pk else None
    if item and item.status == "archived":
        messages.info(request, "This announcement is archived. Restore it first to edit it.")
        return redirect(reverse("staff_announcements") + "?tab=archived")
    if request.method == "POST":
        form = AnnouncementForm(request.POST, instance=item)
        if form.is_valid():
            with transaction.atomic():
                ann = form.save(commit=False)
                is_new = ann.pk is None
                if is_new:
                    ann.created_by = request.user
                ann.updated_by = request.user
                publish = request.POST.get("publish") == "1" and ann.status == "draft"
                if publish:
                    ann.status = "published"
                ann.save()
                what = "Created" if is_new else "Edited"
                what += " and published" if publish else (" draft" if ann.status == "draft" else "")
                log_activity(request.user, "announcement", f"Announcement #{ann.pk}", f'{what}: "{_short(ann.title)}"', request)
            if ann.status == "published":
                messages.success(request, "Published. " + (f"It goes live on {ann.published_on:%b} {ann.published_on.day}." if ann.is_scheduled
                                                           else "It is on the Announcements page now."))
            else:
                messages.success(request, "Saved as a draft. Citizens can't see it until you publish it.")
            return redirect(reverse("staff_announcements") + ("?tab=published" if ann.status == "published" else "?tab=draft"))
        messages.error(request, "Please fix the fields marked below.")
    else:
        form = AnnouncementForm(instance=item, initial=None if item else {"published_on": today()})
    return render(request, "staff/announcement_form.html", {"form": form, "item": item})


@staff_required
@require_POST
def staff_announcement_status(request, pk):
    """Publish, unpublish, archive or restore. Restore puts it back in Drafts, so nothing goes live by surprise."""
    item = get_object_or_404(Announcement, pk=pk)
    moves = {"publish": ("draft", "published", "Published", "Published."),
             "unpublish": ("published", "draft", "Unpublished", "Unpublished. It is back in Drafts and hidden from citizens."),
             "archive": ("draft published", "archived", "Archived", "Archived. It is hidden from citizens."),
             "restore": ("archived", "draft", "Restored to drafts", "Restored to Drafts. Publish it when it is ready.")}
    move = moves.get(request.POST.get("action", ""))
    if not move:
        messages.error(request, "Unknown action.")
    elif item.status not in move[0].split():
        messages.info(request, "Nothing changed: the announcement is already in that state.")
    else:
        with transaction.atomic():
            item.status, item.updated_by = move[1], request.user
            item.save(update_fields=["status", "updated_by", "updated_at"])
            log_activity(request.user, "announcement", f"Announcement #{item.pk}", f'{move[2]}: "{_short(item.title)}"', request)
        note = move[3]
        if move[1] == "published" and item.is_scheduled:
            note = f"Published. It goes live on {item.published_on:%b} {item.published_on.day}."
        messages.success(request, note)
    return redirect(_list_back(request, "staff_announcements"))


FAQ_TABS = [("active", "Active"), ("hidden", "Hidden"), ("archived", "Archived")]


@staff_required
def staff_faqs(request):
    g = request.GET
    tab = g.get("tab") if g.get("tab") in dict(FAQ_TABS) else "active"
    q = g.get("q", "").strip()[:100]
    category = g.get("category", "") if g.get("category", "") in dict(FAQ.CATEGORY_CHOICES) else ""
    where = {"active": Q(is_active=True, is_archived=False), "hidden": Q(is_active=False, is_archived=False), "archived": Q(is_archived=True)}
    items = FAQ.objects.filter(where[tab])
    if category:
        items = items.filter(category=category)
    if q:
        items = items.filter(Q(question__icontains=q) | Q(answer__icontains=q) | Q(keywords__icontains=q))
    items = items.order_by("order", "question")
    page = Paginator(items, 20).get_page(g.get("page"))
    in_chat = set(FAQ.for_chat().values_list("pk", flat=True)[:FAQ.CHAT_LIMIT])
    for f in page:
        f.in_chat = f.pk in in_chat
        f.keyword_list = [k for k in f.keywords.split(",") if k.strip()]
        f.short_keywords = [k for k in f.keyword_list if len(k.strip()) < FAQForm.MIN_KEYWORD]
    keep = g.copy()
    keep.pop("page", None)
    counts = {key: FAQ.objects.filter(cond).count() for key, cond in where.items()}
    tabs_keep = {k: v for k, v in (("q", q), ("category", category)) if v}
    return render(request, "staff/faqs.html", {
        "page": page, "tab": tab, "q": q, "category": category, "categories": FAQ.CATEGORY_CHOICES,
        "chat_limit": FAQ.CHAT_LIMIT, "over_limit": max(0, counts["active"] - FAQ.CHAT_LIMIT),
        "tabs": [(key, label, counts[key], urlencode({"tab": key, **tabs_keep})) for key, label in FAQ_TABS],
        "querystring": keep.urlencode(), "back": ("?" + g.urlencode()) if g else ""})


@staff_required
def staff_faq_edit(request, pk=None):
    item = get_object_or_404(FAQ, pk=pk) if pk else None
    if item and item.is_archived:
        messages.info(request, "This FAQ is archived. Restore it first to edit it.")
        return redirect(reverse("staff_faqs") + "?tab=archived")
    if request.method == "POST":
        form = FAQForm(request.POST, instance=item)
        if form.is_valid():
            with transaction.atomic():
                faq = form.save()
                log_activity(request.user, "faq", f"FAQ #{faq.pk}",
                             f'{"Created" if item is None else "Edited"} ({"shown" if faq.is_active else "hidden"}): "{_short(faq.question)}"', request)
            messages.success(request, "FAQ saved. " + ("It is used by the chat." if faq.pk in set(FAQ.for_chat().values_list("pk", flat=True)[:FAQ.CHAT_LIMIT])
                                                       else "It is not used by the chat right now."))
            return redirect(reverse("staff_faqs") + ("?tab=active" if faq.is_active else "?tab=hidden"))
        messages.error(request, "Please fix the fields marked below.")
    else:
        next_order = (FAQ.objects.aggregate(m=Max("order"))["m"] or 0) + 1 if not item else None
        form = FAQForm(instance=item, initial=None if item else {"order": min(next_order, 999), "is_active": True})
    return render(request, "staff/faq_form.html", {"form": form, "item": item, "chat_limit": FAQ.CHAT_LIMIT})


@staff_required
@require_POST
def staff_faq_status(request, pk):
    """Show, hide, archive or restore. Archiving also hides it, so the chat and the AI helper stop using it."""
    item = get_object_or_404(FAQ, pk=pk)
    action = request.POST.get("action", "")
    state = "archived" if item.is_archived else ("active" if item.is_active else "hidden")
    moves = {"show": ("hidden", "Shown in the chat", "Shown in the chat."),
             "hide": ("active", "Hidden", "Hidden. The chat no longer uses it."),
             "archive": ("active hidden", "Archived", "Archived. The chat no longer uses it."),
             "restore": ("archived", "Restored (hidden)", "Restored to Hidden. Show it when it is ready.")}
    move = moves.get(action)
    if not move:
        messages.error(request, "Unknown action.")
    elif state not in move[0].split():
        messages.info(request, "Nothing changed: the FAQ is already in that state.")
    else:
        with transaction.atomic():
            item.is_active = action == "show"
            item.is_archived = action == "archive"
            item.save(update_fields=["is_active", "is_archived"])
            log_activity(request.user, "faq", f"FAQ #{item.pk}", f'{move[1]}: "{_short(item.question)}"', request)
        messages.success(request, move[2])
    return redirect(_list_back(request, "staff_faqs"))



# ---------- Feedback (Module 8) ----------

@staff_required
def staff_feedback(request):
    """Ratings citizens gave after their request was finished. Read only: staff follow up inside the request."""
    form = FeedbackFilterForm(request.GET or None)
    f = form.cleaned_data if form.is_valid() else {}
    items = Feedback.objects.select_related("request__user")
    if f.get("date_from"):
        items = items.filter(created_at__date__gte=f["date_from"])
    if f.get("date_to"):
        items = items.filter(created_at__date__lte=f["date_to"])
    if f.get("rating") == "low":
        items = items.filter(rating__lte=2)
    elif f.get("rating"):
        items = items.filter(rating=int(f["rating"]))
    q = (f.get("q") or "").strip()
    if q:
        items = items.filter(Q(request__reference__icontains=q) | Q(comment__icontains=q) | Q(request__title__icontains=q)
                             | Q(request__user__first_name__icontains=q) | Q(request__user__last_name__icontains=q)
                             | Q(request__user__username__icontains=q))
    items = items.order_by("-created_at", "-pk")
    agg = items.aggregate(avg=Avg("rating"), n=Count("pk"))
    page = Paginator(items, 20).get_page(request.GET.get("page"))
    keep = request.GET.copy()
    keep.pop("page", None)
    return render(request, "staff/feedback.html", {
        "form": form, "page": page, "querystring": keep.urlencode(), "filtered": bool(f and any(f.values())),
        "avg": round(agg["avg"], 1) if agg["avg"] is not None else None, "count": agg["n"],
        "stars": range(1, 6)})


# ---------- Reports (Module 8) ----------

def _report_filters(request):
    """(report key, bound form, cleaned filters or None). The report name must be one of the three known ones."""
    report = request.GET.get("report", "requests")
    if report not in dict(reports.REPORTS):
        report = "requests"
    form = ReportFilterForm(request.GET)
    return report, form, (form.cleaned_data if form.is_valid() else None)


@staff_required
def staff_reports(request):
    report, form, f = _report_filters(request)
    data = reports.build(report, f or {}, limit=10) if f is not None else None
    keep = {k: v for k, v in request.GET.items() if k != "report" and v}
    export_qs = urlencode({"report": report, **keep})
    t = today()
    other = {k: v for k, v in keep.items() if k not in ("date_from", "date_to")}
    presets = [(label, urlencode({"report": report, **other, "date_from": a.isoformat(), "date_to": t.isoformat()}))
               for label, a in (("This month", t.replace(day=1)), ("Last 30 days", t - datetime.timedelta(days=30)),
                                ("This year", t.replace(month=1, day=1)))]
    return render(request, "staff/reports.html", {
        "report": report, "form": form, "data": data, "export_qs": export_qs, "presets": presets,
        "preview_rows": [list(zip(data["headers"], row)) for row in data["rows"]] if data else [],
        "tabs": [(k, label, urlencode({"report": k, **{a: b for a, b in keep.items() if a in ("date_from", "date_to")}}))
                 for k, label in reports.REPORTS],
        "shows": {"requests": ("status", "kind", "area"), "appointments": ("status",), "feedback": ("rating",)}[report],
        "filters_text": reports.describe(report, f or {})})


@staff_required
@require_GET
def staff_report_export(request, fmt):
    """Download a report as PDF or Excel. Read only, never cached, and every download is written to the activity log."""
    if fmt not in ("pdf", "xlsx"):
        raise Http404
    report, form, f = _report_filters(request)
    if f is None:
        messages.error(request, "Please fix the filters before downloading.")
        return redirect(reverse("staff_reports") + "?" + urlencode({k: v for k, v in request.GET.items() if v}))
    data = reports.build(report, f)
    who = request.user.get_full_name() or request.user.username
    text = reports.describe(report, f)
    if fmt == "pdf":
        body, ctype = reports.to_pdf(data, text, who), "application/pdf"
    else:
        body, ctype = reports.to_xlsx(data, text, who), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    log_activity(request.user, "report", data["title"], f"{fmt.upper()} · {len(data['rows'])} of {data['total']} rows · {text}", request)
    resp = HttpResponse(body, content_type=ctype)
    resp["Content-Disposition"] = f'attachment; filename="{report}-report-{today():%Y-%m-%d}.{fmt}"'
    resp["Cache-Control"] = "private, no-store"
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


# ---------- My profile (Module 8) ----------

PROFILE_TABS = [("details", "My details"), ("notifications", "Notifications"), ("password", "Password")]


@staff_required
def staff_profile(request):
    """A staff member's own profile. Only their own details: role, username and other accounts are not editable here."""
    user, prof = request.user, get_profile(request.user)
    tab = request.GET.get("tab") if request.GET.get("tab") in dict(PROFILE_TABS) else "details"
    if request.method == "POST":
        tab = request.POST.get("section") if request.POST.get("section") in dict(PROFILE_TABS) else "details"
    details = StaffProfileForm(user=user, initial={"full_name": user.get_full_name(), "email": user.email, "phone": prof.phone})
    notify = StaffNotifyForm(initial={k: getattr(prof, k) for k in StaffNotifyForm.base_fields})
    password = StaffPasswordForm(user)
    if request.method == "POST":
        if tab == "details":
            details = StaffProfileForm(request.POST, user=user)
            if details.is_valid():
                d = details.cleaned_data
                first, _, last = d["full_name"].rpartition(" ")
                if not first:
                    first, last = last, ""
                with transaction.atomic():
                    if d["email"] != (user.email or "").lower():
                        prof.email_verified = False
                    if d["phone"] != prof.phone:
                        prof.phone_verified = False
                    user.first_name, user.last_name, user.email, prof.phone = first, last, d["email"], d["phone"]
                    user.save(update_fields=["first_name", "last_name", "email"])
                    prof.save(update_fields=["phone", "email_verified", "phone_verified"])
                    log_activity(user, "profile", user.username, "Changed own details", request)
                messages.success(request, "Your details were saved.")
                return redirect(reverse("staff_profile") + "?tab=details")
        elif tab == "notifications":
            notify = StaffNotifyForm(request.POST)
            if notify.is_valid():
                with transaction.atomic():
                    for k, v in notify.cleaned_data.items():
                        setattr(prof, k, v)
                    prof.save(update_fields=list(notify.cleaned_data))
                    log_activity(user, "profile", user.username, "Changed own notification settings", request)
                messages.success(request, "Your notification settings were saved.")
                return redirect(reverse("staff_profile") + "?tab=notifications")
        else:
            password = StaffPasswordForm(user, request.POST)
            if password.is_valid():
                with transaction.atomic():
                    password.save()
                    log_activity(user, "profile", user.username, "Changed own password", request)
                update_session_auth_hash(request, user)   # stay signed in
                messages.success(request, "Your password was changed.")
                return redirect(reverse("staff_profile") + "?tab=password")
        messages.error(request, "Please fix the fields marked below.")
    return render(request, "staff/profile.html", {
        "tab": tab, "tabs": PROFILE_TABS, "details": details, "notify": notify, "password": password,
        "role_label": "Attorney" if request.staff_role == "attorney" else "Staff"})
