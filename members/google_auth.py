import hashlib
import secrets
from datetime import timedelta
from functools import wraps

from authlib.common.errors import AuthlibBaseError
from authlib.integrations.django_client import OAuth
from authlib.oidc.core import UserInfo
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST
from joserfc.errors import JoseError
from requests.exceptions import RequestException

from members.access import is_privileged
from members.forms import GoogleEmailForm
from members.models import GoogleIdentity, MemberInvitation


oauth = OAuth()
oauth.register(
    name="google",
    client_id=settings.GOOGLE_OAUTH_CLIENT_ID,
    client_secret=settings.GOOGLE_OAUTH_CLIENT_SECRET,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email", "code_challenge_method": "S256", "default_timeout": 10},
)


def google_client():
    return oauth.create_client("google")


def google_configured():
    return bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET)


@sensitive_variables("token")
def issue_invitation(user):
    token = secrets.token_urlsafe(32)
    MemberInvitation.objects.update_or_create(
        user=user,
        defaults={
            "token_digest": hashlib.sha256(token.encode()).hexdigest(),
            "email_key": hashlib.sha256(user.email.casefold().encode()).hexdigest(),
            "expires_at": timezone.now() + timedelta(days=7),
        },
    )
    return token


def private_response(response):
    patch_cache_control(response, no_store=True, private=True)
    response["Referrer-Policy"] = "same-origin"
    return response


