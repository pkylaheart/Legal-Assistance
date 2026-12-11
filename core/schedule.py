"""
Atty. Shine's appointment calendar.
A day is open on Monday to Friday, except holidays and past days.
A time slot is taken when another active appointment already uses it.
"""
import calendar
import datetime

from django.utils import timezone

from .data import HOLIDAYS, TIME_SLOTS
from .models import BlockedSlot, LegalRequest, OfficeClosure


def today():
    return timezone.localdate()


def closure_reason(day):
    """Reason if staff closed this day in the admin (e.g. 'Atty. Shine out of town')."""
    closure = OfficeClosure.objects.filter(date=day).first()
    return closure.reason if closure else ""


def day_state(day, exclude_pk=None):
    """Return 'past', 'closed', 'holiday', 'full', 'few' or 'open'."""
    if day <= today():
        return "past"
    if day.weekday() >= 5:
        return "closed"
    if day in HOLIDAYS or OfficeClosure.objects.filter(date=day).exists():
        return "holiday"
    free = len(free_slots(day, exclude_pk))
    if free == 0:
        return "full"
    if free <= 2:
        return "few"
    return "open"


NOT_TAKING_A_SLOT = ["Declined", "Closed", "Cancelled"]


def taken_slots(day, exclude_pk=None):
    """Times already used that day. exclude_pk = the appointment being moved (it may keep its own slot)."""
    rows = LegalRequest.objects.filter(kind=LegalRequest.BOOK, appointment_date=day).exclude(status__in=NOT_TAKING_A_SLOT)
    if exclude_pk:
        rows = rows.exclude(pk=exclude_pk)
    return list(rows.values_list("appointment_time", flat=True)) + list(
        BlockedSlot.objects.filter(date=day).values_list("time", flat=True))   # slots staff blocked are not free either


def free_slots(day, exclude_pk=None):
    taken = taken_slots(day, exclude_pk)
    return [t for t in TIME_SLOTS if t not in taken]


def is_bookable(day, time, exclude_pk=None):
    return day_state(day, exclude_pk) in ("open", "few") and time in free_slots(day, exclude_pk)


def calendar_payload(user, exclude_pk=None, days=120):
    """Everything the booking calendar needs, in 2 queries: {iso date: {"s": state, "t": [free times]}}.

    Same rules as day_state(): past / closed (weekend) / holiday / full / few / open.
    "mine" lists the days where this user already has an active appointment (pink ring in the prototype).
    """
    start = today()
    end = start + datetime.timedelta(days=days)
    used = {}
    rows = (LegalRequest.objects.filter(kind=LegalRequest.BOOK, appointment_date__gte=start, appointment_date__lte=end)
            .exclude(status__in=NOT_TAKING_A_SLOT))
    if exclude_pk:
        rows = rows.exclude(pk=exclude_pk)
    for day, time in rows.values_list("appointment_date", "appointment_time"):
        used.setdefault(day, []).append(time)
    for day, time in BlockedSlot.objects.filter(date__gte=start, date__lte=end).values_list("date", "time"):
        used.setdefault(day, []).append(time)
    closed_days = set(OfficeClosure.objects.filter(date__gte=start, date__lte=end).values_list("date", flat=True))
    out = {}
    day = start
    while day <= end:
        if day <= start:
            state, free = "past", []
        elif day.weekday() >= 5:
            state, free = "closed", []
        elif day in HOLIDAYS or day in closed_days:
            state, free = "holiday", []
        else:
            free = [t for t in TIME_SLOTS if t not in used.get(day, [])]
            state = "full" if not free else ("few" if len(free) <= 2 else "open")
        out[day.isoformat()] = {"s": state, "t": free if state in ("open", "few") else []}
        day += datetime.timedelta(days=1)
    mine = [a.appointment_date.isoformat() for a in user.legal_requests.filter(
        kind=LegalRequest.BOOK, status__in=LegalRequest.ACTIVE_APPOINTMENT, appointment_date__isnull=False)]
    return {"days": out, "mine": mine, "today": start.isoformat(), "slots": list(TIME_SLOTS)}


def month_calendar(year, month, selected=None):
    """Build the weeks of a month for the template."""
    weeks = []
    for week in calendar.Calendar(firstweekday=6).monthdatescalendar(year, month):
        row = []
        for day in week:
            if day.month != month:
                row.append(None)
                continue
            state = day_state(day)
            row.append({
                "date": day,
                "state": state,
                "selected": day == selected,
                "clickable": state in ("open", "few"),
                "holiday": HOLIDAYS.get(day, "") or closure_reason(day),
            })
        weeks.append(row)
    return weeks


def month_links(year, month):
    """Return (previous_month, next_month) as 'YYYY-MM' strings."""
    first = datetime.date(year, month, 1)
    prev_month = (first - datetime.timedelta(days=1)).replace(day=1)
    next_month = (first + datetime.timedelta(days=32)).replace(day=1)
    return prev_month.strftime("%Y-%m"), next_month.strftime("%Y-%m")


def first_open_day():
    day = today() + datetime.timedelta(days=1)
    for _ in range(60):
        if day_state(day) in ("open", "few"):
            return day
        day += datetime.timedelta(days=1)
    return None


def unavailable_reason(day, time=None):
    """Why the office can't see anyone then ('' when the day/time is fine). Ignores other bookings."""
    if day.weekday() >= 5:
        return "Weekend"
    if day in HOLIDAYS:
        return HOLIDAYS[day]
    closure = closure_reason(day)
    if closure:
        return closure
    if time:
        block = BlockedSlot.objects.filter(date=day, time=time).first()
        if block:
            return f"Time blocked: {block.reason}"
    return ""


def slot_problem(day, time, exclude_pk=None, allow_today=False):
    """Plain-language reason this appointment can't use day/time, or '' when it can. Used when staff confirm or move one."""
    if day < today() or (day == today() and not allow_today):
        return "That day has already passed or is today. Pick a later day."
    if time not in TIME_SLOTS:
        return "Please pick one of the office hours."
    reason = unavailable_reason(day, time)
    if reason:
        return f"The office is not available then ({reason})."
    if time in taken_slots(day, exclude_pk):
        return "Another appointment already uses that time."
    return ""
