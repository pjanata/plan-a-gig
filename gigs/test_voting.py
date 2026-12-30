from datetime import datetime, timedelta, timezone as datetime_timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import IntegrityError, OperationalError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from catalog.models import Rehearsal, Song, SongTrack, SourceFolder, TrackSource
from gigs import voting_views
from gigs.forms import GigForm
from gigs.models import BallotLock, Gig, Vote


class VotingTests(TestCase):
    def setUp(self):
        self.member = get_user_model().objects.create_user(username="member")
        self.other = get_user_model().objects.create_user(username="other")
        self.organizer = get_user_model().objects.create_user(username="organizer")
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.songs = [Song.objects.create(title=title) for title in ("Alpha", "Beta", "Gamma")]
        self.gig = Gig.objects.create(name="Gig", voting_cutoff=timezone.now() + timedelta(days=1))
        self.gig.eligible_members.add(self.member)
        self.gig.candidate_songs.set(self.songs)
        self.client.force_login(self.member)
        self.url = reverse("gig_ballot", args=[self.gig.pk])

    def vote(self, song, rating, **params):
        return self.client.post(self.url, {"song_id": song.pk, "rating": rating, **params})

    def vote_async(self, song, rating):
        return self.client.post(
            self.url, {"song_id": song.pk, "rating": rating}, HTTP_ACCEPT="application/json"
        )

    def review(self, rating):
        return self.client.post(reverse("gig_bulk_review", args=[self.gig.pk]), {"rating": rating})

    def confirm(self, token):
        return self.client.post(reverse("gig_bulk_confirm", args=[self.gig.pk]), {"token": token})

    def test_vote_zero_update_and_progress(self):
        response = self.vote(self.songs[0], 0, q="Alpha", status="all", page="1")
        self.assertRedirects(response, self.url + "?q=Alpha&page=1")
        vote = Vote.objects.get(gig=self.gig, member=self.member, song=self.songs[0])
        self.assertEqual(vote.rating, 0)
        response = self.client.get(self.url)
        self.assertContains(response, "1 of 3 rated; 2 remaining")
        self.assertContains(response, 'aria-label="Vote saved"')
        self.assertNotContains(response, "Not yet rated")
        self.assertNotContains(response, "Save vote")
        self.vote(self.songs[0], 4)
        vote.refresh_from_db()
        self.assertEqual(vote.rating, 4)
        self.assertEqual(Vote.objects.count(), 1)

    def test_async_vote_returns_saved_progress_and_validates_input(self):
        response = self.vote_async(self.songs[0], 0)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "song_id": self.songs[0].pk, "rating": 0, "total": 3,
            "rated": 1, "remaining": 2, "percent": 33.3,
        })
        self.assertEqual(self.vote_async(self.songs[1], 5).status_code, 400)
        with patch("gigs.voting_views.Vote.objects.update_or_create", side_effect=OperationalError("synthetic")):
            response = self.vote_async(self.songs[1], 2)
        self.assertEqual(response.status_code, 503)
        self.assertIn("Could not save", response.json()["error"])
        self.assertEqual(Vote.objects.count(), 1)

    def test_ballot_cards_show_descending_choices_without_secondary_text(self):
        response = self.client.get(self.url)
        content = response.content.decode()
        self.assertLess(content.index('name="rating" value="4"'), content.index('name="rating" value="0"'))
        self.assertNotContains(response, "distinct rehearsals.")
        self.assertNotContains(response, "Not yet rated")
        self.assertNotContains(response, "Save vote")
        self.assertContains(response, "row-cols-xl-4")

    def test_returning_ballot_unifies_saved_and_unvoted_votes(self):
        songs = [Song(title=f"Saved {number:02d}") for number in range(25)]
        Song.objects.bulk_create(songs)
        songs = list(Song.objects.filter(title__startswith="Saved ").order_by("title"))
        self.gig.candidate_songs.add(*songs)
        Vote.objects.bulk_create(
            Vote(gig=self.gig, member=self.member, song=song, rating=0)
            for song in songs
        )

        for params in ({}, {"status": "rated"}, {"status": "unvoted"}):
            with self.subTest(params=params):
                response = self.client.get(self.url, params)
                self.assertContains(response, '<input id="hide-rated" class="form-check-input" type="checkbox" disabled>')
                self.assertEqual(len(response.context["songs"]), 28)
                self.assertContains(response, 'data-state="saved"', count=25)
                self.assertContains(response, 'data-state="unvoted"', count=3)
                self.assertNotContains(response, 'id="ballot-status"')

    def test_vote_database_failure_shows_error_and_preserves_choice(self):
        with patch("gigs.voting_views.Vote.objects.update_or_create", side_effect=OperationalError("synthetic")):
            response = self.vote(self.songs[0], 3)
        self.assertContains(response, "Could not save your vote")
        row = next(row for row in response.context["songs"] if row["id"] == self.songs[0].pk)
        self.assertEqual(row["selected_rating"], 3)
        self.assertIsNone(row["rating"])
        self.assertFalse(Vote.objects.exists())

    def test_progress_does_not_round_a_nearly_complete_ballot_to_100_percent(self):
        songs = [Song(title=f"Song {index}") for index in range(297)]
        Song.objects.bulk_create(songs)
        songs = list(Song.objects.filter(title__startswith="Song ").order_by("pk"))
        self.gig.candidate_songs.add(*songs)
        Vote.objects.bulk_create(
            Vote(gig=self.gig, member=self.member, song=song, rating=2)
            for song in [*self.songs, *songs[:-1]]
        )
        response = self.client.get(self.url)
        self.assertContains(response, "299 of 300 rated; 1 remaining")
        self.assertContains(response, 'aria-valuenow="99.7"')
        self.assertEqual(len(response.context["songs"]), 300)

    def test_cutoff_boundary_and_extension(self):
        cutoff = timezone.now()
        self.gig.voting_cutoff = cutoff
        self.gig.save()
        with patch("gigs.voting_views.timezone.now", return_value=cutoff - timedelta(microseconds=1)):
            self.vote(self.songs[0], 2)
        with patch("gigs.voting_views.timezone.now", return_value=cutoff):
            response = self.vote(self.songs[0], 4)
            self.assertRedirects(response, reverse("gig_results", args=[self.gig.pk]), fetch_redirect_response=False)
            self.assertContains(self.client.get(reverse("gig_results", args=[self.gig.pk])), "Your vote was not saved")
            self.assertEqual(Vote.objects.get().rating, 2)
            self.assertEqual(self.review(1).status_code, 302)
        self.gig.voting_cutoff = cutoff + timedelta(days=1)
        self.gig.save()
        with patch("gigs.voting_views.timezone.now", return_value=cutoff):
            self.vote(self.songs[0], 4)
        self.assertEqual(Vote.objects.get().rating, 4)

    def test_results_access_cutoff_home_and_extension(self):
        results_url = reverse("gig_results", args=[self.gig.pk])
        cutoff = timezone.now()
        self.gig.voting_cutoff = cutoff
        self.gig.save()
        with patch("django.utils.timezone.now", return_value=cutoff - timedelta(microseconds=1)):
            self.assertContains(self.client.get(self.url), "Your progress")
            self.assertEqual(self.client.get(results_url).status_code, 404)
            self.assertContains(self.client.get(reverse("home")), f'href="{self.url}"')
            self.assertContains(self.client.get(reverse("home")), "Vote by:")
        with patch("django.utils.timezone.now", return_value=cutoff):
            self.assertRedirects(self.client.get(self.url), results_url)
            self.assertContains(self.client.get(reverse("home")), f'href="{results_url}"')
            self.assertNotContains(self.client.get(reverse("home")), "Vote by:")
            self.assertContains(self.client.get(results_url), "No votes", count=3)
            self.assertEqual(self.vote_async(self.songs[0], 2).status_code, 409)
            self.client.force_login(self.other)
            self.assertEqual(self.client.get(results_url).status_code, 404)
            self.client.force_login(self.organizer)
            self.assertEqual(self.client.get(results_url).status_code, 404)
            self.client.logout()
            self.assertRedirects(self.client.get(results_url), f"{reverse('login')}?next={results_url}")
        self.client.force_login(self.member)
        self.gig.voting_cutoff = None
        self.gig.save()
        self.assertEqual(self.client.get(results_url).status_code, 404)
        self.gig.voting_cutoff = timezone.now() + timedelta(days=1)
        self.gig.save()
        self.assertContains(self.client.get(self.url), "Your progress")
        self.assertEqual(self.client.get(results_url).status_code, 404)

    def test_home_shows_open_deadlines_in_each_gigs_voting_timezone(self):
        cutoff = datetime(2032, 7, 1, 1, 30, tzinfo=datetime_timezone.utc)
        now = cutoff - timedelta(days=1)
        self.gig.voting_cutoff = cutoff
        self.gig.voting_timezone = "America/Los_Angeles"
        self.gig.save()
        hawaii = Gig.objects.create(name="Hawaii", voting_cutoff=cutoff, voting_timezone="Pacific/Honolulu")
        closed = Gig.objects.create(name="Closed", voting_cutoff=now)
        unset = Gig.objects.create(name="Not scheduled")
        for gig in (hawaii, closed, unset):
            gig.eligible_members.add(self.member)

        with patch("members.views.timezone") as home_timezone:
            home_timezone.now.return_value = now
            response = self.client.get(reverse("home"))
        self.assertContains(response, "Vote by:", count=2)
        self.assertContains(response, "June 30, 2032, 6:30 p.m. PDT")
        self.assertContains(response, "(America/Los_Angeles)")
        self.assertContains(response, "June 30, 2032, 3:30 p.m. HST")
        self.assertContains(response, "(Pacific/Honolulu)")
        self.assertContains(response, f'href="{reverse("gig_results", args=[closed.pk])}"')
        self.assertContains(response, f'href="{reverse("gig_ballot", args=[unset.pk])}"')

    def test_results_rank_current_votes_and_include_unvoted_candidates(self):
        self.gig.eligible_members.add(self.other)
        removed = get_user_model().objects.create_user(username="removed")
        former_song = Song.objects.create(title="Removed candidate")
        Vote.objects.bulk_create([
            Vote(gig=self.gig, member=self.member, song=self.songs[0], rating=0),
            Vote(gig=self.gig, member=self.other, song=self.songs[0], rating=4),
            Vote(gig=self.gig, member=self.member, song=self.songs[1], rating=3),
            Vote(gig=self.gig, member=removed, song=self.songs[1], rating=0),
            Vote(gig=self.gig, member=self.member, song=former_song, rating=4),
        ])
        self.gig.voting_cutoff = timezone.now() - timedelta(seconds=1)
        self.gig.save()
        url = reverse("gig_results", args=[self.gig.pk])
        response = self.client.get(url)
        rows = response.context["songs"]
        self.assertEqual([row["title"] for row in rows], ["Beta", "Alpha", "Gamma"])
        self.assertEqual([(row["average"], row["count"], row["has_zero"]) for row in rows], [
            (3.0, 1, False), (2.0, 2, True), (None, 0, False),
        ])
        self.assertContains(response, "No votes")
        self.assertNotContains(response, "Removed candidate")
        self.gig.eligible_members.add(removed)
        self.gig.candidate_songs.add(former_song)
        rows = self.client.get(url).context["songs"]
        self.assertEqual([row["title"] for row in rows], ["Removed candidate", "Alpha", "Beta", "Gamma"])
        beta = next(row for row in rows if row["title"] == "Beta")
        self.assertEqual((beta["average"], beta["count"], beta["has_zero"]), (1.5, 2, True))
        self.gig.eligible_members.remove(removed)
        self.assertEqual(self.client.get(url).context["songs"][1]["average"], 3.0)

    def test_results_load_every_candidate_for_search_in_rank_order(self):
        songs = [Song(title=f'Search "{index:03d}"') for index in range(105)]
        Song.objects.bulk_create(songs)
        songs = list(Song.objects.filter(title__startswith='Search "').order_by("title"))
        self.gig.candidate_songs.add(*songs)
        Vote.objects.create(gig=self.gig, member=self.member, song=songs[-1], rating=4)
        self.gig.voting_cutoff = timezone.now() - timedelta(seconds=1)
        self.gig.save()
        response = self.client.get(reverse("gig_results", args=[self.gig.pk]), {"q": "104"})
        self.assertEqual(len(response.context["songs"]), 108)
        self.assertEqual(response.context["songs"][0]["id"], songs[-1].pk)
        self.assertContains(response, 'class="results-song"', count=108)
        self.assertContains(response, 'data-title="Search &quot;104&quot;"')
        self.assertContains(response, 'id="results-query"')
        self.assertContains(response, "No matching songs.")

    def test_results_tie_breaks_by_population_deviation_then_title(self):
        third = get_user_model().objects.create_user(username="third")
        removed = get_user_model().objects.create_user(username="removed")
        self.gig.eligible_members.add(self.other, third)
        delta = Song.objects.create(title="delta")
        epsilon = Song.objects.create(title="Epsilon")
        unvoted = Song.objects.create(title="Unvoted")
        self.gig.candidate_songs.add(delta, epsilon, unvoted)
        rehearsal = Rehearsal.objects.create()
        folder = SourceFolder.objects.create(
            provider="drive", external_id="result-folder", root_id="root",
            name="Folder", year="2027", rehearsal=rehearsal,
        )
        track = TrackSource.objects.create(
            provider="drive", external_id="result-track", folder=folder,
            filename="track.mp3", mime_type="audio/mpeg", title="Gamma", normalized_title="gamma",
        )
        SongTrack.objects.create(song=self.songs[2], track=track, origin="manual")
        Vote.objects.bulk_create([
            Vote(gig=self.gig, member=self.member, song=self.songs[0], rating=1),
            Vote(gig=self.gig, member=self.other, song=self.songs[0], rating=3),
            Vote(gig=self.gig, member=self.member, song=self.songs[1], rating=2),
            Vote(gig=self.gig, member=self.member, song=self.songs[2], rating=0),
            Vote(gig=self.gig, member=self.other, song=self.songs[2], rating=4),
            Vote(gig=self.gig, member=self.member, song=delta, rating=2),
            Vote(gig=self.gig, member=self.other, song=delta, rating=2),
            Vote(gig=self.gig, member=removed, song=delta, rating=0),
            Vote(gig=self.gig, member=self.member, song=epsilon, rating=0),
            Vote(gig=self.gig, member=self.other, song=epsilon, rating=3),
            Vote(gig=self.gig, member=third, song=epsilon, rating=3),
        ])
        self.gig.voting_cutoff = timezone.now() - timedelta(seconds=1)
        self.gig.save()
        url = reverse("gig_results", args=[self.gig.pk])
        response = self.client.get(url)
        rows = response.context["songs"]
        self.assertEqual([row["title"] for row in rows], [
            "Beta", "delta", "Alpha", "Epsilon", "Gamma", "Unvoted",
        ])
        self.assertEqual([row["standard_deviation"] for row in rows[:3]], [0, 0, 1])
        self.assertAlmostEqual(rows[3]["standard_deviation"], 2 ** 0.5)
        self.assertEqual(rows[4]["standard_deviation"], 2)
        self.assertIsNone(rows[5]["standard_deviation"])
        self.assertContains(response, "Std. dev.")
        self.assertContains(response, "1.41")
        self.assertNotContains(response, "Rehearsals")
        self.assertEqual([row["id"] for row in rows], [row["id"] for row in self.client.get(url).context["songs"]])

    def test_results_sort_using_unrounded_standard_deviation(self):
        extra_members = [get_user_model()(username=f"voter-{i}") for i in range(10)]
        get_user_model().objects.bulk_create(extra_members)
        extra_members = list(get_user_model().objects.filter(username__startswith="voter-").order_by("username"))
        voters = [self.member, *extra_members]
        self.gig.eligible_members.add(*extra_members)
        lower_deviation = Song.objects.create(title="Zulu")
        self.gig.candidate_songs.set([self.songs[0], lower_deviation])
        Vote.objects.bulk_create([
            Vote(gig=self.gig, member=member, song=song, rating=rating)
            for song, ratings in (
                (self.songs[0], (0, 0, 1, 2, 3, 4, 4)),
                (lower_deviation, (0, 0, 0, 0, 2, 3, 3, 3, 3, 4, 4)),
            )
            for member, rating in zip(voters, ratings)
        ])
        self.gig.voting_cutoff = timezone.now() - timedelta(seconds=1)
        self.gig.save()
        response = self.client.get(reverse("gig_results", args=[self.gig.pk]))
        rows = response.context["songs"]
        self.assertEqual([row["title"] for row in rows], ["Zulu", "Alpha"])
        self.assertLess(rows[0]["standard_deviation"], rows[1]["standard_deviation"])
        self.assertContains(response, "1.60", count=2)

    def test_zero_average_is_ranked_above_unvoted_and_empty_results_are_clear(self):
        Vote.objects.create(gig=self.gig, member=self.member, song=self.songs[2], rating=0)
        self.gig.voting_cutoff = timezone.now() - timedelta(seconds=1)
        self.gig.save()
        url = reverse("gig_results", args=[self.gig.pk])
        response = self.client.get(url)
        self.assertEqual(response.context["songs"][0]["title"], "Gamma")
        self.assertEqual(response.context["songs"][0]["average"], 0)
        self.assertTrue(response.context["songs"][0]["has_zero"])
        self.assertContains(response, "0.00")
        self.assertContains(response, "No votes", count=2)
        self.gig.candidate_songs.clear()
        self.assertContains(self.client.get(url), "No candidate songs.")

    def test_no_cutoff_or_invalid_votes_are_not_saved(self):
        self.gig.voting_cutoff = None
        self.gig.save()
        self.assertContains(self.vote(self.songs[0], 0), "Your vote was not saved")
        self.gig.voting_cutoff = timezone.now() + timedelta(days=1)
        self.gig.save()
        for rating in ("", "-1", "5", "invalid"):
            with self.subTest(rating=rating):
                self.assertContains(self.vote(self.songs[0], rating), "Choose a rating")
        noncandidate = Song.objects.create(title="Not a candidate")
        self.assertEqual(self.vote(noncandidate, 1).status_code, 400)
        self.assertFalse(Vote.objects.exists())

    def test_access_is_limited_to_eligible_members_and_csrf(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.vote(self.songs[0], 1).status_code, 404)
        self.assertEqual(self.review(1).status_code, 404)
        self.client.force_login(self.organizer)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.gig.eligible_members.add(self.organizer)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.client.logout()
        self.assertRedirects(self.client.get(self.url), f"{reverse('login')}?next={self.url}")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.member)
        self.assertEqual(client.post(self.url, {"song_id": self.songs[0].pk, "rating": 1}).status_code, 403)
        self.assertEqual(client.post(reverse("gig_bulk_review", args=[self.gig.pk]), {"rating": 1}).status_code, 403)

    def test_vote_rechecks_eligibility_after_initial_lookup(self):
        lookup = voting_views._eligible_gig

        def remove_before_lock(pk, user, lock=False):
            if lock:
                self.gig.eligible_members.remove(self.member)
            return lookup(pk, user, lock=lock)

        with patch("gigs.voting_views._eligible_gig", side_effect=remove_before_lock):
            self.assertEqual(self.vote(self.songs[0], 1).status_code, 404)
        self.assertFalse(Vote.objects.exists())

    def test_organizer_sets_and_extends_cutoff_in_gig_timezone(self):
        self.client.force_login(self.organizer)
        url = reverse("gig_edit", args=[self.gig.pk])
        data = {
            "name": self.gig.name, "voting_timezone": "America/Los_Angeles",
            "voting_cutoff": "2032-06-30T12:30", "eligible_members": [self.member.pk],
        }
        self.assertRedirects(self.client.post(url, data), url)
        self.gig.refresh_from_db()
        self.assertEqual(self.gig.voting_cutoff, datetime(2032, 6, 30, 19, 30, tzinfo=datetime_timezone.utc))
        data["voting_cutoff"] = "2032-07-01T12:30"
        self.assertRedirects(self.client.post(url, data), url)
        self.gig.refresh_from_db()
        self.assertEqual(self.gig.voting_cutoff, datetime(2032, 7, 1, 19, 30, tzinfo=datetime_timezone.utc))
        self.assertTrue(self.gig.eligible_members.filter(pk=self.member.pk).exists())

    def test_bulk_confirmation_applies_only_to_unvoted_and_cancel_does_nothing(self):
        self.vote(self.songs[0], 4)
        response = self.review(0)
        self.assertContains(response, "Confirm 2 votes")
        self.assertEqual(Vote.objects.count(), 1)
        token = response.context["token"]
        response = self.confirm(token)
        self.assertRedirects(response, self.url)
        self.assertEqual(Vote.objects.get(song=self.songs[0]).rating, 4)
        self.assertCountEqual(
            Vote.objects.exclude(song=self.songs[0]).values_list("rating", flat=True), [0, 0]
        )
        self.assertContains(self.client.get(self.url), "3 of 3 rated; 0 remaining")
        self.confirm(token)
        self.assertEqual(Vote.objects.count(), 3)

    def test_bulk_review_lists_all_and_only_my_unvoted_candidates(self):
        self.vote(self.songs[0], 0)
        Vote.objects.create(gig=self.gig, member=self.other, song=self.songs[1], rating=3)
        self.songs[2].title = "Gamma & Delta"
        self.songs[2].save()
        Song.objects.create(title="Not a candidate")

        response = self.client.post(
            reverse("gig_bulk_review", args=[self.gig.pk]),
            {"rating": 2, "q": "Beta"},
        )
        self.assertContains(response, "<li>Beta</li>")
        self.assertContains(response, "<li>Gamma &amp; Delta</li>")
        self.assertNotContains(response, "<li>Alpha</li>")
        self.assertNotContains(response, "<li>Not a candidate</li>")
        self.assertContains(response, "Confirm 2 votes")
        self.confirm(response.context["token"])
        self.assertEqual(
            set(Vote.objects.filter(gig=self.gig, member=self.member).values_list("song_id", flat=True)),
            {song.pk for song in self.songs},
        )

    def test_bulk_can_apply_each_rating(self):
        for rating in range(5):
            with self.subTest(rating=rating):
                Vote.objects.all().delete()
                token = self.review(rating).context["token"]
                self.confirm(token)
                self.assertEqual(Vote.objects.filter(rating=rating).count(), 3)

    def test_bulk_database_failure_reports_no_success(self):
        token = self.review(2).context["token"]
        with patch("gigs.voting_views.Vote.objects.bulk_create", side_effect=OperationalError("synthetic")):
            response = self.confirm(token)
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url), "Could not save the bulk votes")
        self.assertFalse(Vote.objects.exists())

    def test_bulk_confirmation_rechecks_set_cutoff_and_user(self):
        response = self.review(2)
        token = response.context["token"]
        self.vote(self.songs[0], 3)
        response = self.confirm(token)
        self.assertRedirects(response, self.url)
        self.assertEqual(Vote.objects.count(), 1)
        token = self.review(1).context["token"]
        new_song = Song.objects.create(title="New")
        self.gig.candidate_songs.add(new_song)
        self.confirm(token)
        self.assertEqual(Vote.objects.count(), 1)
        token = self.review(1).context["token"]
        self.gig.voting_cutoff = timezone.now() - timedelta(seconds=1)
        self.gig.save()
        self.confirm(token)
        self.assertEqual(Vote.objects.count(), 1)
        self.gig.voting_cutoff = timezone.now() + timedelta(days=1)
        self.gig.save()
        self.gig.eligible_members.add(self.other)
        self.client.force_login(self.other)
        self.assertEqual(self.confirm(token).status_code, 400)
        self.assertEqual(self.confirm("invalid").status_code, 400)

    def test_readded_candidates_and_members_retain_votes(self):
        self.vote(self.songs[0], 0)
        self.gig.candidate_songs.remove(self.songs[0])
        self.assertContains(self.client.get(self.url), "0 of 2 rated; 2 remaining")
        self.gig.candidate_songs.add(self.songs[0])
        self.assertContains(self.client.get(self.url), "1 of 3 rated; 2 remaining")
        self.gig.eligible_members.remove(self.member)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.gig.eligible_members.add(self.member)
        self.assertContains(self.client.get(self.url), "1 of 3 rated; 2 remaining")

    def test_lock_requires_completion_and_explicit_confirmation(self):
        url = reverse("gig_lock_ballot", args=[self.gig.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.post(url)
        self.assertFalse(BallotLock.objects.exists())
        token = self.review(2).context["token"]
        for song in self.songs:
            self.vote(song, 3)
        response = self.client.get(url)
        self.assertContains(response, "Confirm lock")
        self.assertFalse(BallotLock.objects.exists())
        self.client.post(url)
        self.assertTrue(BallotLock.objects.filter(gig=self.gig, member=self.member).exists())
        self.assertEqual(self.vote_async(self.songs[0], 0).status_code, 409)
        self.assertEqual(Vote.objects.get(song=self.songs[0]).rating, 3)
        self.assertEqual(self.review(1).status_code, 302)
        added = Song.objects.create(title="Later")
        self.gig.candidate_songs.add(added)
        self.assertEqual(self.vote_async(added, 1).status_code, 409)
        self.assertRedirects(self.confirm(token), self.url, fetch_redirect_response=False)
        self.assertFalse(Vote.objects.filter(song=added).exists())
        self.assertContains(self.client.get(self.url), "Your ballot is locked. No votes were saved.")
        self.gig.eligible_members.remove(self.member)
        self.gig.eligible_members.add(self.member)
        self.assertTrue(BallotLock.objects.filter(gig=self.gig, member=self.member).exists())
        self.client.force_login(self.organizer)
        self.client.post(reverse("gig_unlock_ballot", args=[self.gig.pk, self.member.pk]))
        self.client.force_login(self.member)
        self.assertEqual(self.vote_async(added, 1).status_code, 200)

    def test_lock_rechecks_candidates_after_confirmation(self):
        for song in self.songs:
            self.vote(song, 2)
        url = reverse("gig_lock_ballot", args=[self.gig.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.gig.candidate_songs.add(Song.objects.create(title="Later"))
        self.client.post(url)
        self.assertFalse(BallotLock.objects.exists())

    def test_locked_ballot_rejects_still_matching_bulk_confirmation(self):
        self.vote(self.songs[0], 2)
        self.vote(self.songs[1], 2)
        token = self.review(4).context["token"]
        self.gig.candidate_songs.remove(self.songs[2])
        self.client.post(reverse("gig_lock_ballot", args=[self.gig.pk]))
        self.gig.candidate_songs.add(self.songs[2])
        self.assertRedirects(self.confirm(token), self.url, fetch_redirect_response=False)
        self.assertFalse(Vote.objects.filter(gig=self.gig, member=self.member, song=self.songs[2]).exists())
        self.assertContains(self.client.get(self.url), "Your ballot is locked. No votes were saved.")

    def test_completed_ballot_can_be_locked_after_cutoff(self):
        for song in self.songs:
            self.vote(song, 2)
        self.gig.voting_cutoff = timezone.now() - timedelta(seconds=1)
        self.gig.save()
        url = reverse("gig_lock_ballot", args=[self.gig.pk])
        self.assertContains(self.client.get(url), "Confirm lock")
        self.client.post(url)
        self.assertTrue(BallotLock.objects.filter(gig=self.gig, member=self.member).exists())
        self.assertEqual(self.vote_async(self.songs[0], 4).status_code, 409)

    def test_empty_ballot_cannot_be_locked_and_lock_requires_csrf(self):
        self.gig.candidate_songs.clear()
        url = reverse("gig_lock_ballot", args=[self.gig.pk])
        self.client.post(url)
        self.assertFalse(BallotLock.objects.exists())
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.member)
        self.assertEqual(csrf.post(url).status_code, 403)

    def test_only_organizer_can_unlock_and_cutoff_still_applies(self):
        for song in self.songs:
            self.vote(song, 2)
        self.client.post(reverse("gig_lock_ballot", args=[self.gig.pk]))
        url = reverse("gig_unlock_ballot", args=[self.gig.pk, self.member.pk])
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.post(url).status_code, 302)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.organizer)
        self.assertEqual(csrf.post(url).status_code, 403)
        self.client.force_login(self.organizer)
        self.assertEqual(self.client.get(url).status_code, 405)
        status = self.client.get(reverse("gig_voting_status", args=[self.gig.pk]))
        self.assertContains(status, "Unlock ballot")
        self.assertRedirects(self.client.post(url), reverse("gig_voting_status", args=[self.gig.pk]))
        self.assertFalse(BallotLock.objects.exists())
        self.client.force_login(self.member)
        self.assertEqual(self.vote_async(self.songs[0], 4).status_code, 200)
        self.client.post(reverse("gig_lock_ballot", args=[self.gig.pk]))
        self.gig.voting_cutoff = timezone.now() - timedelta(seconds=1)
        self.gig.save()
        self.client.force_login(self.organizer)
        self.client.post(url)
        self.client.force_login(self.member)
        self.assertEqual(self.vote_async(self.songs[0], 1).status_code, 409)
        self.assertEqual(Vote.objects.get(song=self.songs[0]).rating, 4)

    def test_search_applies_to_saved_and_unvoted_candidates(self):
        Song.objects.bulk_create([Song(title=f"Extra {number:02d}") for number in range(25)])
        self.gig.candidate_songs.add(*Song.objects.filter(title__startswith="Extra"))
        self.vote(self.songs[0], 2)
        self.vote(Song.objects.get(title="Extra 00"), 0)
        response = self.client.get(self.url, {"q": "alpha"})
        self.assertContains(response, "Alpha")
        self.assertContains(response, "1 matching candidates")
        response = self.client.get(self.url, {"q": "extra", "page": 2})
        self.assertEqual(len(response.context["songs"]), 25)
        self.assertContains(response, 'data-state="saved"', count=1)
        self.assertContains(response, 'data-state="unvoted"', count=24)
        self.assertContains(response, "2 of 28 rated; 26 remaining")

    def test_ballot_prioritizes_unvoted_by_distinct_rehearsals(self):
        rehearsals = [Rehearsal.objects.create() for _ in range(2)]
        for index, rehearsal in enumerate((rehearsals[0], rehearsals[0], rehearsals[1])):
            folder = SourceFolder.objects.create(
                provider="drive", external_id=f"folder-{index}", root_id="root",
                name=f"Folder {index}", year="2027", rehearsal=rehearsal,
            )
            track = TrackSource.objects.create(
                provider="drive", external_id=f"track-{index}", folder=folder,
                filename="track.mp3", mime_type="audio/mpeg", title="Beta", normalized_title="beta",
            )
            SongTrack.objects.create(song=self.songs[1], track=track, origin="manual")
        rows = list(self.client.get(self.url).context["songs"])
        self.assertEqual([row["title"] for row in rows], ["Beta", "Alpha", "Gamma"])
        self.assertEqual(rows[0]["rehearsals"], 2)
        self.vote(self.songs[1], 3)
        rows = list(self.client.get(self.url).context["songs"])
        self.assertEqual([row["title"] for row in rows], ["Alpha", "Gamma", "Beta"])
        self.assertEqual(rows[-1]["rehearsals"], 2)
        self.gig.candidate_songs.remove(self.songs[1])
        self.gig.candidate_songs.add(self.songs[1])
        self.assertContains(self.client.get(self.url), "1 of 3 rated")

    def test_organizer_sees_progress_but_not_individual_votes(self):
        self.vote(self.songs[0], 4)
        url = reverse("gig_voting_status", args=[self.gig.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.organizer)
        response = self.client.get(url)
        self.assertContains(response, "member")
        self.assertContains(response, "1 of 3")
        self.assertContains(response, "In progress")
        self.assertNotContains(response, "Strongly for")
        self.gig.candidate_songs.remove(self.songs[0])
        self.assertContains(self.client.get(url), "0 of 2")

    def test_vote_database_constraints(self):
        Vote.objects.create(gig=self.gig, member=self.member, song=self.songs[0], rating=0)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Vote.objects.create(gig=self.gig, member=self.member, song=self.songs[0], rating=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Vote.objects.create(gig=self.gig, member=self.member, song=self.songs[1], rating=5)
        BallotLock.objects.create(gig=self.gig, member=self.member)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BallotLock.objects.create(gig=self.gig, member=self.member)


class VotingCutoffFormTests(TestCase):
    def form(self, value, zone="America/Los_Angeles"):
        return GigForm({"name": "Gig", "voting_timezone": zone, "voting_cutoff": value})

    def test_cutoff_converts_selected_timezone_and_round_trips(self):
        form = self.form("2027-06-30T12:30")
        self.assertTrue(form.is_valid(), form.errors)
        gig = form.save()
        self.assertEqual(gig.voting_cutoff, datetime(2027, 6, 30, 19, 30, tzinfo=datetime_timezone.utc))
        self.assertEqual(GigForm(instance=gig).initial["voting_cutoff"], "2027-06-30T12:30")

    def test_invalid_ambiguous_and_nonexistent_cutoffs_are_rejected(self):
        for value in ("invalid", "2027-03-14T02:30", "2027-11-07T01:30", "2027-01-01T10:00+00:00"):
            with self.subTest(value=value):
                self.assertIn("voting_cutoff", self.form(value).errors)
        self.assertIn("voting_timezone", self.form("2027-01-01T10:00", "Invalid/Zone").errors)
