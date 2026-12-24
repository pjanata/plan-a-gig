import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse

from catalog.models import Song
from gigs.models import BallotLock, Gig, Vote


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
                "password1": "a-strong-synthetic-password",
                "password2": "a-strong-synthetic-password",
                "is_staff": "on",
                "is_superuser": "on",
                "groups": Group.objects.get(name="Organizers").pk,
            },
        )
        self.assertRedirects(response, reverse("member_create"))
        user = get_user_model().objects.get(username="new-member")
        self.assertTrue(user.check_password("a-strong-synthetic-password"))
        self.assertEqual(user.get_full_name(), "Test Member")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.groups.exists())
        self.client.logout()
        self.assertTrue(
            self.client.login(username="new-member", password="a-strong-synthetic-password")
        )
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)

    def test_invalid_or_duplicate_account_is_rejected(self):
        for data in (
            {},
            {
                "username": "another",
                "password1": "short",
                "password2": "short",
            },
            {
                "username": "organizer",
                "password1": "a-strong-synthetic-password",
                "password2": "a-strong-synthetic-password",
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

    def test_privileged_targets_reject_all_mutations(self):
        staff = get_user_model().objects.create_user(username="staff", is_staff=True)
        grouped = get_user_model().objects.create_user(username="grouped")
        grouped.groups.add(Group.objects.create(name="Other"))
        permitted = get_user_model().objects.create_user(username="permitted")
        permitted.user_permissions.add(Permission.objects.get(codename="view_user"))
        for target in (self.organizer, self.admin, staff, grouped, permitted):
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

    def test_invalid_configuration_is_rejected(self):
        for variables, expected in (
            ({"DJANGO_DEBUG": "yes"}, "DJANGO_DEBUG must be true or false"),
            ({"DATABASE_ENGINE": "invalid"}, "DATABASE_ENGINE must be sqlite or postgresql"),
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
