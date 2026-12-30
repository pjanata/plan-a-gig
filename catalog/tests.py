from unittest.mock import patch
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from catalog.forms import ReviewForm
from catalog.importing import ImportProblem, apply_batch, normalize, parse_filename, stage_discovery, suggestions
from catalog.corrections import bulk_sources, delete_song
from catalog.models import ImportBatch, ImportFolder, ImportGroup, Rehearsal, ReviewEvent, Song, SongAlias, SongTrack, SourceFolder, TrackSource
from drive.models import DiscoveryJob
from gigs.forms import GigSongForm
from gigs.models import Gig, Vote


def snapshot(files, folder_id="session", folder_name="2023-01-02", session_date="2023-01-02"):
    return {
        "root": {"id": "root", "name": "Synthetic root"},
        "years": [{"id": "year", "name": "2023", "sessions": [{
            "id": folder_id, "name": folder_name, "date": session_date, "date_issue": None,
            "files": files, "subfolders": [{"id": "nested", "name": "Nested", "mimeType": "application/vnd.google-apps.folder"}],
        }]}],
    }


def audio(file_id, name):
    return {"id": file_id, "name": name, "mimeType": "audio/mpeg"}


class FilenameTests(SimpleTestCase):
    def test_extracts_only_unambiguous_order_without_stripping_trailing_digits(self):
        self.assertEqual(parse_filename("01 Box Of Rain1.mp3"), ("Box Of Rain1", "01", 1, ""))
        self.assertEqual(parse_filename("121liveforever.mp3"), ("121liveforever", "121", None, "ambiguous leading number"))
        self.assertEqual(parse_filename("untitled.mp3"), ("untitled", "", None, ""))
        self.assertEqual(normalize("  Ｓong   TITLE "), "song title")

    def test_suggestions_preserve_fuzzy_and_token_score_floors(self):
        songs = [SimpleNamespace(pk=index, title=title) for index, title in enumerate((
            "Midnight completely unrelated title",
            "Midnight rider and an extremely long ending",
            "Unrelated",
        ), 1)]
        aliases = [SimpleNamespace(song=song, song_id=song.pk, title=song.title) for song in songs]
        result = suggestions("Midnight Rider", aliases)
        self.assertEqual([(item["song"].pk, item["score"]) for item in result], [(2, 75), (1, 70)])
        self.assertEqual([item["reason"] for item in result], [
            "shared words: midnight, rider", "shared words: midnight",
        ])


