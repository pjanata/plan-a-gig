from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST

from gigs.models import Gig
from members.access import is_organizer, is_privileged, organizer_required
from members.forms import MemberCreationForm, MemberEditForm, MemberSearchForm
from members.google_auth import google_configured, issue_invitation, private_response
from members.models import GoogleIdentity, MemberInvitation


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
    members = get_user_model().objects.select_related("invitation").prefetch_related("groups", "user_permissions").order_by("username", "pk")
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
@never_cache
@sensitive_variables("token", "url")
def member_create(request):
    form = MemberCreationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        if not google_configured():
            form.add_error(None, "Google sign-in is not configured. Contact an administrator.")
        else:
            try:
                with transaction.atomic():
                    member = form.save(commit=False)
                    member.is_active = False
                    member.set_unusable_password()
                    member.save()
                    token = issue_invitation(member)
            except IntegrityError:
                form.add_error(None, "The username or email is already in use. Please check and retry.")
            else:
                url = request.build_absolute_uri(reverse("member_activate")) + "#" + token
                return private_response(render(request, "members/invitation_created.html", {
                    "member": member, "activation_url": url,
                }))
    return render(request, "members/member_create.html", {"form": form})


@organizer_required
@never_cache
@require_POST
@sensitive_variables("token", "url")
def member_invitation(request, pk):
    if not google_configured():
        messages.error(request, "Google sign-in is not configured. Contact an administrator.")
        return redirect("member_detail", pk=pk)
    with transaction.atomic():
        member = get_object_or_404(get_user_model().objects.select_for_update(), pk=pk)
        if is_privileged(member):
            raise PermissionDenied
        if member.is_active or not MemberInvitation.objects.filter(user=member).exists():
            messages.error(request, "Only pending member accounts can receive a new activation link.")
            return redirect("member_detail", pk=pk)
        token = issue_invitation(member)
    url = request.build_absolute_uri(reverse("member_activate")) + "#" + token
    return private_response(render(request, "members/invitation_created.html", {
        "member": member, "activation_url": url,
    }))


@organizer_required
@never_cache
@sensitive_variables("token", "url")
@require_http_methods(["GET", "POST"])
def member_detail(request, pk):
    with transaction.atomic():
        members = get_user_model().objects
        if request.method == "POST":
            members = members.select_for_update()
        member = get_object_or_404(members, pk=pk)
        privileged = is_privileged(member)
        can_edit = not privileged or member.pk == request.user.pk
        if request.method == "POST" and not can_edit:
            raise PermissionDenied
        pending_invitation = MemberInvitation.objects.filter(user=member).exists()
        old_email = member.email
        form = MemberEditForm(
            request.POST if request.method == "POST" else None, instance=member, pending=pending_invitation
        ) if can_edit else None
        if request.method == "POST" and form.is_valid():
            try:
                with transaction.atomic():
                    member = form.save(commit=False)
                    member.save(update_fields=["username", "first_name", "last_name", "email"])
                    token = issue_invitation(member) if pending_invitation and member.email != old_email else None
            except IntegrityError:
                form.add_error(None, "The username or email is already in use. Please check and retry.")
            else:
                if token:
                    url = request.build_absolute_uri(reverse("member_activate")) + "#" + token
                    return private_response(render(request, "members/invitation_created.html", {
                        "member": member, "activation_url": url,
                    }))
                messages.success(request, "Member details saved.")
                return redirect("member_detail", pk=member.pk)
    return render(request, "members/member_detail.html", {
        "member": member, "form": form, "privileged": privileged, "can_edit": can_edit,
        "member_is_organizer": is_organizer(member),
        "gigs": member.eligible_gigs.order_by("date", "name", "pk"),
        "pending_invitation": pending_invitation,
        "google_identity": GoogleIdentity.objects.filter(user=member).first(),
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
    if MemberInvitation.objects.filter(user=member).exists():
        messages.error(request, "This account must complete Google activation before it can sign in.")
    elif member.is_active:
        messages.warning(request, "This account is already active.")
    else:
        member.is_active = True
        member.save(update_fields=["is_active"])
        messages.success(request, "Member account reactivated.")
    return redirect("member_detail", pk=member.pk)
