import uuid

from django.conf import settings
from django.db import models


class CatalogLock(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)


class Song(models.Model):
    title = models.CharField(max_length=512)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class Rehearsal(models.Model):
    date = models.DateField(null=True, blank=True)
    provisional = models.BooleanField(default=True)


class SourceFolder(models.Model):
    provider = models.CharField(max_length=32)
    external_id = models.CharField(max_length=255)
    root_id = models.CharField(max_length=255)
    name = models.CharField(max_length=512)
    year = models.CharField(max_length=4)
    inferred_date = models.DateField(null=True, blank=True)
    date_issue = models.CharField(max_length=255, blank=True)
    rehearsal = models.ForeignKey(Rehearsal, on_delete=models.PROTECT, related_name="folders")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "external_id"], name="unique_source_folder")
        ]


class TrackSource(models.Model):
    provider = models.CharField(max_length=32)
    external_id = models.CharField(max_length=255)
    folder = models.ForeignKey(SourceFolder, on_delete=models.PROTECT, related_name="tracks")
    filename = models.CharField(max_length=512)
    mime_type = models.CharField(max_length=255)
    title = models.CharField(max_length=512)
    normalized_title = models.CharField(max_length=512)
    raw_prefix = models.CharField(max_length=64, blank=True)
    track_order = models.PositiveIntegerField(null=True, blank=True)
    order_issue = models.CharField(max_length=255, blank=True)
    missing = models.BooleanField(default=False)
    songs = models.ManyToManyField(Song, through="SongTrack", related_name="sources")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "external_id"], name="unique_track_source")
        ]


class SongTrack(models.Model):
    song = models.ForeignKey(Song, on_delete=models.PROTECT, related_name="song_tracks")
    track = models.ForeignKey(TrackSource, on_delete=models.PROTECT, related_name="song_tracks")
    position = models.PositiveIntegerField(null=True, blank=True)
    origin = models.CharField(max_length=32)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["song", "track"], name="unique_song_track")
        ]


class SongAlias(models.Model):
    song = models.ForeignKey(Song, on_delete=models.PROTECT, related_name="aliases")
    title = models.CharField(max_length=512)
    normalized_title = models.CharField(max_length=512, db_index=True)
    source = models.ForeignKey(TrackSource, on_delete=models.SET_NULL, null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["song", "normalized_title"], name="unique_song_alias")
        ]


class ImportBatch(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPLIED = "applied", "Applied"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    discovery = models.ForeignKey("drive.DiscoveryJob", on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    summary = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                models.Case(
                    models.When(status="draft", then=models.F("discovery_id")),
                    default=None,
                ),
                name="one_draft_per_discovery",
            )
        ]


class ImportFolder(models.Model):
    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="folders")
    external_id = models.CharField(max_length=255)
    name = models.CharField(max_length=512)
    year = models.CharField(max_length=4)
    inferred_date = models.DateField(null=True, blank=True)
    date_issue = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["batch", "external_id"], name="unique_import_folder")
        ]


class ImportGroup(models.Model):
    class Action(models.TextChoices):
        UNREVIEWED = "unreviewed", "Needs review"
        DEFER = "defer", "Deferred"
        CREATE = "create", "Create song"
        LINK = "link", "Link to song"
        AUTO = "auto", "Approved exact alias"
        KEEP = "keep", "Keep existing decisions"

    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="groups")
    title = models.CharField(max_length=512)
    normalized_title = models.CharField(max_length=512)
    action = models.CharField(max_length=16, choices=Action.choices, default=Action.UNREVIEWED)
    new_title = models.CharField(max_length=512, blank=True)
    targets = models.JSONField(default=list, blank=True)
    rejected_targets = models.JSONField(default=list, blank=True)
    latest_date = models.DateField(null=True, blank=True)
    likely_medley = models.BooleanField(default=False)


class ImportTrack(models.Model):
    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="tracks")
    folder = models.ForeignKey(ImportFolder, on_delete=models.CASCADE, related_name="tracks")
    group = models.ForeignKey(ImportGroup, on_delete=models.CASCADE, related_name="tracks")
    external_id = models.CharField(max_length=255)
    filename = models.CharField(max_length=512)
    mime_type = models.CharField(max_length=255)
    raw_prefix = models.CharField(max_length=64, blank=True)
    track_order = models.PositiveIntegerField(null=True, blank=True)
    order_issue = models.CharField(max_length=255, blank=True)
    existing = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["batch", "external_id"], name="unique_import_track")
        ]


class ReviewEvent(models.Model):
    batch = models.ForeignKey(ImportBatch, on_delete=models.SET_NULL, null=True, blank=True)
    group = models.ForeignKey(ImportGroup, on_delete=models.SET_NULL, null=True, blank=True)
    track = models.ForeignKey(TrackSource, on_delete=models.SET_NULL, null=True, blank=True)
    song = models.ForeignKey(Song, on_delete=models.SET_NULL, null=True, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    action = models.CharField(max_length=32)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
