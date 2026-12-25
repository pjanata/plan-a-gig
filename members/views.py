from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from gigs.models import Gig
from members.access import is_organizer, organizer_required
from members.forms import MemberCreationForm, MemberEditForm, MemberSearchForm


def is_privileged(user):
    return (
        user.is_staff or user.is_superuser
        or user.groups.exists() or user.user_permissions.exists()
    )


@login_required
def home(request):
    return render(request, "members/home.html", {
        "gigs": Gig.objects.filter(eligible_members=request.user).order_by("date", "name", "pk"),
        "now": timezone.now(),
    })


@login_required
@require_http_methods(["GET"])
def catalog_home(request):
    return render(request, "catalog/index.html")


@organizer_required
def member_list(request):
    form = MemberSearchForm(request.GET)
    members = get_user_model().objects.prefetch_related("groups", "user_permissions").order_by("username", "pk")
    if form.is_valid():
        for term in form.cleaned_data["q"].split():
            members = members.filter(
                Q(username__icontains=term) | Q(first_name__icontains=term) | Q(last_name__icontains=term)
            )
        if form.cleaned_data["status"]:
            members = members.filter(is_active=form.cleaned_data["status"] == "active")
    else:
        members = members.none()
    for member in members:
        member.organizer_role = member.is_superuser or any(group.name == "Organizers" for group in member.groups.all())
        member.privileged_account = is_privileged(member)
    return render(request, "members/member_list.html", {
        "form": form, "members": members,
        "has_accounts": get_user_model().objects.exists(),
    })


@organizer_required
def member_create(request):
    form = MemberCreationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Member account created.")
        return redirect("member_create")
    return render(request, "members/member_create.html", {"form": form})


@organizer_required
@require_http_methods(["GET", "POST"])
def member_detail(request, pk):
    member = get_object_or_404(get_user_model(), pk=pk)
    privileged = is_privileged(member)
    if request.method == "POST" and privileged:
        raise PermissionDenied
    form = None if privileged else MemberEditForm(
        request.POST if request.method == "POST" else None, instance=member
    )
    if request.method == "POST" and form.is_valid():
        member = form.save(commit=False)
        member.save(update_fields=["username", "first_name", "last_name"])
        messages.success(request, "Member details saved.")
        return redirect("member_detail", pk=member.pk)
    return render(request, "members/member_detail.html", {
        "member": member, "form": form, "privileged": privileged,
        "member_is_organizer": is_organizer(member),
        "gigs": member.eligible_gigs.order_by("date", "name", "pk"),
    })


@organizer_required
@require_http_methods(["GET", "POST"])
def member_deactivate(request, pk):
    member = get_object_or_404(get_user_model(), pk=pk)
    if is_privileged(member):
        raise PermissionDenied
    if request.method == "POST":
        if not member.is_active:
            messages.warning(request, "This account is already inactive.")
        else:
            member.is_active = False
            member.save(update_fields=["is_active"])
            messages.success(request, "Member account deactivated.")
        return redirect("member_detail", pk=member.pk)
    return render(request, "members/member_deactivate.html", {"member": member})


@organizer_required
@require_POST
def member_reactivate(request, pk):
    member = get_object_or_404(get_user_model(), pk=pk)
    if is_privileged(member):
        raise PermissionDenied
    if member.is_active:
        messages.warning(request, "This account is already active.")
    else:
        member.is_active = True
        member.save(update_fields=["is_active"])
        messages.success(request, "Member account reactivated.")
    return redirect("member_detail", pk=member.pk)
