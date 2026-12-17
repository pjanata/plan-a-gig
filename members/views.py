from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from members.access import is_organizer, organizer_required


@login_required
def home(request):
    return render(request, "members/home.html", {"is_organizer": is_organizer(request.user)})


@organizer_required
def organizer_home(request):
    return render(request, "members/organizer_home.html")
