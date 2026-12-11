"""Who may do what on the staff side. Every check runs on the server, not only in the templates.

Two roles can open the staff portal:
  * staff     - daily office work (replies, statuses, schedules, reviews)
  * attorney  - Atty. Shine: everything staff can do, plus the attorney-only decisions
A superuser is always treated as the attorney.
"""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

from .models import get_profile


def staff_role(user):
    """'attorney', 'staff', or None when this user may not use the staff portal."""
    if not (user.is_authenticated and user.is_active and user.is_staff):
        return None
    if user.is_superuser or get_profile(user).role == "attorney":
        return "attorney"
    return "staff"   # includes older staff accounts whose profile still says "citizen"


def _guard(allowed):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            role = staff_role(request.user)
            if role not in allowed:
                raise PermissionDenied   # shows the friendly 403 page
            request.staff_role = role
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


# Any staff member or the attorney
staff_required = _guard({"staff", "attorney"})
# Attorney-only decisions (staff accounts, roles, critical settings, sensitive actions)
attorney_required = _guard({"attorney"})
