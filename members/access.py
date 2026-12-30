from functools import wraps

from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core.exceptions import PermissionDenied


def is_organizer(user):
    return user.is_superuser or user.groups.filter(name="Organizers").exists()


def is_privileged(user):
    return (
        user.is_staff or user.is_superuser
        or user.groups.exists() or user.user_permissions.exists()
    )


def navigation_context(request):
    return {
        "is_organizer": request.user.is_authenticated and is_organizer(request.user),
        "google_auth_enabled": bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET),
    }


def organizer_required(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not is_organizer(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapped
