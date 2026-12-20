from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from catalog.models import Song
from gigs.models import Gig


class GigMembershipTests(TestCase):
    def setUp(self):
        self.organizer = get_user_model().objects.create_user(username="organizer")
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.member = get_user_model().objects.create_user(username="member")
        self.other = get_user_model().objects.create_user(username="other", is_active=False)
        self.gig = Gig.objects.create(name="Existing gig")
        self.gig.eligible_members.add(self.member)

    def test_organizer_creates_and_updates_gig_members_independently(self):
        self.client.force_login(self.organizer)
        response = self.client.post(
            reverse("gig_create"),
            {"name": "New gig", "voting_timezone": "UTC", "eligible_members": [self.organizer.pk, self.other.pk]},
        )
        gig = Gig.objects.get(name="New gig")
        self.assertRedirects(response, reverse("gig_edit", args=[gig.pk]))
        self.assertCountEqual(gig.eligible_members.all(), [self.organizer, self.other])
        self.assertContains(self.client.get(reverse("gig_edit", args=[gig.pk])), "other (inactive)")

        response = self.client.post(
            reverse("gig_edit", args=[gig.pk]),
            {"name": "Renamed gig", "voting_timezone": "UTC", "eligible_members": [self.member.pk]},
        )
        self.assertRedirects(response, reverse("gig_edit", args=[gig.pk]))
        gig.refresh_from_db()
        self.assertEqual(gig.name, "Renamed gig")
        self.assertCountEqual(gig.eligible_members.all(), [self.member])
        self.assertCountEqual(self.gig.eligible_members.all(), [self.member])

        self.client.post(reverse("gig_edit", args=[gig.pk]), {"name": "Renamed gig", "voting_timezone": "UTC"})
        self.assertFalse(gig.eligible_members.exists())
        self.client.post(
            reverse("gig_edit", args=[gig.pk]),
            {"name": "Renamed gig", "voting_timezone": "UTC", "eligible_members": [self.member.pk]},
        )
        self.assertCountEqual(gig.eligible_members.all(), [self.member])

    def test_invalid_gig_or_members_do_not_save(self):
        self.client.force_login(self.organizer)
        for data in ({}, {"name": "Invalid", "eligible_members": [999999]}):
            with self.subTest(data=data):
                response = self.client.post(reverse("gig_create"), data)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
        self.assertEqual(Gig.objects.count(), 1)
        response = self.client.post(
            reverse("gig_edit", args=[self.gig.pk]),
            {"name": "", "eligible_members": [self.other.pk]},
        )
        self.assertTrue(response.context["form"].errors)
        self.gig.refresh_from_db()
        self.assertEqual(self.gig.name, "Existing gig")
        self.assertCountEqual(self.gig.eligible_members.all(), [self.member])

    def test_organizer_pages_require_organizer_access(self):
        urls = [
            reverse("member_create"),
            reverse("gig_list"),
            reverse("gig_create"),
            reverse("gig_edit", args=[self.gig.pk]),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")
                self.client.force_login(self.member)
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, {}).status_code, 403)
                self.client.logout()

    def test_gig_mutations_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.organizer)
        self.assertEqual(client.post(reverse("gig_create"), {"name": "No CSRF"}).status_code, 403)
        self.assertEqual(client.post(reverse("gig_edit", args=[self.gig.pk]), {}).status_code, 403)


