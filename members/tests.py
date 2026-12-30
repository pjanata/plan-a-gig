import os
import shutil
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from authlib.oidc.core import UserInfo
from authlib.integrations.django_client import OAuth
from joserfc import jwt
from joserfc.jwk import RSAKey
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.http import HttpResponseRedirect
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import Song
from gigs.models import BallotLock, Gig, Vote
from members.models import GoogleIdentity, MemberInvitation


class AccessTests(TestCase):
    def setUp(self):
        self.member = get_user_model().objects.create_user(
            username="member", password="member-password"
        )
        self.organizer = get_user_model().objects.create_user(
            username="organizer", password="organizer-password"
        )
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.admin = get_user_model().objects.create_superuser(
            username="admin", password="admin-password"
        )

    def test_anonymous_users_are_redirected_to_login(self):
        for name in ("home", "member_list"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertRedirects(
                    response, f"{reverse('login')}?next={reverse(name)}"
                )

    def test_member_can_log_in_but_cannot_access_organizer_or_admin(self):
        response = self.client.post(
            reverse("login"), {"username": "member", "password": "member-password"}
        )
        self.assertRedirects(response, reverse("home"))
        self.assertContains(self.client.get(reverse("home")), "Welcome, member")
        self.assertNotContains(self.client.get(reverse("home")), f'href="{reverse("member_list")}"')
        self.assertEqual(self.client.get(reverse("member_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    def test_organizer_has_member_and_organizer_access_but_not_admin(self):
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(reverse("home")), f'href="{reverse("member_list")}"')
        self.assertEqual(self.client.get(reverse("member_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    def test_superuser_can_access_organizer_and_admin(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("member_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)

    def test_organizer_home_and_button_are_removed(self):
        self.client.force_login(self.organizer)
        self.assertNotContains(self.client.get(reverse("home")), 'href="/organizer/"')
        self.assertEqual(self.client.get("/organizer/").status_code, 404)

    def test_navigation_reflects_role_on_multiple_pages(self):
        for user in (self.member, self.organizer, self.admin):
            self.client.force_login(user)
            for page in ("home", "song_frequency"):
                with self.subTest(user=user.username, page=page):
                    response = self.client.get(reverse(page))
                    self.assertEqual(response.status_code, 200)
                    nav = response.content.decode().split("</nav>", 1)[0]
                    self.assertIn(f'action="{reverse("logout")}"', nav)
                    self.assertIn(f'href="{reverse("catalog_home")}"', nav)
                    if user == self.member:
                        self.assertIn(f'href="{reverse("home")}">Gigs</a>', nav)
                        for name in ("member_list", "gig_list"):
                            self.assertNotIn(f'href="{reverse(name)}"', nav)
                    else:
                        for name in ("member_list", "gig_list"):
                            self.assertIn(f'href="{reverse(name)}"', nav)

    def test_anonymous_navigation_has_no_account_links(self):
        response = self.client.get(reverse("login"))
        nav = response.content.decode().split("</nav>", 1)[0]
        for name in ("member_list", "gig_list", "catalog_home", "logout"):
            self.assertNotIn(reverse(name), nav)

    def test_invalid_or_inactive_login_is_rejected(self):
        response = self.client.post(
            reverse("login"), {"username": "member", "password": "wrong"}
        )
        self.assertContains(response, "Please enter a correct")
        self.member.is_active = False
        self.member.save()
        response = self.client.post(
            reverse("login"), {"username": "member", "password": "member-password"}
        )
        self.assertContains(response, "Please enter a correct")
        self.assertRedirects(
            self.client.get(reverse("home")), f"{reverse('login')}?next=/"
        )

    def test_login_form_displays_field_errors_and_preserves_next(self):
        destination = reverse("member_list")
        response = self.client.post(
            reverse("login"), {"username": "", "password": "", "next": destination}
        )
        self.assertContains(response, 'for="id_username"')
        self.assertContains(response, 'id="id_username_error"')
        self.assertContains(response, "This field is required.", count=2)
        self.assertContains(response, f'name="next" value="{destination}"')

        response = self.client.post(
            reverse("login"),
            {
                "username": "organizer",
                "password": "organizer-password",
                "next": destination,
            },
        )
        self.assertRedirects(response, destination)

    def test_logout_requires_post_and_ends_session(self):
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        self.assertRedirects(self.client.post(reverse("logout")), reverse("login"))
        self.assertRedirects(
            self.client.get(reverse("home")), f"{reverse('login')}?next=/"
        )

    def test_login_and_logout_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse("login")).status_code, 403)
        client.force_login(self.member)
        self.assertEqual(client.post(reverse("logout")).status_code, 403)

    def test_deactivated_user_loses_existing_session(self):
        self.client.force_login(self.member)
        self.member.is_active = False
        self.member.save()
        self.assertRedirects(
            self.client.get(reverse("home")), f"{reverse('login')}?next=/"
        )

    def test_there_is_no_public_registration(self):
        self.assertEqual(self.client.get("/accounts/signup/").status_code, 404)


@override_settings(GOOGLE_OAUTH_CLIENT_ID="synthetic-client", GOOGLE_OAUTH_CLIENT_SECRET="synthetic-secret")
class MemberCreationTests(TestCase):
    def setUp(self):
        self.organizer = get_user_model().objects.create_user(
            username="organizer", password="organizer-password"
        )
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.client.force_login(self.organizer)

    def test_organizer_creates_member_without_privileged_roles(self):
        response = self.client.post(
            reverse("member_create"),
            {
                "username": "new-member",
                "first_name": "Test",
                "last_name": "Member",
                "email": "new-member@example.test",
                "is_staff": "on",
                "is_superuser": "on",
                "groups": Group.objects.get(name="Organizers").pk,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("#", response.context["activation_url"])
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        user = get_user_model().objects.get(username="new-member")
        self.assertFalse(user.has_usable_password())
        self.assertFalse(user.is_active)
        self.assertTrue(MemberInvitation.objects.filter(user=user).exists())
        self.assertEqual(user.get_full_name(), "Test Member")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.groups.exists())

    def test_invalid_or_duplicate_account_is_rejected(self):
        for data in (
            {},
            {
                "username": "another",
            },
            {
                "username": "organizer",
                "email": "new@example.test",
            },
        ):
            with self.subTest(data=data):
                response = self.client.post(reverse("member_create"), data)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
        self.assertEqual(get_user_model().objects.count(), 1)

    def test_member_creation_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.organizer)
        self.assertEqual(client.post(reverse("member_create"), {}).status_code, 403)


@override_settings(GOOGLE_OAUTH_CLIENT_ID="synthetic-client", GOOGLE_OAUTH_CLIENT_SECRET="synthetic-secret")
class GoogleAccountTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.organizer = users.create_user("organizer", password="organizer-password")
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.existing = users.create_user("existing", password="existing-password")
        self.client.force_login(self.organizer)
        response = self.client.post(reverse("member_create"), {
            "username": "new", "email": "new@example.test",
        })
        self.member = users.get(username="new")
        self.token = response.context["activation_url"].split("#", 1)[1]
        self.client.logout()

    def begin(self, mode, email="new@example.test", next_url=""):
        with patch("members.google_auth.google_client") as get_client:
            get_client.return_value.authorize_redirect.side_effect = (
                lambda request, uri, **kwargs: HttpResponseRedirect("https://accounts.google.test/")
            )
            response = self.client.post(reverse("google_start"), {"mode": mode, "email": email, "next": next_url})
        self.assertEqual(response.status_code, 302)
        return self.client.session["google_flow"]["state"]

    def finish(self, state, email="new@example.test", subject="google-subject", verified=True):
        with patch("members.google_auth.google_client") as get_client:
            get_client.return_value.authorize_access_token.return_value = {
                "id_token": "synthetic",
                "userinfo": UserInfo({"sub": subject, "email": email, "email_verified": verified}),
            }
            return self.client.get(reverse("google_callback"), {"state": state, "code": "synthetic"})

    def open_invitation(self, token=None):
        return self.client.post(reverse("member_activate"), {"token": token or self.token})

    def test_activation_links_account_once_and_preserves_gig_membership(self):
        gig = Gig.objects.create(name="Gig")
        gig.eligible_members.add(self.member)
        self.assertRedirects(self.open_invitation(), reverse("google_activate"))
        state = self.begin("activate")
        self.assertRedirects(self.finish(state), reverse("home"))
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)
        self.assertFalse(self.member.has_usable_password())
        self.assertTrue(gig.eligible_members.filter(pk=self.member.pk).exists())
        self.assertEqual(GoogleIdentity.objects.get(user=self.member).subject, "google-subject")
        self.assertFalse(MemberInvitation.objects.filter(user=self.member).exists())
        self.client.logout()
        self.assertEqual(self.open_invitation().status_code, 400)
        state = self.begin("login")
        self.assertRedirects(self.finish(state), reverse("home"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.member.pk)
        self.client.logout()
        self.member.is_active = False
        self.member.save()
        state = self.begin("login")
        self.assertRedirects(self.finish(state), reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_mismatch_unverified_invalid_state_and_expired_link_do_not_activate(self):
        self.open_invitation()
        state = self.begin("activate")
        self.assertRedirects(self.finish("wrong-state"), reverse("login"))
        self.assertRedirects(self.finish(state), reverse("login"))
        state = self.begin("activate")
        self.assertRedirects(self.finish(state, email="other@example.test"), reverse("login"))
        state = self.begin("activate")
        self.assertRedirects(self.finish(state, verified=False), reverse("login"))
        state = self.begin("activate", "other@example.test")
        self.assertRedirects(self.finish(state, email="other@example.test"), reverse("login"))
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.assertFalse(GoogleIdentity.objects.exists())
        MemberInvitation.objects.filter(user=self.member).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.open_invitation().status_code, 400)

    def test_existing_user_links_without_replacing_account_or_roles(self):
        gig = Gig.objects.create(name="Gig")
        gig.eligible_members.add(self.existing)
        self.client.force_login(self.existing)
        self.assertEqual(self.client.get(reverse("google_connect")).status_code, 200)
        state = self.begin("link", "existing@example.test")
        self.assertRedirects(self.finish(state, email="existing@example.test"), reverse("home"))
        self.assertEqual(GoogleIdentity.objects.get(user=self.existing).subject, "google-subject")
        self.assertTrue(gig.eligible_members.filter(pk=self.existing.pk).exists())
        self.client.logout()
        state = self.begin("login", "existing@example.test")
        self.assertRedirects(self.finish(state, email="existing@example.test"), reverse("home"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.existing.pk)
        self.assertTrue(self.client.login(username="existing", password="existing-password"))

    def test_link_conflict_and_reissued_invitation_are_rejected(self):
        GoogleIdentity.objects.create(user=self.existing, subject="google-subject", email="existing@example.test")
        self.open_invitation()
        state = self.begin("activate")
        self.assertRedirects(self.finish(state), reverse("login"))
        self.assertFalse(GoogleIdentity.objects.filter(user=self.member).exists())
        self.client.force_login(self.organizer)
        response = self.client.post(reverse("member_invitation", args=[self.member.pk]))
        new_token = response.context["activation_url"].split("#", 1)[1]
        self.client.logout()
        self.assertEqual(self.open_invitation().status_code, 400)
        self.assertRedirects(self.open_invitation(new_token), reverse("google_activate"))

    def test_correcting_pending_email_reissues_and_invalidates_inflight_activation(self):
        self.open_invitation()
        state = self.begin("activate")
        organizer_client = Client()
        organizer_client.force_login(self.organizer)
        url = reverse("member_detail", args=[self.member.pk])
        self.assertContains(organizer_client.get(url), 'name="email"')
        response = organizer_client.post(url, {
            "username": "new", "first_name": "", "last_name": "",
            "email": "corrected@example.test",
        })
        self.assertEqual(response.status_code, 200)
        new_token = response.context["activation_url"].split("#", 1)[1]
        self.member.refresh_from_db()
        self.assertEqual(self.member.email, "corrected@example.test")
        self.assertRedirects(self.finish(state), reverse("login"))
        self.assertEqual(self.open_invitation().status_code, 400)
        self.assertRedirects(self.open_invitation(new_token), reverse("google_activate"))
        state = self.begin("activate", "corrected@example.test")
        self.assertRedirects(self.finish(state, email="corrected@example.test"), reverse("home"))

    def test_pending_email_is_required_and_cannot_duplicate_another_member(self):
        self.existing.email = "taken@example.test"
        self.existing.save(update_fields=["email"])
        self.client.force_login(self.organizer)
        url = reverse("member_detail", args=[self.member.pk])
        for email, error in (("", "This field is required."), ("TAKEN@example.test", "already uses this email")):
            with self.subTest(email=email):
                response = self.client.post(url, {
                    "username": "new", "first_name": "", "last_name": "", "email": email,
                })
                self.assertContains(response, error)
                self.member.refresh_from_db()
                self.assertEqual(self.member.email, "new@example.test")
        self.client.logout()
        self.assertRedirects(self.open_invitation(), reverse("google_activate"))

    def test_editing_pending_name_does_not_invalidate_link(self):
        self.client.force_login(self.organizer)
        response = self.client.post(reverse("member_detail", args=[self.member.pk]), {
            "username": "new", "first_name": "Updated", "last_name": "",
            "email": "new@example.test",
        })
        self.assertRedirects(response, reverse("member_detail", args=[self.member.pk]))
        self.client.logout()
        self.assertRedirects(self.open_invitation(), reverse("google_activate"))

    def test_pending_cannot_be_reactivated_or_promoted_via_invitation(self):
        self.client.force_login(self.organizer)
        self.client.post(reverse("member_reactivate", args=[self.member.pk]))
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.member.groups.add(Group.objects.get(name="Organizers"))
        self.client.logout()
        self.open_invitation()
        state = self.begin("activate")
        self.assertRedirects(self.finish(state), reverse("login"))
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)

    def test_google_forms_and_mutations_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        for name in ("member_activate", "google_start"):
            self.assertEqual(client.post(reverse(name), {}).status_code, 403)
        client.force_login(self.organizer)
        self.assertEqual(client.post(reverse("member_invitation", args=[self.member.pk])).status_code, 403)

    def test_browser_link_form_allows_same_origin_but_rejects_foreign_origins(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.existing)
        response = client.get(reverse("google_connect"), secure=True)
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        self.assertIn("no-store", response["Cache-Control"])
        data = {
            "mode": "link", "email": "existing@example.test",
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        }
        url = reverse("google_start")
        for origin in ("null", "https://attacker.example"):
            with self.subTest(origin=origin):
                self.assertEqual(client.post(url, data, secure=True, HTTP_ORIGIN=origin).status_code, 403)
        with patch("members.google_auth.google_client") as get_client:
            get_client.return_value.authorize_redirect.return_value = HttpResponseRedirect("https://accounts.google.test/")
            response = client.post(url, data, secure=True, HTTP_ORIGIN="https://testserver")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "https://accounts.google.test/")

    def test_browser_activation_forms_allow_same_origin_with_csrf(self):
        client = Client(enforce_csrf_checks=True)
        response = client.get(reverse("member_activate"), secure=True)
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        csrf = client.cookies["csrftoken"].value
        response = client.post(reverse("member_activate"), {
            "token": self.token, "csrfmiddlewaretoken": csrf,
        }, secure=True, HTTP_ORIGIN="https://testserver")
        self.assertRedirects(response, reverse("google_activate"), fetch_redirect_response=False)
        response = client.get(reverse("google_activate"), secure=True)
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        with patch("members.google_auth.google_client") as get_client:
            get_client.return_value.authorize_redirect.return_value = HttpResponseRedirect("https://accounts.google.test/")
            response = client.post(reverse("google_start"), {
                "mode": "activate", "email": "new@example.test", "csrfmiddlewaretoken": csrf,
            }, secure=True, HTTP_ORIGIN="https://testserver")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "https://accounts.google.test/")

    def test_google_login_preserves_only_safe_next_url(self):
        GoogleIdentity.objects.create(user=self.existing, subject="google-subject", email="existing@example.test")
        for destination, expected in ((reverse("song_frequency"), reverse("song_frequency")), ("https://evil.example/", reverse("home"))):
            with self.subTest(destination=destination):
                state = self.begin("login", "existing@example.test", destination)
                self.assertRedirects(self.finish(state, email="existing@example.test"), expected)
                self.client.logout()

    def test_google_subject_lookup_is_case_sensitive(self):
        GoogleIdentity.objects.create(user=self.organizer, subject="synthetic-ABC", email="organizer@example.test")
        GoogleIdentity.objects.create(user=self.existing, subject="synthetic-abc", email="existing@example.test")
        state = self.begin("login", "existing@example.test")
        self.assertRedirects(self.finish(state, email="existing@example.test", subject="synthetic-abc"), reverse("home"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.existing.pk)

    def test_superuser_can_unlink_for_recovery_but_organizer_cannot(self):
        identity = GoogleIdentity.objects.create(user=self.existing, subject="google-subject", email="existing@example.test")
        url = reverse("admin:members_googleidentity_delete", args=[identity.pk])
        self.client.force_login(self.organizer)
        self.assertNotEqual(self.client.post(url, {"post": "yes"}).status_code, 200)
        self.assertTrue(GoogleIdentity.objects.filter(pk=identity.pk).exists())
        superuser = get_user_model().objects.create_superuser("admin", password="admin-password")
        self.client.force_login(superuser)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {"post": "yes"}).status_code, 302)
        self.assertFalse(GoogleIdentity.objects.filter(pk=identity.pk).exists())
        self.assertEqual(self.client.get(reverse("admin:members_googleidentity_add")).status_code, 403)

    def test_real_oidc_client_checks_nonce_audience_and_signature(self):
        oauth = OAuth()
        client = oauth.register(
            name="synthetic", client_id="synthetic-client", client_secret="synthetic-secret",
            client_kwargs={"scope": "openid email", "code_challenge_method": "S256"},
        )
        metadata = {
            "authorization_endpoint": "https://accounts.google.test/authorize",
            "token_endpoint": "https://accounts.google.test/token",
            "issuer": "https://accounts.google.test",
            "jwks_uri": "https://accounts.google.test/keys",
            "id_token_signing_alg_values_supported": ["RS256"],
        }
        key = RSAKey.generate_key(2048, parameters={"kid": "synthetic"})
        self.open_invitation()
        with patch("members.google_auth.google_client", return_value=client), \
             patch.object(client, "load_server_metadata", return_value=metadata), \
             patch.object(client, "fetch_jwk_set", return_value={"keys": [key.as_dict()]}):
            for kind in ("nonce", "audience", "issuer", "signature", "valid"):
                with self.subTest(kind=kind):
                    response = self.client.post(reverse("google_start"), {
                        "mode": "activate", "email": "new@example.test",
                    })
                    self.assertEqual(response.status_code, 302)
                    state = self.client.session["google_flow"]["state"]
                    state_data = client.framework.get_state_data(self.client.session, state)
                    self.assertIn("code_verifier", state_data)
                    claims = {
                        "iss": metadata["issuer"], "aud": "synthetic-client", "sub": "verified-subject",
                        "email": "new@example.test", "email_verified": True,
                        "iat": int(timezone.now().timestamp()),
                        "exp": int((timezone.now() + timedelta(minutes=5)).timestamp()),
                        "nonce": state_data["nonce"],
                    }
                    if kind == "nonce":
                        claims["nonce"] = "wrong-nonce"
                    if kind == "audience":
                        claims["aud"] = "wrong-audience"
                    if kind == "issuer":
                        claims["iss"] = "https://wrong-issuer.example"
                    signing_key = RSAKey.generate_key(2048, parameters={"kid": "synthetic"}) if kind == "signature" else key
                    signed = jwt.encode({"alg": "RS256", "kid": "synthetic"}, claims, signing_key)
                    with patch.object(client, "fetch_access_token", return_value={"id_token": signed, "access_token": "synthetic"}):
                        response = self.client.get(reverse("google_callback"), {"state": state, "code": "synthetic"})
                    self.assertRedirects(response, reverse("home") if kind == "valid" else reverse("login"))
                    self.member.refresh_from_db()
                    self.assertEqual(self.member.is_active, kind == "valid")
        self.assertEqual(GoogleIdentity.objects.get(user=self.member).subject, "verified-subject")


class MemberManagementTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.organizer = users.create_user(username="organizer", password="organizer-password")
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.admin = users.create_superuser(username="admin", password="admin-password")
        self.member = users.create_user(
            username="musician", first_name="Alex", last_name="Example",
            password="member-password",
        )
        self.inactive = users.create_user(username="inactive", is_active=False)
        self.client.force_login(self.organizer)

    def url(self, name, member=None):
        return reverse(name, args=[(member or self.member).pk])

    def test_catalog_page_links_to_catalog_tools(self):
        response = self.client.get(reverse("catalog_home"))
        for name in ("song_list", "orphan_list", "discovery_index"):
            self.assertContains(response, f'href="{reverse(name)}"')
        for name in ("song_list", "discovery_index"):
            self.assertContains(self.client.get(reverse(name)), f'href="{reverse("catalog_home")}"')

    def test_directory_search_filter_and_privileged_accounts(self):
        response = self.client.get(reverse("member_list"), {"q": "alex example", "status": "active"})
        self.assertContains(response, "musician")
        self.assertNotContains(response, self.url("member_detail", self.inactive))
        response = self.client.get(reverse("member_list"), {"status": "inactive"})
        self.assertContains(response, self.url("member_detail", self.inactive))
        self.assertNotContains(response, self.url("member_detail"))
        response = self.client.get(reverse("member_list"), {"q": "no-such-member"})
        self.assertContains(response, "No members match")
        response = self.client.get(reverse("member_list"), {"status": "invalid"})
        self.assertContains(response, "Select a valid choice")
        response = self.client.get(reverse("member_list"))
        self.assertContains(response, self.url("member_detail", self.admin))
        self.assertContains(response, "Organizer")
        self.assertContains(self.client.get(self.url("member_detail", self.admin)), "read-only")

    def test_edit_validation_and_privilege_fields_are_not_writable(self):
        url = self.url("member_detail")
        response = self.client.post(url, {
            "username": "ORGANIZER", "first_name": "Changed", "last_name": "Example",
        })
        self.assertContains(response, "A user with that username already exists.")
        self.member.refresh_from_db()
        self.assertEqual(self.member.username, "musician")
        response = self.client.post(url, {
            "username": "new-name", "first_name": "Updated", "last_name": "Person",
            "is_active": "", "is_staff": "on", "is_superuser": "on",
            "groups": Group.objects.get(name="Organizers").pk,
        })
        self.assertRedirects(response, url)
        self.member.refresh_from_db()
        self.assertEqual((self.member.username, self.member.first_name), ("new-name", "Updated"))
        self.assertTrue(self.member.is_active)
        self.assertFalse(self.member.is_staff or self.member.is_superuser or self.member.groups.exists())

    @override_settings(GOOGLE_OAUTH_CLIENT_ID="synthetic-client", GOOGLE_OAUTH_CLIENT_SECRET="synthetic-secret")
    def test_organizer_adds_google_email_without_linking_existing_member(self):
        url = self.url("member_detail")
        response = self.client.get(url)
        self.assertContains(response, 'name="email"')
        self.assertContains(response, "Not linked")
        response = self.client.post(url, {
            "username": "musician", "first_name": "Alex", "last_name": "Example",
            "email": "musician@example.test",
        })
        self.assertRedirects(response, url)
        self.member.refresh_from_db()
        self.assertEqual(self.member.email, "musician@example.test")
        self.assertFalse(GoogleIdentity.objects.filter(user=self.member).exists())
        self.client.force_login(self.member)
        self.assertContains(self.client.get(reverse("google_connect")), "musician@example.test")

    def test_email_validation_and_edit_do_not_change_linked_identity(self):
        self.inactive.email = "taken@example.test"
        self.inactive.save(update_fields=["email"])
        identity = GoogleIdentity.objects.create(
            user=self.member, subject="synthetic-subject", email="linked@example.test"
        )
        url = self.url("member_detail")
        data = {"username": "musician", "first_name": "Alex", "last_name": "Example"}
        response = self.client.post(url, {**data, "email": "TAKEN@example.test"})
        self.assertContains(response, "already uses this email")
        self.member.refresh_from_db()
        self.assertEqual(self.member.email, "")
        self.assertRedirects(self.client.post(url, {**data, "email": "new@example.test"}), url)
        identity.refresh_from_db()
        self.assertEqual(identity.email, "linked@example.test")
        self.assertContains(self.client.get(url), "Linked (linked@example.test)")

    def test_organizers_can_edit_their_own_member_details_only(self):
        for user in (self.organizer, self.admin):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                url = self.url("member_detail", user)
                response = self.client.get(url)
                self.assertContains(response, 'name="email"')
                self.assertNotContains(response, self.url("member_deactivate", user))
                self.assertNotContains(response, self.url("member_reactivate", user))
                self.assertRedirects(self.client.post(url, {
                    "username": user.username, "first_name": "Updated", "last_name": "Name",
                    "email": f"{user.username}@example.test",
                    "is_active": "", "is_staff": "", "is_superuser": "", "groups": "",
                }), url)
                user.refresh_from_db()
                self.assertEqual(user.first_name, "Updated")
                self.assertEqual(user.email, f"{user.username}@example.test")
                self.assertTrue(user.is_active)
                self.assertEqual(user.is_superuser, user.pk == self.admin.pk)
                self.assertTrue(user.is_superuser or user.groups.filter(name="Organizers").exists())
                self.assertFalse(GoogleIdentity.objects.filter(user=user).exists())
                self.assertEqual(self.client.post(self.url("member_deactivate", user)).status_code, 403)
                self.assertEqual(self.client.post(self.url("member_reactivate", user)).status_code, 403)

    def test_other_privileged_targets_reject_all_mutations(self):
        staff = get_user_model().objects.create_user(username="staff", is_staff=True)
        grouped = get_user_model().objects.create_user(username="grouped")
        grouped.groups.add(Group.objects.create(name="Other"))
        permitted = get_user_model().objects.create_user(username="permitted")
        permitted.user_permissions.add(Permission.objects.get(codename="view_user"))
        other_organizer = get_user_model().objects.create_user(username="other-organizer")
        other_organizer.groups.add(Group.objects.get(name="Organizers"))
        for target in (other_organizer, self.admin, staff, grouped, permitted):
            for name in ("member_detail", "member_deactivate", "member_reactivate"):
                with self.subTest(target=target.username, action=name):
                    self.assertEqual(self.client.post(self.url(name, target), {
                        "username": "modified",
                    }).status_code, 403)
            target.refresh_from_db()
            self.assertNotEqual(target.username, "modified")
            self.assertTrue(target.is_active)

    def test_deactivation_and_reactivation_preserve_gig_data_and_block_session(self):
        gig = Gig.objects.create(name="Practice gig")
        gig.eligible_members.add(self.member)
        song = Song.objects.create(title="Song")
        gig.candidate_songs.add(song)
        vote = Vote.objects.create(gig=gig, song=song, member=self.member, rating=2)
        lock = BallotLock.objects.create(gig=gig, member=self.member)
        member_client = Client()
        member_client.force_login(self.member)
        url = self.url("member_deactivate")
        self.assertContains(self.client.get(url), "eligibility, votes, and ballot locks")
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)
        self.assertRedirects(self.client.post(url), self.url("member_detail"))
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.assertRedirects(member_client.get(reverse("home")), reverse("login") + "?next=/")
        self.assertFalse(member_client.login(username="musician", password="member-password"))
        self.assertContains(self.client.get(self.url("member_detail")), "remains eligible")
        self.assertTrue(gig.eligible_members.filter(pk=self.member.pk).exists())
        self.assertTrue(Vote.objects.filter(pk=vote.pk).exists())
        self.assertTrue(BallotLock.objects.filter(pk=lock.pk).exists())
        self.assertRedirects(self.client.post(self.url("member_reactivate")), self.url("member_detail"))
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)
        self.assertTrue(member_client.login(username="musician", password="member-password"))
        self.assertTrue(gig.eligible_members.filter(pk=self.member.pk).exists())
        self.assertTrue(Vote.objects.filter(pk=vote.pk).exists())
        self.assertTrue(BallotLock.objects.filter(pk=lock.pk).exists())

    def test_access_and_csrf_are_enforced(self):
        endpoints = [
            (reverse("member_list"), "get"),
            (self.url("member_detail"), "get"),
            (self.url("member_deactivate"), "post"),
            (self.url("member_reactivate"), "post"),
        ]
        for user, expected in ((None, 302), (self.member, 403), (self.admin, 200)):
            client = Client()
            if user:
                client.force_login(user)
            for url, method in endpoints:
                with self.subTest(user=user, url=url):
                    response = getattr(client, method)(url)
                    self.assertEqual(response.status_code, 302 if user == self.admin and method == "post" else expected)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.organizer)
        for name in ("member_detail", "member_deactivate", "member_reactivate"):
            self.assertEqual(client.post(self.url(name), {}).status_code, 403)
        self.assertEqual(client.get(self.url("member_reactivate")).status_code, 405)