def private_view(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        return private_response(view(request, *args, **kwargs))

    return wrapped


@never_cache
@private_view
@sensitive_post_parameters("token")
@require_http_methods(["GET", "POST"])
def activate(request):
    if request.user.is_authenticated:
        messages.error(request, "Log out before opening a member activation link.")
        return redirect("home")
    if request.method == "POST":
        token = request.POST.get("token", "")
        digest = hashlib.sha256(token.encode()).hexdigest()
        invitation = MemberInvitation.objects.filter(
            token_digest=digest, expires_at__gt=timezone.now(), user__is_active=False,
        ).first()
        if not invitation:
            return private_response(render(request, "members/activation.html", {
                "error": "This activation link is invalid or expired. Ask an organizer for a new link.",
            }, status=400))
        request.session["google_invitation"] = {"id": invitation.pk, "digest": digest}
        return redirect("google_activate")
    return private_response(render(request, "members/activation.html"))


@never_cache
@private_view
@require_http_methods(["GET"])
def google_activate(request):
    invitation_data = request.session.get("google_invitation", {})
    invitation = MemberInvitation.objects.filter(
        pk=invitation_data.get("id"), token_digest=invitation_data.get("digest"),
        expires_at__gt=timezone.now(), user__is_active=False,
    ).select_related("user").first()
    if not invitation:
        messages.error(request, "This activation link is invalid or expired. Ask an organizer for a new link.")
        return redirect("login")
    return private_response(render(request, "members/google_start.html", {
        "form": GoogleEmailForm(initial={"email": invitation.user.email}), "mode": "activate",
    }))


@login_required
@never_cache
@private_view
@require_http_methods(["GET"])
def google_connect(request):
    if GoogleIdentity.objects.filter(user=request.user).exists():
        messages.info(request, "A Google account is already linked. Contact an administrator to change it.")
        return redirect("home")
    return render(request, "members/google_start.html", {
        "form": GoogleEmailForm(initial={"email": request.user.email}), "mode": "link",
    })


@never_cache
@private_view
@require_POST
def google_start(request):
    form = GoogleEmailForm(request.POST)
    mode = request.POST.get("mode", "login")
    if mode not in ("login", "link", "activate") or not form.is_valid():
        messages.error(request, "Enter a valid Google account email to continue.")
        return redirect("login")
    if not google_configured():
        messages.error(request, "Google sign-in is not configured. Contact an administrator.")
        return redirect("login")
    if mode == "link" and not request.user.is_authenticated:
        return redirect("login")
    if mode == "activate" and not request.session.get("google_invitation"):
        messages.error(request, "Open your activation link before continuing.")
        return redirect("login")
    state = secrets.token_urlsafe(32)
    destination = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        destination, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        destination = ""
    request.session["google_flow"] = {
        "state": state, "mode": mode, "email": form.cleaned_data["email"],
        "user_id": request.user.pk if request.user.is_authenticated else None,
        "next": destination,
    }
    try:
        client = google_client()
        response = client.authorize_redirect(
            request, request.build_absolute_uri(reverse("google_callback")),
            state=state, login_hint=form.cleaned_data["email"],
        )
    except (AuthlibBaseError, RequestException, ValueError, RuntimeError):
        request.session.pop("google_flow", None)
        messages.error(request, "Google sign-in is temporarily unavailable. Please try again.")
        return redirect("login")
    return private_response(response)


@never_cache
@private_view
@sensitive_variables("token", "info")
@require_http_methods(["GET"])
def google_callback(request):
    flow = request.session.pop("google_flow", None)
    state = request.GET.get("state", "")
    if not flow or not state.isascii() or not secrets.compare_digest(flow["state"], state):
        messages.error(request, "Google sign-in could not be verified. Please try again.")
        return redirect("login")
    try:
        token = google_client().authorize_access_token(request)
        info = token.get("userinfo")
        if (
            not token.get("id_token") or not isinstance(info, UserInfo)
            or not info.get("sub") or not info.get("email")
            or info.get("email_verified") is not True
        ):
            raise ValueError("Incomplete identity")
        subject, email = info["sub"], info["email"]
        if (
            not isinstance(subject, str) or len(subject) > 255
            or not isinstance(email, str) or len(email) > 254
        ):
            raise ValueError("Invalid identity")
        if email.casefold() != flow["email"].casefold():
            raise ValueError("Account mismatch")
    except (AuthlibBaseError, JoseError, RequestException, ValueError, KeyError):
        messages.error(request, "Google sign-in could not be verified. Check the selected account and try again.")
        return redirect("login")

    mode = flow["mode"]
    if mode == "login":
        identity = GoogleIdentity.objects.select_related("user").filter(subject=subject).first()
        if not identity or not identity.user.is_active:
            messages.error(request, "Google sign-in is unavailable for this account. Contact an organizer.")
            return redirect("login")
        login(request, identity.user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect(flow.get("next") or "home")
    if mode == "link":
        if not request.user.is_authenticated or request.user.pk != flow["user_id"] or not request.user.is_active:
            messages.error(request, "Your session changed. Sign in again before linking Google.")
            return redirect("login")
        try:
            GoogleIdentity.objects.create(user=request.user, subject=subject, email=email)
        except IntegrityError:
            messages.error(request, "This Google account or member is already linked. Contact an administrator.")
            return redirect("home")
        messages.success(request, "Google account linked.")
        return redirect("home")

    if request.user.is_authenticated or flow["user_id"] is not None:
        messages.error(request, "Log out before activating a member account.")
        return redirect("home")
    invitation_data = request.session.pop("google_invitation", {})
    try:
        with transaction.atomic():
            invitation = MemberInvitation.objects.select_for_update().select_related("user").filter(
                pk=invitation_data.get("id"), token_digest=invitation_data.get("digest"),
                expires_at__gt=timezone.now(), user__is_active=False,
            ).first()
            if (
                not invitation or invitation.user.email.casefold() != email.casefold()
                or is_privileged(invitation.user)
            ):
                raise ValueError("Invalid invitation")
            user = invitation.user
            GoogleIdentity.objects.create(user=user, subject=subject, email=email)
            user.is_active = True
            user.save(update_fields=["is_active"])
            invitation.delete()
    except (IntegrityError, ValueError):
        messages.error(request, "Activation could not be completed. Contact an organizer.")
        return redirect("login")
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    messages.success(request, "Your account is activated.")
    return redirect("home")
