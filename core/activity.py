"""One place to write the staff activity log."""
from .models import ActivityLog


def log_activity(actor, action, target="", detail="", request=None):
    """Record one important staff action.

    action: one of ActivityLog.ACTION_CHOICES keys
    target: what it was done to, e.g. the request reference (CMP-2026-0007)
    """
    ip = None
    if request is not None:
        from .security import client_ip
        ip = client_ip(request)
    name = ""
    if actor is not None and getattr(actor, "is_authenticated", False):
        name = actor.get_full_name() or actor.username
    else:
        actor = None
    return ActivityLog.objects.create(actor=actor, actor_name=name, action=action,
                                      target=target[:80], detail=detail[:300], ip_address=ip)
