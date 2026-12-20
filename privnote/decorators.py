"""privnote 专用 decorators"""
from functools import wraps
from django.http import HttpResponseForbidden


def staff_required(view_func):
    """Website access requires an active staff session, independent of bot bindings."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        user = request.user
        if user.is_authenticated and user.is_active and user.is_staff:
            return view_func(request, *args, **kwargs)
        return HttpResponseForbidden("仅限工作人员访问")
    return _wrapped
