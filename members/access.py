from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def is_organizer(user):
    return user.is_superuser or user.groups.filter(name="Organizers").exists()


def navigation_context(request):
    return {
        "is_organizer": request.user.is_authenticated and is_organizer(request.user),
    }


def organizer_required(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not is_organizer(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapped
