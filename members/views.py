from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from members.access import is_organizer, organizer_required
from members.forms import MemberCreationForm


@login_required
def home(request):
    return render(request, "members/home.html", {"is_organizer": is_organizer(request.user)})


@organizer_required
def organizer_home(request):
    return render(request, "members/organizer_home.html")


@organizer_required
def member_create(request):
    form = MemberCreationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Member account created.")
        return redirect("member_create")
    return render(request, "members/member_create.html", {"form": form})
