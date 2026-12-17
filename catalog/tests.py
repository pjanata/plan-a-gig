from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from catalog.importing import ImportProblem, apply_batch, normalize, parse_filename, stage_discovery, suggestions
from catalog.models import ImportBatch, ImportGroup, ReviewEvent, Song, SongAlias, SongTrack, SourceFolder, TrackSource
from drive.models import DiscoveryJob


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
