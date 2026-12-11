from .data import PRACTICE_AREAS
from .models import FAQ


def staff_live(request):
    """Waiting-work numbers for the staff sidebar. Only worked out on staff pages, so citizens never pay for it."""
    user = request.user
    if not (user.is_authenticated and user.is_staff and request.path.startswith("/staff/")):
        return {}
    from .live import staff_queue_counts
    counts = staff_queue_counts()
    counts["unread"] = user.notifications.filter(is_read=False).count()
    counts["total"] = sum(counts.values())
    return {"live": counts}


def site_info(request):
    """Values every page can use (nav bar, footer)."""
    unread = 0
    unread_threads = 0
    recent = []
    initials = ""
    if request.user.is_authenticated:
        unread = request.user.notifications.filter(is_read=False).count()
        unread_threads = (request.user.notifications.filter(is_read=False, request__isnull=False)
                          .values("request_id").distinct().count())
        recent = list(request.user.notifications.all()[:5])
        full = (request.user.get_full_name() or request.user.username).split()
        initials = "".join(part[0] for part in full[:2]).upper()
    url_name = getattr(getattr(request, "resolver_match", None), "url_name", "") or ""
    return {
        "unread_count": unread,
        "unread_threads": unread_threads,
        "recent_notifications": recent,
        "initials": initials,
        "url_name": url_name,
        "faqs": list(FAQ.for_chat().values("question", "answer", "keywords")[:FAQ.CHAT_LIMIT]),
        "practice_areas": PRACTICE_AREAS,
        "office": {
            "name": "Office of Councilor Sunshine Abcede",
            "address_1": "Sangguniang Panlungsod Office,",
            "address_2": "Lucena City Hall, Lucena City",
            "phone": "(042) 788 2302",
            "email": "attysunshineabcede@gmail.com",
            "hours": "Monday to Friday, 9:00 AM – 5:00 PM",
        },
    }
