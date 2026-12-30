import io
import json
import os
import tempfile

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from catalog.corrections import unattached_sources
from catalog.importing import apply_batch, stage_discovery
from catalog.models import ImportBatch, ImportGroup, ReviewEvent, Song, SongTrack
from catalog.tests import audio, snapshot
from catalog.transfer import MODELS, export_transfer, import_transfer
from drive.models import DiscoveryJob


class CatalogTransferTests(TestCase):
    def setUp(self):
        self.source = get_user_model().objects.create_user("source")
        self.destination = get_user_model().objects.create_user("destination")
        self.destination.groups.add(Group.objects.get(name="Organizers"))
        job = DiscoveryJob.objects.create(
            owner=self.source, folder_id="root", status=DiscoveryJob.Status.SUCCEEDED,
            result=snapshot([audio("1", "01 Known.mp3"), audio("2", "02 Mystery.mp3")]),
        )
        batch = stage_discovery(job.pk, self.source)
        known = batch.groups.get(title="Known")
        known.action = ImportGroup.Action.CREATE
        known.new_title = "Known"
        known.save()
        batch.groups.filter(title="Mystery").update(action=ImportGroup.Action.DEFER)
        apply_batch(batch.pk, self.source)
        ReviewEvent.objects.create(
            batch=batch, track=SongTrack.objects.get().track, song=Song.objects.get(),
            actor=self.source, action="attach",
        )
        self.job_id = job.pk
        self.draft_id = stage_discovery(job.pk, self.source).pk

    def export_and_clear(self):
        output = io.StringIO()
        export_transfer(output)
        for model in reversed(MODELS):
            model.objects.all().delete()
        return output.getvalue()

    def test_round_trip_preserves_deferred_draft_and_history(self):
        data = self.export_and_clear()
        counts = import_transfer(io.StringIO(data), "destination")
        job = DiscoveryJob.objects.get(pk=self.job_id)
        self.assertEqual(job.owner, self.destination)
        draft = ImportBatch.objects.get(pk=self.draft_id)
        self.assertEqual(draft.owner, self.destination)
        self.assertEqual(draft.groups.get(title="Mystery").action, ImportGroup.Action.DEFER)
        self.assertEqual(counts["catalog.songtrack"], 1)
        self.assertIsNone(SongTrack.objects.get().approved_by)
        self.assertIsNone(ReviewEvent.objects.get(action="attach").actor)
        self.assertEqual(stage_discovery(job.pk, self.destination).pk, draft.pk)
        self.assertTrue(any(row["title"] == "Mystery" for row in unattached_sources(self.destination)))
        draft.tracks.all().delete()
        draft.groups.all().delete()
        draft.folders.all().delete()
        draft.delete()
        restored = stage_discovery(job.pk, self.destination)
        self.assertEqual(restored.groups.get(title="Mystery").action, ImportGroup.Action.DEFER)

    def test_truncated_or_modified_transfer_rolls_back(self):
        data = self.export_and_clear()
        lines = data.splitlines(keepends=True)
        for damaged in ("".join(lines[:-1]), data.replace("Mystery", "Changed", 1)):
            with self.subTest(damaged=damaged[-20:]):
                with self.assertRaises(CommandError):
                    import_transfer(io.StringIO(damaged), "destination")
                self.assertFalse(Song.objects.exists())
                self.assertFalse(DiscoveryJob.objects.exists())

    def test_rejects_nonempty_target_and_incompatible_schema(self):
        data = self.export_and_clear()
        Song.objects.create(title="Existing")
        with self.assertRaisesMessage(CommandError, "must be empty"):
            import_transfer(io.StringIO(data), "destination")
        self.assertEqual(Song.objects.count(), 1)
        Song.objects.all().delete()
        lines = data.splitlines(keepends=True)
        header = json.loads(lines[0])
        header["migrations"] = []
        lines[0] = json.dumps(header) + "\n"
        with self.assertRaisesMessage(CommandError, "migrations do not match"):
            import_transfer(io.StringIO("".join(lines)), "destination")

    def test_rejects_multiple_source_owners(self):
        job = DiscoveryJob.objects.create(
            owner=self.destination, folder_id="other", status=DiscoveryJob.Status.SUCCEEDED,
            result=snapshot([]),
        )
        ImportBatch.objects.create(discovery=job, owner=self.destination)
        with self.assertRaisesMessage(CommandError, "multiple owners"):
            export_transfer(io.StringIO())

    def test_export_creates_private_file_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "transfer.jsonl")
            call_command("export_catalog_transfer", path, stdout=io.StringIO())
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            with self.assertRaises(CommandError):
                call_command("export_catalog_transfer", path, stdout=io.StringIO())