class ConfigurationTests(SimpleTestCase):
    def run_settings(self, variables, expression="settings.DEBUG"):
        environment = os.environ.copy()
        for name in (
            "DJANGO_SECRET_KEY",
            "DJANGO_DEBUG",
            "DJANGO_ALLOWED_HOSTS",
            "DJANGO_TRUST_PROXY",
            "DATABASE_ENGINE",
            "MYSQL_DB",
            "MYSQL_USER",
            "MYSQL_PASSWORD",
            "MYSQL_HOST",
            "MYSQL_PORT",
        ):
            environment.pop(name, None)
        environment["DJANGO_LOAD_DOTENV"] = "false"
        environment.update(variables)
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "from django.conf import settings; print(" + expression + ")",
            ],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_secret_and_production_hosts_are_required(self):
        result = self.run_settings({})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_SECRET_KEY must be set", result.stderr)

        result = self.run_settings({"DJANGO_SECRET_KEY": "test-key"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_ALLOWED_HOSTS must be set", result.stderr)

    def test_production_uses_secure_settings(self):
        result = self.run_settings(
            {"DJANGO_SECRET_KEY": "test-key", "DJANGO_ALLOWED_HOSTS": "example.com"},
            "(settings.DEBUG, settings.SESSION_COOKIE_SECURE, "
            "settings.CSRF_COOKIE_SECURE, settings.SECURE_SSL_REDIRECT, "
            "settings.SECURE_PROXY_SSL_HEADER)",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "(False, True, True, True, None)")

    def test_postgresql_configuration(self):
        result = self.run_settings(
            {
                "DJANGO_SECRET_KEY": "test-key",
                "DJANGO_DEBUG": "true",
                "DATABASE_ENGINE": "postgresql",
                "POSTGRES_DB": "gigs",
                "POSTGRES_USER": "band",
                "POSTGRES_PASSWORD": "test-password",
                "POSTGRES_HOST": "db.example",
                "POSTGRES_PORT": "5432",
            },
            "(settings.DATABASES['default']['ENGINE'], settings.DATABASES['default']['NAME'])",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "('django.db.backends.postgresql', 'gigs')")

    def test_mysql_configuration(self):
        variables = {
            "DJANGO_SECRET_KEY": "test-key", "DJANGO_DEBUG": "true", "DATABASE_ENGINE": "mysql",
            "MYSQL_DB": "gigs", "MYSQL_USER": "band", "MYSQL_PASSWORD": "test-password",
            "MYSQL_HOST": "db.example",
        }
        result = self.run_settings(
            variables,
            "(settings.DATABASES['default']['ENGINE'], settings.DATABASES['default']['NAME'], "
            "settings.DATABASES['default']['PORT'])",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "('django.db.backends.mysql', 'gigs', '3306')")
        result = self.run_settings({**variables, "MYSQL_PORT": "3307"}, "settings.DATABASES['default']['PORT']")
        self.assertEqual(result.stdout.strip(), "3307")
        for field in ("MYSQL_DB", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_HOST"):
            with self.subTest(field=field):
                result = self.run_settings({**variables, field: ""})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"{field} must be set", result.stderr)

    def test_invalid_configuration_is_rejected(self):
        for variables, expected in (
            ({"DJANGO_DEBUG": "yes"}, "DJANGO_DEBUG must be true or false"),
            ({"DATABASE_ENGINE": "invalid"}, "DATABASE_ENGINE must be sqlite, postgresql, or mysql"),
        ):
            with self.subTest(variables=variables):
                result = self.run_settings(
                    {"DJANGO_SECRET_KEY": "test-key", "DJANGO_DEBUG": "true", **variables}
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)

    def test_dotenv_loads_once_and_environment_overrides_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "config").mkdir()
            shutil.copyfile(
                Path(__file__).resolve().parent.parent / "config" / "settings.py",
                root / "config" / "settings.py",
            )
            (root / ".env").write_text(
                "DJANGO_DEBUG=true\nDJANGO_SECRET_KEY=synthetic-local-key\n",
                encoding="utf-8",
            )
            env = os.environ.copy()
            for name in (
                "DJANGO_SECRET_KEY",
                "DJANGO_DEBUG",
                "DJANGO_ALLOWED_HOSTS",
                "DJANGO_LOAD_DOTENV",
                "PYTHON_DOTENV_DISABLED",
                "DATABASE_ENGINE",
            ):
                env.pop(name, None)
            script = (
                "import os, runpy; "
                "s = runpy.run_path(os.environ['SETTINGS_FILE']); "
                "print(s['DEBUG'], s['SECRET_KEY'] == 'synthetic-local-key')"
            )
            env["SETTINGS_FILE"] = str(root / "config" / "settings.py")
            result = subprocess.run(
                [sys.executable, "-c", script], env=env, capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "True True")

            env.update(
                DJANGO_DEBUG="false",
                DJANGO_SECRET_KEY="synthetic-override",
                DJANGO_ALLOWED_HOSTS="example.com",
            )
            result = subprocess.run(
                [sys.executable, "-c", script], env=env, capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "False False")

            env.pop("DJANGO_SECRET_KEY")
            env["DJANGO_LOAD_DOTENV"] = "false"
            result = subprocess.run(
                [sys.executable, "-c", script], env=env, capture_output=True, text=True
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("DJANGO_SECRET_KEY must be set", result.stderr)