class GigSetupTests(TestCase):
    def setUp(self):
        self.organizer = get_user_model().objects.create_user(username="organizer")
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.member = get_user_model().objects.create_user(username="member")
        self.songs = [Song.objects.create(title=title) for title in ("Alpha", "Beta", "Gamma")]
        self.client.force_login(self.organizer)

    def test_create_and_edit_details_and_snapshot_catalog(self):
        response = self.client.post(
            reverse("gig_create"),
            {"name": "Concert", "venue": "The Hall", "date": "2027-06-30", "voting_timezone": "UTC"},
        )
        gig = Gig.objects.get(name="Concert")
        self.assertRedirects(response, reverse("gig_edit", args=[gig.pk]))
        self.assertEqual(gig.venue, "The Hall")
        self.assertEqual(gig.date, date(2027, 6, 30))
        self.assertCountEqual(gig.candidate_songs.all(), self.songs)
        self.assertContains(self.client.get(reverse("gig_edit", args=[gig.pk])), 'value="2027-06-30"')
        later = Song.objects.create(title="Later")
        self.assertNotIn(later, gig.candidate_songs.all())

        response = self.client.post(
            reverse("gig_edit", args=[gig.pk]),
            {"name": "Concert", "venue": "Other Hall", "date": "2027-07-01", "voting_timezone": "UTC"},
        )
        self.assertRedirects(response, reverse("gig_edit", args=[gig.pk]))
        gig.refresh_from_db()
        self.assertEqual((gig.venue, gig.date), ("Other Hall", date(2027, 7, 1)))
        self.assertCountEqual(gig.candidate_songs.all(), self.songs)

    def test_invalid_date_does_not_save(self):
        response = self.client.post(
            reverse("gig_create"), {"name": "Concert", "date": "2027-02-30"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["date"])
        self.assertFalse(Gig.objects.filter(name="Concert").exists())

    def test_song_selection_persists_without_affecting_other_gigs(self):
        gig = Gig.objects.create(name="One")
        other = Gig.objects.create(name="Two")
        gig.candidate_songs.set(self.songs)
        other.candidate_songs.set(self.songs)
        url = reverse("gig_songs", args=[gig.pk])
        response = self.client.get(url)
        self.assertContains(response, 'name="songs"', count=3)
        revision = response.context["form"]["revision"].value()
        response = self.client.post(url, {"songs": [self.songs[0].pk], "revision": revision})
        self.assertRedirects(response, url)
        self.assertCountEqual(gig.candidate_songs.all(), [self.songs[0]])
        self.assertCountEqual(other.candidate_songs.all(), self.songs)

        revision = self.client.get(url).context["form"]["revision"].value()
        self.client.post(url, {"revision": revision})
        self.assertFalse(gig.candidate_songs.exists())

    def test_stale_selection_is_rejected_without_overwriting_changes(self):
        gig = Gig.objects.create(name="One")
        gig.candidate_songs.set(self.songs[:2])
        url = reverse("gig_songs", args=[gig.pk])
        revision = self.client.get(url).context["form"]["revision"].value()
        gig.candidate_songs.add(self.songs[2])
        response = self.client.post(url, {"songs": [self.songs[0].pk], "revision": revision})
        self.assertContains(response, "The song selection changed")
        self.assertContains(response, "Reload the saved selection")
        self.assertCountEqual(gig.candidate_songs.all(), self.songs)

    def test_invalid_selection_or_revision_is_rejected(self):
        gig = Gig.objects.create(name="One")
        gig.candidate_songs.set(self.songs)
        url = reverse("gig_songs", args=[gig.pk])
        revision = self.client.get(url).context["form"]["revision"].value()
        for data in (
            {"songs": [999999], "revision": revision},
            {"songs": [self.songs[0].pk], "revision": "invalid"},
        ):
            with self.subTest(data=data):
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
                self.assertCountEqual(gig.candidate_songs.all(), self.songs)

    def test_song_selection_requires_organizer_and_csrf(self):
        gig = Gig.objects.create(name="One")
        url = reverse("gig_songs", args=[gig.pk])
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {}).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.organizer)
        self.assertEqual(client.post(url, {}).status_code, 403)


class GigCandidateMigrationTests(TransactionTestCase):
    def test_existing_gigs_receive_current_catalog(self):
        executor = MigrationExecutor(connection)
        executor.migrate([("gigs", "0001_initial")])
        old_apps = executor.loader.project_state([("gigs", "0001_initial")]).apps
        gig = old_apps.get_model("gigs", "Gig").objects.create(name="Existing")
        Song.objects.create(title="Existing song")
        executor = MigrationExecutor(connection)
        executor.migrate([("gigs", "0002_gig_candidate_songs_gig_date_gig_venue")])
        migrated_apps = executor.loader.project_state([("gigs", "0002_gig_candidate_songs_gig_date_gig_venue")]).apps
        migrated_gig = migrated_apps.get_model("gigs", "Gig").objects.get(pk=gig.pk)
        self.assertEqual(migrated_gig.candidate_songs.count(), 1)
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
