from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render


def is_organizer(user):
    return user.is_superuser or user.groups.filter(name="Organizers").exists()


@login_required
def home(request):
    return render(request, "members/home.html", {"is_organizer": is_organizer(request.user)})


@login_required
def organizer_home(request):
    if not is_organizer(request.user):
        raise PermissionDenied
    return render(request, "members/organizer_home.html")
