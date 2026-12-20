import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse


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
        for name in ("home", "organizer_home"):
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
        self.assertNotContains(self.client.get(reverse("home")), 'href="/organizer/"')
        self.assertEqual(self.client.get(reverse("organizer_home")).status_code, 403)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    def test_organizer_has_member_and_organizer_access_but_not_admin(self):
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(reverse("home")), 'href="/organizer/"')
        self.assertEqual(self.client.get(reverse("organizer_home")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    def test_superuser_can_access_organizer_and_admin(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("organizer_home")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)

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
        response = self.client.post(
            reverse("login"), {"username": "", "password": "", "next": "/organizer/"}
        )
        self.assertContains(response, 'for="id_username"')
        self.assertContains(response, 'id="id_username_error"')
        self.assertContains(response, "This field is required.", count=2)
        self.assertContains(response, 'name="next" value="/organizer/"')

        response = self.client.post(
            reverse("login"),
            {
                "username": "organizer",
                "password": "organizer-password",
                "next": "/organizer/",
            },
        )
        self.assertRedirects(response, reverse("organizer_home"))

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
