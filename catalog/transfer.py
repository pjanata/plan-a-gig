import hashlib
import json

from django.contrib.auth import get_user_model
from django.core import serializers
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import F

from catalog.models import (
    CatalogLock, ImportBatch, ImportFolder, ImportGroup, ImportTrack, Rehearsal,
    ReviewEvent, Song, SongAlias, SongTrack, SourceFolder, TrackSource,
)
from drive.models import DiscoveryJob
from gigs.models import Gig
from members.access import is_organizer


MODELS = (
    Song, Rehearsal, SourceFolder, TrackSource, SongTrack, SongAlias,
    DiscoveryJob, ImportBatch, ImportFolder, ImportGroup, ImportTrack, ReviewEvent,
)
MODEL_ORDER = {model._meta.label_lower: index for index, model in enumerate(MODELS)}
USER_FIELDS = {
    "catalog.songtrack": ("approved_by",),
    "catalog.songalias": ("approved_by",),
    "drive.discoveryjob": ("owner",),
    "catalog.importbatch": ("owner",),
    "catalog.reviewevent": ("actor",),
}
OWNER_MODELS = {"drive.discoveryjob", "catalog.importbatch"}
FORMAT = "plan-a-gig-catalog-transfer-v1"


def migration_state():
    executor = MigrationExecutor(connection)
    leaves = [node for node in executor.loader.graph.leaf_nodes() if node[0] in ("catalog", "drive")]
    if executor.migration_plan(leaves):
        raise CommandError("Apply all catalog and drive migrations before transferring data.")
    return sorted(
        [list(item) for item in executor.loader.applied_migrations if item[0] in ("catalog", "drive")]
    )


def export_records(counts):
    owners = list(ImportBatch.objects.values_list("owner_id", flat=True).distinct()[:2])
    if len(owners) > 1:
        raise CommandError("Import batches have multiple owners; mapping them to one organizer is unsafe.")
    if ImportBatch.objects.exclude(owner_id=F("discovery__owner_id")).exists():
        raise CommandError("An import batch and its discovery have different owners.")
    if ImportBatch.objects.exclude(discovery__status=DiscoveryJob.Status.SUCCEEDED).exists():
        raise CommandError("An import batch references an unsuccessful discovery.")

    job_ids = ImportBatch.objects.values_list("discovery_id", flat=True).distinct()
    for model in MODELS:
        queryset = model.objects.all().order_by("pk")
        if model is DiscoveryJob:
            queryset = queryset.filter(pk__in=job_ids)
        for obj in queryset.iterator(chunk_size=2000):
            for field in USER_FIELDS.get(model._meta.label_lower, ()):
                setattr(obj, f"{field}_id", None)
            counts[model._meta.label_lower] += 1
            yield obj


class CheckedWriter:
    def __init__(self, stream):
        self.stream = stream
        self.digest = hashlib.sha256()

    def write(self, text):
        self.digest.update(text.encode("utf-8"))
        return self.stream.write(text)


def export_transfer(stream):
    counts = {model._meta.label_lower: 0 for model in MODELS}
    with transaction.atomic():
        header = {"format": FORMAT, "migrations": migration_state()}
        checked = CheckedWriter(stream)
        checked.write(json.dumps(header) + "\n")
        serializers.serialize("jsonl", export_records(counts), stream=checked, ensure_ascii=False)
        stream.write(json.dumps({"end": FORMAT, "sha256": checked.digest.hexdigest()}) + "\n")
    return counts


def import_transfer(stream, username):
    try:
        header_line = stream.readline()
        header = json.loads(header_line)
    except (ValueError, UnicodeError):
        raise CommandError("Invalid transfer header.") from None
    if not isinstance(header, dict) or header.get("format") != FORMAT:
        raise CommandError("Unsupported transfer format.")
    if header.get("migrations") != migration_state():
        raise CommandError("Source and destination catalog/drive migrations do not match.")

    user = get_user_model().objects.filter(username=username, is_active=True).first()
    if user is None or not is_organizer(user):
        raise CommandError("The destination user must be an active organizer.")

    counts = {model._meta.label_lower: 0 for model in MODELS}
    previous_order = -1
    digest = hashlib.sha256(header_line.encode("utf-8"))
    complete = False
    with transaction.atomic():
        CatalogLock.objects.select_for_update().get(pk=1)
        if any(model.objects.exists() for model in MODELS) or Gig.objects.exists():
            raise CommandError("Destination catalog, discovery, import history, and gigs must be empty.")
        for line in stream:
            try:
                record = json.loads(line)
                if isinstance(record, dict) and record.get("end") == FORMAT:
                    if record.get("sha256") != digest.hexdigest():
                        raise ValueError
                    complete = True
                    break
                digest.update(line.encode("utf-8"))
                label = record["model"]
                fields = record["fields"]
                index = MODEL_ORDER[label]
                if index < previous_order or not isinstance(fields, dict):
                    raise ValueError
                for field in USER_FIELDS.get(label, ()):
                    if field not in fields or fields[field] is not None:
                        raise ValueError
                    if label in OWNER_MODELS:
                        fields[field] = user.pk
                obj = next(serializers.deserialize("jsonl", json.dumps(record)))
                obj.save(force_insert=True)
            except (KeyError, TypeError, ValueError, StopIteration, serializers.base.DeserializationError):
                raise CommandError("Invalid transfer record; the import was rolled back.") from None
            previous_order = index
            counts[label] += 1
        if not complete or stream.read(1):
            raise CommandError("Incomplete or corrupt transfer; the import was rolled back.")
        from django.core.management.color import no_style

        with connection.cursor() as cursor:
            for statement in connection.ops.sequence_reset_sql(no_style(), MODELS):
                cursor.execute(statement)
    return counts