class ImportWorkflowTests(TestCase):
    def setUp(self):
        self.organizer = get_user_model().objects.create_user("organizer")
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.other = get_user_model().objects.create_user("other")
        self.other.groups.add(Group.objects.get(name="Organizers"))
        self.member = get_user_model().objects.create_user("member")
        self.client.force_login(self.organizer)

    def job(self, files, **kwargs):
        return DiscoveryJob.objects.create(
            owner=self.organizer, folder_id="root", status=DiscoveryJob.Status.SUCCEEDED,
            result=snapshot(files, **kwargs),
        )

    def decide(self, group, action="create", title="Song", songs=()):
        group.action = action
        group.new_title = title
        group.targets = [song.pk for song in songs]
        group.save()

    def test_only_one_draft_per_discovery_but_multiple_applied_batches(self):
        job = self.job([audio("1", "Song.mp3")])
        ImportBatch.objects.create(discovery=job, owner=self.organizer)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ImportBatch.objects.create(discovery=job, owner=self.organizer)
        for _ in range(2):
            ImportBatch.objects.create(discovery=job, owner=self.organizer, status=ImportBatch.Status.APPLIED)

    def test_draft_uniqueness_tracks_status_changes(self):
        job = self.job([audio("1", "Song.mp3")])
        first = ImportBatch.objects.create(discovery=job, owner=self.organizer)
        first.status = ImportBatch.Status.APPLIED
        first.save(update_fields=["status"])
        ImportBatch.objects.create(discovery=job, owner=self.organizer)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ImportBatch.objects.filter(pk=first.pk).update(status=ImportBatch.Status.DRAFT)
        ImportBatch.objects.create(discovery=self.job([]), owner=self.organizer)

    def test_source_ids_are_case_sensitive(self):
        job = self.job([audio("Track-A", "First.mp3"), audio("track-a", "Second.mp3")])
        batch = stage_discovery(job.pk, self.organizer)
        self.assertEqual(batch.tracks.count(), 2)
        self.assertNotEqual(batch.tracks.get(external_id="Track-A"), batch.tracks.get(external_id="track-a"))
        for group in batch.groups.all():
            self.decide(group, title=group.title)
        apply_batch(batch.pk, self.organizer)
        self.assertNotEqual(
            TrackSource.objects.get(external_id="Track-A"), TrackSource.objects.get(external_id="track-a")
        )
        folder = SourceFolder.objects.get(external_id="session")
        for external_id in ("Folder-A", "folder-a"):
            SourceFolder.objects.create(
                provider="google_drive", external_id=external_id, root_id="root",
                name="Folder", year="2023", rehearsal=folder.rehearsal,
            )
            ImportFolder.objects.create(batch=batch, external_id=external_id, name="Folder", year="2023")
        self.assertNotEqual(
            SourceFolder.objects.get(external_id="Folder-A"), SourceFolder.objects.get(external_id="folder-a")
        )
        self.assertNotEqual(batch.folders.get(external_id="Folder-A"), batch.folders.get(external_id="folder-a"))

    def test_discovery_authorization_flags_and_audio_staging(self):
        job = self.job([audio("1", "01 Song.mp3"), {"id": "text", "name": "notes.txt", "mimeType": "text/plain"}])
        detail = reverse("discovery_detail", args=[job.pk])
        self.assertContains(self.client.get(detail), "Non-audio or unknown type: notes.txt")
        self.assertContains(self.client.get(detail), "Nested folder:")
        stage_url = reverse("import_stage", args=[job.pk])
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(stage_url).status_code, 404)
        self.client.force_login(self.member)
        self.assertEqual(self.client.post(stage_url).status_code, 403)
        self.client.force_login(self.organizer)
        response = self.client.post(stage_url)
        batch = ImportBatch.objects.get()
        self.assertRedirects(response, reverse("import_detail", args=[batch.pk]))
        self.assertEqual(batch.tracks.count(), 1)
        self.assertEqual(stage_discovery(job.pk, self.organizer).pk, batch.pk)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("import_detail", args=[batch.pk])).status_code, 404)
        job.status = DiscoveryJob.Status.FAILED
        job.save()
        with self.assertRaises(ImportProblem):
            stage_discovery(job.pk, self.organizer)

    def test_review_create_apply_idempotent_detach_and_reimport(self):
        job = self.job([audio("1", "01 Song.mp3"), audio("2", "01 Song.mp3")])
        batch = stage_discovery(job.pk, self.organizer)
        group = batch.groups.get()
        self.assertEqual(set(batch.tracks.values_list("order_issue", flat=True)), {"repeated track number"})
        with self.assertRaises(ImportProblem):
            apply_batch(batch.pk, self.organizer)
        self.assertFalse(TrackSource.objects.exists())
        response = self.client.post(reverse("review_group", args=[batch.pk, group.pk]), {"action": "create", "new_title": "Song"})
        self.assertEqual(response.status_code, 302)
        preview = self.client.get(reverse("import_detail", args=[batch.pk]))
        self.assertContains(preview, "Create song")
        apply_batch(batch.pk, self.organizer)
        apply_batch(batch.pk, self.organizer)
        song = Song.objects.get()
        self.assertEqual(song.sources.count(), 2)
        self.assertEqual(song.sources.values("folder__rehearsal_id").distinct().count(), 1)
        source = TrackSource.objects.get(external_id="1")
        self.client.post(reverse("song_detach", args=[song.pk, source.pk]))
        self.assertFalse(source.song_tracks.exists())
        self.assertTrue(ReviewEvent.objects.filter(track=source, action="detach").exists())
        second = self.job([audio("1", "02 Song renamed.mp3")])
        second_batch = stage_discovery(second.pk, self.organizer)
        self.assertEqual(second_batch.groups.get().action, ImportGroup.Action.KEEP)
        apply_batch(second_batch.pk, self.organizer)
        source.refresh_from_db()
        self.assertEqual(source.filename, "02 Song renamed.mp3")
        event = ReviewEvent.objects.get(track=source, action="source_updated")
        self.assertEqual(event.details["before"]["filename"], "01 Song.mp3")
        self.assertEqual(event.details["after"]["filename"], "02 Song renamed.mp3")
        self.assertFalse(source.song_tracks.exists())
        self.assertTrue(TrackSource.objects.get(external_id="2").missing)
        self.assertContains(self.client.get(reverse("orphan_list")), "Song renamed")
        self.client.post(reverse("orphan_attach", args=[source.pk]), {"song": song.pk})
        self.assertTrue(source.song_tracks.filter(song=song).exists())
        self.client.post(reverse("song_detail", args=[song.pk]), {"title": "New title"})
        song.refresh_from_db()
        self.assertEqual(song.title, "New title")

    def test_alias_collision_and_reviewed_medley(self):
        one = Song.objects.create(title="One")
        two = Song.objects.create(title="Two")
        SongAlias.objects.create(song=one, title="Shared", normalized_title="shared")
        SongAlias.objects.create(song=two, title="Shared", normalized_title="shared")
        SongAlias.objects.create(song=one, title="Unique", normalized_title="unique")
        job = self.job([audio("1", "01 Shared.mp3"), audio("2", "02 Unique.mp3"), audio("3", "03 One -> Two.mp3")])
        batch = stage_discovery(job.pk, self.organizer)
        shared = batch.groups.get(title="Shared")
        unique = batch.groups.get(title="Unique")
        medley = batch.groups.get(likely_medley=True)
        self.assertEqual(shared.action, ImportGroup.Action.UNREVIEWED)
        self.assertEqual(unique.action, ImportGroup.Action.AUTO)
        self.decide(shared, action="defer")
        self.client.post(reverse("review_group", args=[batch.pk, medley.pk]), {"action": "link", "song1": two.pk, "song2": one.pk})
        apply_batch(batch.pk, self.organizer)
        source = TrackSource.objects.get(external_id="3")
        self.assertEqual(list(source.song_tracks.order_by("position").values_list("song_id", flat=True)), [two.pk, one.pk])
        self.client.post(reverse("song_detach", args=[one.pk, source.pk]))
        self.assertEqual(list(source.song_tracks.values_list("song_id", flat=True)), [two.pk])
        self.assertEqual(TrackSource.objects.get(external_id="2").songs.get(), one)
        self.assertFalse(TrackSource.objects.filter(external_id="1").exists())

    def test_group_can_be_split_and_suggestions_do_not_auto_match(self):
        song = Song.objects.create(title="Friend of the Devil")
        alias = SongAlias.objects.create(song=song, title=song.title, normalized_title=normalize(song.title))
        job = self.job([audio("1", "01 freinddevil.mp3"), audio("2", "02 freinddevil.mp3")])
        batch = stage_discovery(job.pk, self.organizer)
        group = batch.groups.get()
        self.assertEqual(group.action, ImportGroup.Action.UNREVIEWED)
        self.assertEqual(suggestions("freinddevil", [alias])[0]["song"], song)
        track = group.tracks.first()
        self.client.post(reverse("split_track", args=[batch.pk, track.pk]))
        self.assertEqual(batch.groups.count(), 2)
        self.assertEqual(batch.groups.get(pk=group.pk).tracks.count(), 1)

    def test_deferred_filter_survives_review_and_split_navigation(self):
        batch = stage_discovery(self.job([audio("1", "01 Mystery.mp3"), audio("2", "02 Mystery.mp3")]).pk, self.organizer)
        group = batch.groups.get()
        self.decide(group, action="defer")
        preview = self.client.get(reverse("import_detail", args=[batch.pk]) + "?deferred=1&page=2")
        self.assertContains(preview, f"{reverse('review_group', args=[batch.pk, group.pk])}?page=1&amp;deferred=1")
        review_url = reverse("review_group", args=[batch.pk, group.pk]) + "?page=1&deferred=1"
        response = self.client.post(review_url, {"action": "create", "new_title": "Mystery"})
        self.assertRedirects(response, reverse("import_detail", args=[batch.pk]) + "?page=1&deferred=1")
        self.decide(group, action="defer")
        response = self.client.post(reverse("split_track", args=[batch.pk, group.tracks.first().pk]) + "?page=1&deferred=1")
        self.assertIn("?page=1&deferred=1", response["Location"])
        response = self.client.post(response["Location"], {"action": "defer"})
        self.assertRedirects(response, reverse("import_detail", args=[batch.pk]) + "?page=1&deferred=1")

    def test_deferred_review_returns_to_selected_page(self):
        batch = stage_discovery(self.job([audio(str(i), f"Song {i:02d}.mp3") for i in range(41)]).pk, self.organizer)
        batch.groups.update(action=ImportGroup.Action.DEFER)
        preview = self.client.get(reverse("import_detail", args=[batch.pk]) + "?page=2&deferred=1")
        group = preview.context["page"].object_list[0]
        review_url = reverse("review_group", args=[batch.pk, group.pk]) + "?page=2&deferred=1"
        self.assertContains(preview, review_url.replace("&", "&amp;"))
        self.assertContains(self.client.get(review_url), 'action="' + review_url.replace("&", "&amp;") + '"')
        response = self.client.post(review_url, {"action": "defer"})
        self.assertRedirects(response, reverse("import_detail", args=[batch.pk]) + "?page=2&deferred=1")

    def test_reimport_preview_groups_sources_with_same_approved_decision(self):
        job = self.job([audio("1", "01 Song.mp3"), audio("2", "02 Song.mp3")])
        first = stage_discovery(job.pk, self.organizer)
        self.decide(first.groups.get())
        apply_batch(first.pk, self.organizer)
        draft = stage_discovery(job.pk, self.organizer)
        preview = self.client.get(reverse("import_detail", args=[draft.pk]))
        groups = list(preview.context["page"])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].track_count, 2)
        review = self.client.get(reverse("review_group", args=[draft.pk, groups[0].pk]))
        self.assertContains(review, "01 Song.mp3")
        self.assertContains(review, "02 Song.mp3")
        self.assertNotContains(review, "Review separately")

    def test_reimport_preview_keeps_different_or_detached_decisions_separate(self):
        job = self.job([audio("1", "01 Song.mp3"), audio("2", "02 Song.mp3"), audio("3", "03 Song.mp3")])
        first = stage_discovery(job.pk, self.organizer)
        track = first.tracks.get(external_id="3")
        self.client.post(reverse("split_track", args=[first.pk, track.pk]))
        original = first.tracks.get(external_id="1").group
        other = first.tracks.get(external_id="3").group
        self.decide(original, title="First song")
        self.decide(other, title="Different song")
        apply_batch(first.pk, self.organizer)
        source = TrackSource.objects.get(external_id="2")
        self.client.post(reverse("song_detach", args=[Song.objects.get(title="First song").pk, source.pk]))
        draft = stage_discovery(job.pk, self.organizer)
        preview = self.client.get(reverse("import_detail", args=[draft.pk]))
        self.assertEqual(len(list(preview.context["page"])), 3)
        apply_batch(draft.pk, self.organizer)
        self.assertFalse(source.songs.exists())
        self.assertEqual(TrackSource.objects.get(external_id="3").songs.get().title, "Different song")

    def test_reimport_preview_preserves_deliberate_split_with_same_song(self):
        job = self.job([audio("1", "01 Song.mp3"), audio("2", "02 Song.mp3")])
        first = stage_discovery(job.pk, self.organizer)
        self.client.post(reverse("split_track", args=[first.pk, first.tracks.get(external_id="2").pk]))
        song = Song.objects.create(title="Song")
        for group in first.groups.all():
            self.decide(group, action="link", songs=[song])
        apply_batch(first.pk, self.organizer)
        draft = stage_discovery(job.pk, self.organizer)
        preview = self.client.get(reverse("import_detail", args=[draft.pk]))
        self.assertEqual(len(preview.context["page"].object_list), 2)

    def test_changed_alias_and_database_error_roll_back_all_changes(self):
        song = Song.objects.create(title="One")
        alias = SongAlias.objects.create(song=song, title="Unique", normalized_title="unique")
        job = self.job([audio("1", "01 Unique.mp3")])
        batch = stage_discovery(job.pk, self.organizer)
        alias.delete()
        with self.assertRaises(ImportProblem):
            apply_batch(batch.pk, self.organizer)
        self.assertFalse(TrackSource.objects.exists())
        group = batch.groups.get()
        self.decide(group, action="create")
        with patch("catalog.importing.SongTrack.objects.create", side_effect=RuntimeError("test")):
            with self.assertRaises(RuntimeError):
                apply_batch(batch.pk, self.organizer)
        self.assertFalse(TrackSource.objects.exists())
        self.assertEqual(Song.objects.count(), 1)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.DRAFT)

    def test_bulk_defer_preserves_other_decisions_and_keeps_deferred_for_review(self):
        song = Song.objects.create(title="Known")
        SongAlias.objects.create(song=song, title="Known", normalized_title="known")
        batch = stage_discovery(self.job([audio("1", "01 Known.mp3"), audio("2", "02 Mystery.mp3")]).pk, self.organizer)
        response = self.client.post(reverse("defer_unreviewed", args=[batch.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(batch.groups.get(title="Known").action, ImportGroup.Action.AUTO)
        self.assertEqual(batch.groups.get(title="Mystery").action, ImportGroup.Action.DEFER)
        self.assertTrue(ReviewEvent.objects.filter(batch=batch, action="defer_unreviewed").exists())
        apply_batch(batch.pk, self.organizer)
        self.assertEqual(TrackSource.objects.get(external_id="1").songs.get(), song)
        self.assertFalse(TrackSource.objects.filter(external_id="2").exists())
        self.assertContains(self.client.get(reverse("import_detail", args=[batch.pk])), "Continue reviewing deferred groups")
        SongAlias.objects.create(song=song, title="Mystery", normalized_title="mystery")
        next_batch = stage_discovery(batch.discovery_id, self.organizer)
        deferred = next_batch.groups.get(title="Mystery")
        self.assertEqual(deferred.action, ImportGroup.Action.DEFER)
        self.assertContains(self.client.get(reverse("review_group", args=[next_batch.pk, deferred.pk])), "Save decision")

    def test_restore_legacy_deferred_sources_in_existing_draft(self):
        job = self.job([audio("1", "01 Mystery.mp3"), audio("2", "02 Mystery.mp3")])
        first = stage_discovery(job.pk, self.organizer)
        self.decide(first.groups.get(), action="defer")
        apply_batch(first.pk, self.organizer)
        folder = SourceFolder.objects.get(external_id="session")
        for item in job.result["years"][0]["sessions"][0]["files"]:
            TrackSource.objects.create(provider="google_drive", external_id=item["id"], folder=folder,
                                       filename=item["name"], mime_type=item["mimeType"], title="Mystery", normalized_title="mystery")
        with patch("catalog.importing.restore_deferred"):
            draft = stage_discovery(job.pk, self.organizer)
        self.assertEqual(draft.groups.filter(action=ImportGroup.Action.KEEP).count(), 2)
        self.assertContains(self.client.get(reverse("import_detail", args=[draft.pk])), "Restore previously deferred groups")
        response = self.client.post(reverse("restore_review", args=[draft.pk]))
        self.assertEqual(response.status_code, 302)
        group = draft.groups.get(title="Mystery")
        self.assertEqual(group.action, ImportGroup.Action.DEFER)
        self.assertEqual(group.tracks.count(), 2)
        self.assertContains(self.client.get(reverse("review_group", args=[draft.pk, group.pk])), "Save decision")
        self.client.post(reverse("review_group", args=[draft.pk, group.pk]), {"action": "create", "new_title": "Mystery"})
        self.client.post(reverse("restore_review", args=[draft.pk]))
        group.refresh_from_db()
        self.assertEqual(group.action, ImportGroup.Action.CREATE)
        apply_batch(draft.pk, self.organizer)
        self.assertEqual(Song.objects.get(title="Mystery").sources.count(), 2)

    def test_restore_does_not_override_explicitly_detached_source(self):
        job = self.job([audio("1", "01 Mystery.mp3"), audio("2", "02 Mystery.mp3")])
        first = stage_discovery(job.pk, self.organizer)
        self.decide(first.groups.get(), action="defer")
        apply_batch(first.pk, self.organizer)
        folder = SourceFolder.objects.get(external_id="session")
        for item in job.result["years"][0]["sessions"][0]["files"]:
            TrackSource.objects.create(provider="google_drive", external_id=item["id"], folder=folder,
                                       filename=item["name"], mime_type=item["mimeType"], title="Mystery", normalized_title="mystery")
        source = TrackSource.objects.get(external_id="1")
        song = Song.objects.create(title="Previously chosen")
        SongTrack.objects.create(song=song, track=source, origin="manual")
        self.client.post(reverse("song_detach", args=[song.pk, source.pk]))
        draft = stage_discovery(job.pk, self.organizer)
        self.assertEqual(draft.tracks.get(external_id="1").group.action, ImportGroup.Action.KEEP)
        deferred = draft.tracks.get(external_id="2").group
        self.decide(deferred)
        apply_batch(draft.pk, self.organizer)
        self.assertFalse(source.songs.exists())
        self.assertEqual(TrackSource.objects.get(external_id="2").songs.get().title, "Song")

    def test_restored_source_changed_before_commit_does_not_get_an_extra_link(self):
        job = self.job([audio("1", "01 Mystery.mp3")])
        first = stage_discovery(job.pk, self.organizer)
        self.decide(first.groups.get(), action="defer")
        apply_batch(first.pk, self.organizer)
        source = TrackSource.objects.create(
            provider="google_drive", external_id="1", folder=SourceFolder.objects.get(external_id="session"),
            filename="01 Mystery.mp3", mime_type="audio/mpeg", title="Mystery", normalized_title="mystery",
        )
        draft = stage_discovery(job.pk, self.organizer)
        self.decide(draft.groups.get())
        chosen = Song.objects.create(title="Someone else's choice")
        self.client.post(reverse("orphan_attach", args=[source.pk]), {"song": chosen.pk})
        with self.assertRaises(ImportProblem):
            apply_batch(draft.pk, self.organizer)
        self.assertEqual(list(source.songs.all()), [chosen])
        self.assertFalse(Song.objects.filter(title="Song").exists())

    def test_reimport_moves_source_without_losing_link_and_flags_duplicate_dates(self):
        first = self.job([audio("1", "01 Song.mp3")])
        initial = stage_discovery(first.pk, self.organizer)
        self.decide(initial.groups.get())
        apply_batch(initial.pk, self.organizer)
        job = self.job([audio("1", "02 Song.mp3")], folder_id="new-session")
        job.result["years"][0]["sessions"].append({
            "id": "duplicate", "name": "also 2023-01-02", "date": "2023-01-02",
            "date_issue": None, "files": [], "subfolders": [],
        })
        job.save()
        batch = stage_discovery(job.pk, self.organizer)
        preview = self.client.get(reverse("import_detail", args=[batch.pk]))
        self.assertContains(preview, "Possible duplicate rehearsal folders")
        self.assertContains(preview, "1 renamed or moved sources")
        apply_batch(batch.pk, self.organizer)
        source = TrackSource.objects.get(external_id="1")
        self.assertEqual(source.folder.external_id, "new-session")
        self.assertEqual(source.songs.get().title, "Song")
        self.assertFalse(source.missing)


class SongDeletionTests(TestCase):
    job = ImportWorkflowTests.job

    def setUp(self):
        ImportWorkflowTests.setUp(self)
        self.song = Song.objects.create(title="Song to delete")
        self.other_song = Song.objects.create(title="Other song")
        self.batch = stage_discovery(self.job([
            audio("1", "01 First.mp3"), audio("2", "02 Second.mp3"),
        ]).pk, self.organizer)
        self.url = reverse("song_delete", args=[self.song.pk])

    def test_confirm_then_delete_resets_only_affected_drafts_and_keeps_history(self):
        group = self.batch.groups.get(title="First")
        group.action = ImportGroup.Action.LINK
        group.targets = [self.song.pk, self.other_song.pk]
        group.new_title = "Old decision"
        group.save()
        rejected = self.batch.groups.get(title="Second")
        rejected.rejected_targets = [self.song.pk]
        rejected.save()
        unaffected = ImportGroup.objects.create(
            batch=self.batch, title="Unaffected", normalized_title="unaffected",
            action=ImportGroup.Action.LINK, targets=[self.other_song.pk],
        )
        applied = ImportBatch.objects.create(
            discovery=self.batch.discovery, owner=self.organizer, status=ImportBatch.Status.APPLIED,
        )
        history = ImportGroup.objects.create(
            batch=applied, title="History", normalized_title="history",
            action=ImportGroup.Action.LINK, targets=[self.song.pk],
        )
        SongAlias.objects.create(song=self.song, title="Alias", normalized_title="alias")
        prior = ReviewEvent.objects.create(song=self.song, actor=self.organizer, action="rename")
        song_id = self.song.pk

        self.assertContains(self.client.get(reverse("song_detail", args=[song_id])), f'href="{self.url}"')
        self.assertContains(self.client.get(self.url), "Permanently delete")
        self.assertTrue(Song.objects.filter(pk=song_id).exists())
        response = self.client.post(self.url)
        self.assertRedirects(response, reverse("song_list"))
        self.assertFalse(Song.objects.filter(pk=song_id).exists())
        self.assertFalse(SongAlias.objects.filter(song_id=song_id).exists())
        for item in (group, rejected):
            item.refresh_from_db()
            self.assertEqual(item.action, ImportGroup.Action.UNREVIEWED)
            self.assertEqual(item.targets, [])
            self.assertEqual(item.rejected_targets, [])
            self.assertEqual(item.new_title, "")
        history.refresh_from_db()
        self.assertEqual(history.targets, [song_id])
        unaffected.refresh_from_db()
        self.assertEqual(unaffected.action, ImportGroup.Action.LINK)
        self.assertEqual(unaffected.targets, [self.other_song.pk])
        prior.refresh_from_db()
        self.assertIsNone(prior.song_id)
        event = ReviewEvent.objects.get(action="delete_song")
        self.assertEqual(event.actor, self.organizer)
        self.assertEqual(event.details["song_id"], song_id)
        self.assertEqual(event.details["reset_draft_groups"], 2)
        self.assertTrue(Song.objects.filter(pk=self.other_song.pk).exists())

    def test_recording_association_blocks_deletion_without_changing_data(self):
        group = self.batch.groups.first()
        group.action = ImportGroup.Action.LINK
        group.targets = [self.song.pk]
        group.save()
        SongAlias.objects.create(song=self.song, title="Alias", normalized_title="alias")
        folder = SourceFolder.objects.create(
            provider="google_drive", external_id="folder", root_id="root", name="Session",
            year="2023", rehearsal=Rehearsal.objects.create(),
        )
        track = TrackSource.objects.create(
            provider="google_drive", external_id="recording", folder=folder,
            filename="recording.mp3", mime_type="audio/mpeg", title="Recording",
            normalized_title="recording",
        )
        SongTrack.objects.create(song=self.song, track=track, origin="manual")
        response = self.client.post(self.url)
        self.assertContains(response, "Remove all recording associations")
        self.assertTrue(Song.objects.filter(pk=self.song.pk).exists())
        self.assertTrue(SongTrack.objects.filter(song=self.song, track=track).exists())
        self.assertTrue(self.song.aliases.exists())
        group.refresh_from_db()
        self.assertEqual(group.targets, [self.song.pk])

    def test_gig_candidate_and_vote_independently_block_deletion(self):
        gig = Gig.objects.create(name="Gig")
        gig.candidate_songs.add(self.song)
        self.assertContains(self.client.post(self.url), "referenced by a gig or vote")
        gig.candidate_songs.remove(self.song)
        Vote.objects.create(gig=gig, member=self.member, song=self.song, rating=2)
        self.assertContains(self.client.post(self.url), "referenced by a gig or vote")
        self.assertTrue(Song.objects.filter(pk=self.song.pk).exists())
        self.assertTrue(Vote.objects.filter(song=self.song).exists())

    def test_non_organizers_cannot_delete_and_post_requires_csrf(self):
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.client.force_login(self.organizer)
        self.client.handler.enforce_csrf_checks = True
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.assertTrue(Song.objects.filter(pk=self.song.pk).exists())

    def test_failure_rolls_back_alias_and_draft_changes(self):
        group = self.batch.groups.first()
        group.action = ImportGroup.Action.LINK
        group.targets = [self.song.pk]
        group.save()
        SongAlias.objects.create(song=self.song, title="Alias", normalized_title="alias")
        with patch("catalog.corrections.Song.delete", side_effect=IntegrityError):
            response = self.client.post(self.url)
        self.assertContains(response, "could not be deleted")
        group.refresh_from_db()
        self.assertEqual(group.action, ImportGroup.Action.LINK)
        self.assertEqual(group.targets, [self.song.pk])
        self.assertTrue(self.song.aliases.exists())
        self.assertFalse(ReviewEvent.objects.filter(action="delete_song").exists())

    def test_review_rejects_a_song_deleted_after_form_validation(self):
        group = self.batch.groups.first()
        validate = ReviewForm.is_valid

        def validate_then_delete(form):
            valid = validate(form)
            if valid:
                delete_song(self.song.pk, self.organizer)
            return valid

        with patch.object(ReviewForm, "is_valid", validate_then_delete):
            response = self.client.post(
                reverse("review_group", args=[self.batch.pk, group.pk]),
                {"action": "link", "song1": self.song.pk},
            )
        self.assertRedirects(response, reverse("review_group", args=[self.batch.pk, group.pk]))
        group.refresh_from_db()
        self.assertEqual(group.action, ImportGroup.Action.UNREVIEWED)
        self.assertEqual(group.targets, [])

    def test_gig_selection_rejects_a_song_deleted_after_form_validation(self):
        gig = Gig.objects.create(name="Gig")
        url = reverse("gig_songs", args=[gig.pk])
        revision = self.client.get(url).context["form"]["revision"].value()
        validate = GigSongForm.is_valid

        def validate_then_delete(form):
            valid = validate(form)
            if valid:
                delete_song(self.song.pk, self.organizer)
            return valid

        with patch.object(GigSongForm, "is_valid", validate_then_delete):
            response = self.client.post(url, {"songs": [self.song.pk], "revision": revision})
        self.assertContains(response, "A selected song no longer exists")
        self.assertFalse(gig.candidate_songs.exists())


class SongBulkSourceTests(TestCase):
    job = ImportWorkflowTests.job

    def setUp(self):
        ImportWorkflowTests.setUp(self)
        self.song = Song.objects.create(title="Friend of the Devil")
        self.batch = stage_discovery(self.job([
            audio("1", "01 Friend of the Devil.mp3"), audio("2", "02 freinddevil.mp3"),
            audio("3", "03 Completely unrelated.mp3"),
        ]).pk, self.organizer)
        self.batch.groups.update(action=ImportGroup.Action.DEFER)
        self.url = reverse("song_detail", args=[self.song.pk])

    def test_associated_drive_recordings_link_to_drive_for_members_and_organizers(self):
        self.batch.groups.update(action=ImportGroup.Action.LINK, targets=[self.song.pk])
        apply_batch(self.batch.pk, self.organizer)
        track = TrackSource.objects.get(external_id="1")
        track.external_id = "file/id?test"
        track.save(update_fields=["external_id"])
        other = TrackSource.objects.create(
            provider="other", external_id="not-google", folder=track.folder,
            filename="other.mp3", mime_type="audio/mpeg", title="Other",
            normalized_title="other",
        )
        SongTrack.objects.create(song=self.song, track=other, origin="manual")
        expected = (
            '<a href="https://drive.google.com/file/d/file%2Fid%3Ftest/view" '
            'target="_blank" rel="noopener noreferrer">'
            'Open in Google Drive (opens in a new tab)</a>'
        )
        for user, url in (
            (self.organizer, self.url),
            (self.member, reverse("song_page", args=[self.song.pk])),
        ):
            with self.subTest(user=user):
                self.client.force_login(user)
                response = self.client.get(url)
                self.assertContains(response, expected, html=True)
                self.assertNotContains(response, "drive.google.com/file/d/not-google/")
                self.assertContains(response, "other.mp3")

    def test_associated_recordings_are_grouped_by_year_and_remain_selectable(self):
        self.batch.groups.update(action=ImportGroup.Action.LINK, targets=[self.song.pk])
        apply_batch(self.batch.pk, self.organizer)
        older_folder = SourceFolder.objects.create(
            provider="google_drive", external_id="older", root_id="root", name="Older session",
            year="2022", inferred_date="2025-01-01", rehearsal=Rehearsal.objects.create(),
        )
        unknown_folder = SourceFolder.objects.create(
            provider="google_drive", external_id="unknown", root_id="root", name="Unknown session",
            year="", inferred_date="2026-01-01", rehearsal=Rehearsal.objects.create(),
        )
        for folder, external_id in ((older_folder, "older"), (unknown_folder, "unknown")):
            track = TrackSource.objects.create(
                provider="google_drive", external_id=external_id, folder=folder,
                filename=f"{external_id}.mp3", mime_type="audio/mpeg",
                title=external_id, normalized_title=external_id, missing=external_id == "older",
            )
            SongTrack.objects.create(song=self.song, track=track, origin="manual")

        for user, url in (
            (self.organizer, self.url),
            (self.member, reverse("song_page", args=[self.song.pk])),
        ):
            with self.subTest(user=user):
                self.client.force_login(user)
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                sections = response.content.decode().split('<details class="accordion-item" open>')[1:]
                self.assertEqual(len(sections), 3)
                for section, heading, filename in zip(sections, (
                    "2023 &mdash; 3 recordings", "2022 &mdash; 1 recording",
                    "Unknown year &mdash; 1 recording",
                ), ("01 Friend of the Devil.mp3", "older.mp3", "unknown.mp3")):
                    section = section.split("</details>", 1)[0]
                    self.assertIn(heading, section)
                    self.assertIn(filename, section)
                self.assertIn("Missing from latest discovery", sections[1].split("</details>", 1)[0])

        self.client.force_login(self.organizer)
        selected = self.song.sources.filter(external_id__in=["1", "older"])
        response = self.client.post(self.url, {
            "source_action": "detach", "sources": [f"source:{track.pk}" for track in selected],
        })
        self.assertRedirects(response, self.url)
        self.assertFalse(self.song.sources.filter(external_id__in=["1", "older"]).exists())
        self.assertEqual(self.song.sources.count(), 3)

    def test_bulk_attach_selected_deferred_candidates_and_orphans(self):
        apply_batch(self.batch.pk, self.organizer)
        orphan = TrackSource.objects.create(
            provider="google_drive", external_id="orphan",
            folder=SourceFolder.objects.get(external_id="session"),
            filename="04 Friend of the Devil.mp3", mime_type="audio/mpeg",
            title="Friend of the Devil", normalized_title="friend of the devil",
        )
        selected = self.batch.tracks.get(external_id="2")
        response = self.client.get(self.url + "?candidates=1")
        self.assertContains(response, f'value="staged:{selected.pk}"')
        self.assertContains(response, f'value="source:{orphan.pk}"')
        self.assertNotContains(response, "Completely unrelated.mp3")
        response = self.client.post(self.url + "?candidates=1", {
            "source_action": "attach", "sources": [f"staged:{selected.pk}", f"source:{orphan.pk}"],
        })
        self.assertRedirects(response, self.url + "?candidates=1")
        self.assertEqual(self.song.sources.count(), 2)
        self.assertFalse(TrackSource.objects.filter(external_id="1").exists())
        self.assertEqual(SongAlias.objects.get(normalized_title="freinddevil").song, self.song)
        self.assertEqual(ReviewEvent.objects.filter(action="attach", song=self.song).count(), 2)
        self.assertContains(self.client.get(self.url), "Associated sources")
        self.assertNotContains(self.client.get(self.url + "?candidates=1"), "Associated sources")
        apply_batch(self.batch.pk, self.organizer)
        self.assertEqual(self.song.sources.count(), 2)
        next_batch = stage_discovery(self.batch.discovery_id, self.organizer)
        self.assertEqual(next_batch.tracks.get(external_id="2").group.action, ImportGroup.Action.KEEP)

    def test_bulk_detach_preserves_other_medley_links_and_reimport(self):
        self.batch.groups.update(action=ImportGroup.Action.LINK, targets=[self.song.pk])
        apply_batch(self.batch.pk, self.organizer)
        sources = list(self.song.sources.order_by("pk"))
        other = Song.objects.create(title="Other song")
        SongTrack.objects.create(song=other, track=sources[0], origin="manual", position=2)
        response = self.client.post(self.url, {
            "source_action": "detach", "sources": [f"source:{track.pk}" for track in sources[:2]],
        })
        self.assertRedirects(response, self.url)
        self.assertEqual(self.song.sources.count(), 1)
        self.assertTrue(other.sources.filter(pk=sources[0].pk).exists())
        self.assertEqual(ReviewEvent.objects.filter(action="detach", song=self.song).count(), 2)
        self.assertEqual(TrackSource.objects.count(), 3)
        draft = stage_discovery(self.batch.discovery_id, self.organizer)
        apply_batch(draft.pk, self.organizer)
        self.assertEqual(self.song.sources.count(), 1)

    def test_invalid_stale_or_foreign_selection_is_atomic(self):
        chosen = self.batch.tracks.get(external_id="1")
        foreign = stage_discovery(DiscoveryJob.objects.create(
            owner=self.other, folder_id="other-root", status="succeeded",
            result=snapshot([audio("private", "01 Friend of the Devil.mp3")]),
        ).pk, self.other)
        foreign.groups.update(action=ImportGroup.Action.DEFER)
        foreign_track = foreign.tracks.get()
        self.assertNotContains(self.client.get(self.url), f'value="staged:{foreign_track.pk}"')
        response = self.client.post(self.url, {
            "source_action": "attach", "sources": [f"staged:{chosen.pk}", f"staged:{foreign_track.pk}"],
        }, follow=True)
        self.assertContains(response, "No changes were made.")
        self.assertFalse(TrackSource.objects.exists())
        self.client.force_login(self.member)
        self.assertEqual(self.client.post(self.url, {"source_action": "attach", "sources": [f"staged:{chosen.pk}"]}).status_code, 403)
        self.client.force_login(self.organizer)
        bulk_sources(self.song, self.organizer, "attach", [f"staged:{chosen.pk}"])
        with self.assertRaises(ImportProblem):
            bulk_sources(self.song, self.organizer, "attach", [f"staged:{chosen.pk}"])
        self.assertEqual(self.song.sources.count(), 1)

    def test_bulk_failure_rolls_back_materialized_sources(self):
        selected = self.batch.tracks.get(external_id="1")
        with patch("catalog.corrections.SongTrack.objects.create", side_effect=RuntimeError("test failure")):
            with self.assertRaises(RuntimeError):
                bulk_sources(self.song, self.organizer, "attach", [f"staged:{selected.pk}"])
        self.assertFalse(TrackSource.objects.exists())
        self.assertFalse(SourceFolder.objects.exists())

    def test_candidates_deduplicate_snapshots_and_exclude_medleys_and_pending_decisions(self):
        apply_batch(self.batch.pk, self.organizer)
        draft = stage_discovery(self.batch.discovery_id, self.organizer)
        selected = draft.tracks.get(external_id="1")
        response = self.client.get(self.url)
        self.assertContains(response, f'value="staged:{selected.pk}"', count=1)
        self.assertNotContains(response, f'value="staged:{self.batch.tracks.get(external_id="1").pk}"')
        selected.group.action = ImportGroup.Action.LINK
        selected.group.targets = [self.song.pk]
        selected.group.save()
        medley = draft.tracks.get(external_id="2")
        medley.group.likely_medley = True
        medley.group.save()
        response = self.client.get(self.url)
        self.assertNotContains(response, f'value="staged:{selected.pk}"')
        self.assertNotContains(response, f'value="staged:{medley.pk}"')

    def test_candidate_latest_snapshot_is_scoped_to_the_current_organizer(self):
        selected = self.batch.tracks.get(external_id="1")
        foreign = stage_discovery(DiscoveryJob.objects.create(
            owner=self.other, folder_id="other-root", status="succeeded",
            result=snapshot([audio("1", "01 Friend of the Devil.mp3")]),
        ).pk, self.other)
        foreign.groups.update(action=ImportGroup.Action.LINK)
        response = self.client.get(self.url)
        self.assertContains(response, f'value="staged:{selected.pk}"')
        self.assertNotContains(response, f'value="staged:{foreign.tracks.get().pk}"')

    def test_catalog_candidate_counts_match_detail_and_update_after_attachment(self):
        unrelated = Song.objects.create(title="ZZZ unmatchable")
        response = self.client.get(reverse("song_candidates"))
        counts = {int(key): value for key, value in response.json()["counts"].items()}
        detail = self.client.get(self.url + "?candidates=1")
        self.assertEqual(counts[self.song.pk], sum(row["match"]["score"] > 70 for row in detail.context["candidates"]))
        self.assertEqual(counts.get(unrelated.pk, 0), 0)
        selected = self.batch.tracks.get(external_id="1")
        bulk_sources(self.song, self.organizer, "attach", [f"staged:{selected.pk}"])
        response = self.client.get(reverse("song_candidates"))
        counts = {int(key): value for key, value in response.json()["counts"].items()}
        detail = self.client.get(self.url + "?candidates=1")
        self.assertEqual(counts.get(self.song.pk, 0), sum(row["match"]["score"] > 70 for row in detail.context["candidates"]))

    def test_catalog_counts_follow_candidate_visibility_and_exact_short_aliases(self):
        short = Song.objects.create(title="Go")
        SongAlias.objects.create(song=short, title="Friend of the Devil", normalized_title="friend of the devil")
        apply_batch(self.batch.pk, self.organizer)
        draft = stage_discovery(self.batch.discovery_id, self.organizer)
        draft.tracks.get(external_id="2").group.tracks.update(filename="02 Go.mp3")
        foreign = stage_discovery(DiscoveryJob.objects.create(
            owner=self.other, folder_id="other-root", status="succeeded",
            result=snapshot([audio("private", "01 Go.mp3")]),
        ).pk, self.other)
        foreign.groups.update(action=ImportGroup.Action.DEFER)
        response = self.client.get(reverse("song_candidates"))
        counts = {int(key): value for key, value in response.json()["counts"].items()}
        self.assertEqual(counts[short.pk], 2)
        for song in (short, self.song):
            detail = self.client.get(reverse("song_detail", args=[song.pk]))
            self.assertEqual(counts.get(song.pk, 0), sum(row["match"]["score"] > 70 for row in detail.context["candidates"]))

    def test_candidate_pill_counts_only_displayed_scores_above_70(self):
        song_id = self.song.pk

        def fake_matches(title, aliases):
            scores = {"Friend of the Devil": 100, "freinddevil": 70, "Completely unrelated": 71}
            return {song_id: {"song": self.song, "score": scores[title], "reason": "synthetic"}}

        with patch("catalog.corrections.candidate_matches", side_effect=fake_matches):
            response = self.client.get(reverse("song_candidates"))
            self.assertEqual(response.json()["counts"][str(song_id)], 2)
            detail = self.client.get(self.url)
            self.assertEqual(len(detail.context["candidates"]), 3)

    @patch("catalog.views.unattached_candidate_counts")
    def test_catalog_loads_full_browser_data_without_candidate_matching(self, match_counts):
        Song.objects.bulk_create([Song(title=f"Search & match {index:03d}") for index in range(101)])
        url = reverse("song_list")
        for params in ({}, {"q": "Search & match", "sort": "-sources", "page": 2}):
            response = self.client.get(url, params)
            self.assertEqual(len(response.context["catalog_data"]), 102)
            self.assertContains(response, 'id="catalog-data"')
            self.assertContains(response, 'data-sort="sources"')
            self.assertContains(response, 'data-candidates-url="' + reverse("song_candidates") + '"')
            self.assertContains(response, 'href="' + reverse("song_frequency") + '">Show rehearsal histogram</a>')
            self.assertNotContains(response, 'id="frequency-svg"')
        self.client.force_login(self.member)
        response = self.client.get(reverse("song_frequency"), {"q": "Search & match 100"})
        self.assertEqual(len(response.context["catalog_data"]), 102)
        self.assertTrue(any(row["title"] == "Search & match 100" for row in response.context["catalog_data"]))
        match_counts.assert_not_called()

    def test_frequency_counts_distinct_rehearsals_by_year_and_hides_organizer_data(self):
        self.batch.groups.update(action=ImportGroup.Action.LINK, targets=[self.song.pk])
        apply_batch(self.batch.pk, self.organizer)
        second = stage_discovery(self.job(
            [audio("other", "01 Friend of the Devil.mp3")], folder_id="other-session", session_date="2022-02-03",
        ).pk, self.organizer)
        second.groups.update(action=ImportGroup.Action.LINK, targets=[self.song.pk])
        apply_batch(second.pk, self.organizer)
        shared_folder = SourceFolder.objects.create(
            provider="google_drive", external_id="shared-folder", root_id="root", name="Synthetic alternate folder",
            year="2021", inferred_date="2021-01-01", rehearsal=SourceFolder.objects.get(external_id="other-session").rehearsal,
        )
        same_rehearsal = TrackSource.objects.create(
            provider="google_drive", external_id="another-take", folder=shared_folder,
            filename="Synthetic private track.mp3", mime_type="audio/mpeg",
            title=self.song.title, normalized_title=normalize(self.song.title),
        )
        SongTrack.objects.create(song=self.song, track=same_rehearsal, origin="manual")
        unknown = stage_discovery(self.job(
            [audio("unknown", "01 Friend of the Devil.mp3")], folder_id="unknown-session", session_date=None,
        ).pk, self.organizer)
        unknown.groups.update(action=ImportGroup.Action.LINK, targets=[self.song.pk])
        apply_batch(unknown.pk, self.organizer)
        self.client.force_login(self.member)
        response = self.client.get(reverse("song_frequency"))
        self.assertContains(response, 'id="frequency-query"')
        self.assertContains(response, 'id="frequency-count"')
        row = response.context["catalog_data"][0]
        self.assertEqual(row["sources"], 6)
        self.assertEqual(row["rehearsals"], 3)
        self.assertEqual(row["years"], {"2023": 1, "2022": 1, "Unknown": 1})
        self.assertEqual(row["song_url"], reverse("song_page", args=[self.song.pk]))
        self.assertNotIn("detail_url", row)
        self.assertNotIn("candidates_url", row)
        self.assertNotContains(response, "Completely unrelated.mp3")
        self.assertNotContains(response, "Synthetic private track.mp3")
        self.assertNotContains(response, "data-candidates-url")
        self.assertEqual(self.client.get(reverse("song_candidates")).status_code, 403)
        self.assertEqual(self.client.get(reverse("song_list")).status_code, 200)
        page = self.client.get(row["song_url"])
        self.assertContains(page, self.song.title)
        self.assertContains(page, "3 distinct provisional rehearsals")
        self.assertContains(page, "Synthetic private track.mp3")
        self.assertNotContains(page, "Rename song")
        self.assertNotContains(page, "Unattached candidates")
        self.assertEqual(self.client.post(row["song_url"], {"title": "Changed"}).status_code, 405)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.organizer)
        self.assertRedirects(self.client.get(row["song_url"]), self.url)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("song_frequency")).status_code, 302)
        self.assertEqual(self.client.get(row["song_url"]).status_code, 302)

    def test_member_catalog_shows_published_sources_and_orphans_without_edit_access(self):
        self.batch.groups.update(action=ImportGroup.Action.LINK, targets=[self.song.pk])
        apply_batch(self.batch.pk, self.organizer)
        folder = SourceFolder.objects.get(external_id="session")
        orphan = TrackSource.objects.create(
            provider="google_drive", external_id="orphan", folder=folder,
            filename="Unassigned recording.mp3", mime_type="audio/mpeg",
            title="Unassigned recording", normalized_title="unassigned recording",
            missing=True,
        )
        draft = stage_discovery(self.job([
            audio("private-draft", "Private draft recording.mp3"),
        ], folder_id="draft-session").pk, self.organizer)
        self.client.force_login(self.member)

        home = self.client.get(reverse("catalog_home"))
        for name in ("song_list", "orphan_list", "song_frequency"):
            self.assertContains(home, f'href="{reverse(name)}"')
        self.assertNotContains(home, reverse("discovery_index"))
        for name in ("organizer_catalog", "organizer_song_list", "organizer_orphan_list"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        listing = self.client.get(reverse("song_list"))
        self.assertContains(listing, self.song.title)
        self.assertContains(listing, reverse("song_page", args=[self.song.pk]))
        self.assertNotContains(listing, "data-candidates-url")
        self.assertNotContains(listing, "Unattached candidates")
        self.assertNotIn("detail_url", listing.context["catalog_data"][0])

        page = self.client.get(reverse("song_page", args=[self.song.pk]))
        self.assertContains(page, "01 Friend of the Devil.mp3")
        self.assertContains(page, "2023-01-02")
        self.assertNotContains(page, "Private draft recording.mp3")
        self.assertNotContains(page, "Rename song")
        self.assertNotContains(page, "Attach selected candidates")
        orphans = self.client.get(reverse("orphan_list"))
        self.assertContains(orphans, "Unassigned recording.mp3")
        self.assertContains(orphans, "(missing)")
        self.assertNotContains(orphans, "Private draft recording.mp3")
        self.assertNotContains(orphans, reverse("orphan_attach", args=[orphan.pk]))

        for name in ("catalog_home", "song_list", "orphan_list"):
            self.assertEqual(self.client.post(reverse(name)).status_code, 405)
        self.assertEqual(self.client.post(reverse("song_page", args=[self.song.pk])).status_code, 405)
        for url in (
            self.url, reverse("song_candidates"), reverse("orphan_attach", args=[orphan.pk]),
            reverse("song_detach", args=[self.song.pk, self.song.sources.first().pk]),
            reverse("import_detail", args=[draft.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url, {"title": "Changed"}).status_code, 403)
        self.song.refresh_from_db()
        self.assertEqual(self.song.title, "Friend of the Devil")
        self.assertFalse(orphan.song_tracks.exists())
        self.client.logout()
        for name in ("catalog_home", "song_list", "orphan_list"):
            url = reverse(name)
            self.assertRedirects(self.client.get(url), f'{reverse("login")}?next={url}')

    def test_orphan_search_loads_all_sources_and_preserves_role_access(self):
        apply_batch(self.batch.pk, self.organizer)
        folder = SourceFolder.objects.get(external_id="session")
        tracks = [
            TrackSource(
                provider="google_drive", external_id=f"search-{index}", folder=folder,
                filename=f"Orphan {index:03d} & <test>.mp3", mime_type="audio/mpeg",
                title="Orphan", normalized_title="orphan", missing=index == 100,
            )
            for index in range(101)
        ]
        TrackSource.objects.bulk_create(tracks)
        associated = TrackSource.objects.create(
            provider="google_drive", external_id="search-attached", folder=folder,
            filename="Attached recording.mp3", mime_type="audio/mpeg",
            title="Attached recording", normalized_title="attached recording",
        )
        SongTrack.objects.create(song=self.song, track=associated, origin="manual")
        for route in ("orphan_list", "organizer_orphan_list"):
            response = self.client.get(reverse(route), {"q": "orphan 100", "page": 2})
            rows = response.context["orphans"]
            self.assertEqual(len(rows), 101)
            self.assertTrue(any(row["title"] == "Orphan 100 & <test>.mp3" and row["missing"] for row in rows))
            self.assertTrue(all("attach_url" in row for row in rows))
            self.assertNotContains(response, "Attached recording.mp3")
            self.assertContains(response, 'id="orphan-data"')
            self.assertContains(response, 'id="orphan-query"')
        self.client.force_login(self.member)
        response = self.client.get(reverse("orphan_list"))
        self.assertEqual(len(response.context["orphans"]), 101)
        self.assertTrue(all("attach_url" not in row for row in response.context["orphans"]))
        first_track = TrackSource.objects.get(provider="google_drive", external_id="search-0")
        self.assertNotContains(response, reverse("orphan_attach", args=[first_track.pk]))

    @patch("catalog.views.unattached_candidate_counts")
    def test_candidate_endpoint_returns_explicit_database_error(self, match_counts):
        from django.db import OperationalError
        match_counts.side_effect = OperationalError("synthetic private database detail")
        response = self.client.get(reverse("song_candidates"))
        self.assertEqual(response.status_code, 503)
        self.assertIn("error", response.json())
        self.assertNotContains(response, "synthetic private", status_code=503)
