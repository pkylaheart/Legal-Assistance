"""Live numbers for the staff sidebar. Each one counts exactly what the page it links to lists."""
from .models import Attachment, ContactMessage, IdVerification, LegalRequest, SupportChat
from .schedule import today


def staff_queue_counts():
    from .staff_views import APPT_PENDING, FINISHED, last_sender_role   # same definitions the staff pages use
    waiting_reply = (LegalRequest.objects.exclude(status__in=FINISHED)
                     .annotate(last_role=last_sender_role()).filter(last_role="citizen"))
    return {
        "requests": waiting_reply.count(),                                   # All requests ▸ "needs reply"
        "appointments": LegalRequest.objects.filter(kind="book", status__in=APPT_PENDING,
                                                    appointment_date__gte=today()).count(),   # New requests tab
        "id_checks": IdVerification.objects.filter(status=IdVerification.PENDING).count(),
        "documents": Attachment.objects.filter(reviewed=False).count(),      # "To review" tab
        "messages": SupportChat.objects.filter(is_closed=False, handed_to_staff=True,
                                               messages__sender="user").distinct().count(),   # "Needs a person" tab
        "contacts": ContactMessage.objects.filter(is_handled=False).count(),
    }


# ---------- Pulse: one small "has anything changed?" check for open pages ----------
def fingerprint():
    """A short code that changes whenever data shown on the site changes. Pages poll it and only re-fetch when it moves."""
    import hashlib
    from django.db.models import Count, Max, Q
    from .models import (FAQ, ActivityLog, Announcement, BlockedSlot, Feedback, Message, Notification, OfficeClosure,
                         Profile, StatusHistory, SupportMessage)
    parts = [
        LegalRequest.objects.aggregate(n=Count("pk"), m=Max("updated_at")),
        Message.objects.aggregate(n=Count("pk"), m=Max("pk")),
        Notification.objects.aggregate(n=Count("pk"), m=Max("pk"), u=Count("pk", filter=Q(is_read=False))),
        Attachment.objects.aggregate(n=Count("pk"), m=Max("pk"), r=Count("pk", filter=Q(reviewed=True))),
        IdVerification.objects.aggregate(n=Count("pk"), s=Max("submitted_at"), r=Max("reviewed_at"),
                                         p=Count("pk", filter=Q(status=IdVerification.PENDING))),
        ContactMessage.objects.aggregate(n=Count("pk"), h=Count("pk", filter=Q(is_handled=True)), r=Max("replied_at")),
        SupportChat.objects.aggregate(n=Count("pk"), m=Max("updated_at")),
        SupportMessage.objects.aggregate(n=Count("pk"), m=Max("pk")),
        Announcement.objects.aggregate(n=Count("pk"), m=Max("updated_at")),
        FAQ.objects.aggregate(n=Count("pk"), a=Count("pk", filter=Q(is_active=True)), x=Count("pk", filter=Q(is_archived=True))),
        OfficeClosure.objects.aggregate(n=Count("pk"), m=Max("pk")),
        BlockedSlot.objects.aggregate(n=Count("pk"), m=Max("pk")),
        Feedback.objects.aggregate(n=Count("pk"), m=Max("pk")),
        StatusHistory.objects.aggregate(m=Max("pk")),
        ActivityLog.objects.aggregate(m=Max("pk")),
        Profile.objects.aggregate(f=Count("pk", filter=Q(flagged_for_attorney=True)), t=Max("flagged_at")),
    ]
    return hashlib.md5(repr(parts).encode()).hexdigest()[:12]
