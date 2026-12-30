import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from difflib import SequenceMatcher
from pathlib import PurePath

from django.db import transaction
from django.utils import timezone

from catalog.models import (
    CatalogLock, ImportBatch, ImportFolder, ImportGroup, ImportTrack, Rehearsal, ReviewEvent,
    Song, SongAlias, SongTrack, SourceFolder, TrackSource,
)
from drive.models import DiscoveryJob


PROVIDER = "google_drive"
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".wav", ".flac", ".aac", ".ogg", ".opus", ".aiff", ".aif", ".wma"}
MEDLEY = re.compile(r"->|→")


class ImportProblem(ValueError):
    pass


def deferred_source_groups(batch):
    history = ImportTrack.objects.filter(
        batch__owner=batch.owner,
        batch__discovery__folder_id=batch.discovery.folder_id,
        batch__status=ImportBatch.Status.APPLIED,
        group__action=ImportGroup.Action.DEFER,
    ).order_by("-batch__applied_at", "-pk").values_list("external_id", "group_id", "existing")
    latest = {}
    originally_deferred = set()
    for external_id, group_id, existing in history:
        latest.setdefault(external_id, group_id)
        if not existing:
            originally_deferred.add(external_id)
    sources = TrackSource.objects.filter(provider=PROVIDER)
    unavailable = set(sources.filter(song_tracks__isnull=False).values_list("external_id", flat=True))
    unavailable.update(
        ReviewEvent.objects.filter(track__provider=PROVIDER, action__in=["attach", "detach"])
        .values_list("track__external_id", flat=True)
    )
    return {external_id: group_id for external_id, group_id in latest.items()
            if external_id in originally_deferred and external_id not in unavailable}


@transaction.atomic
def restore_deferred(batch_id, user, fresh=False):
    batch = ImportBatch.objects.select_for_update().select_related("discovery").get(
        pk=batch_id, owner=user, status=ImportBatch.Status.DRAFT,
    )
    eligible = deferred_source_groups(batch)
    allowed = {ImportGroup.Action.KEEP}
    if fresh:
        allowed.update((ImportGroup.Action.UNREVIEWED, ImportGroup.Action.AUTO))
    reviewed = set(ReviewEvent.objects.filter(batch=batch, group__isnull=False).values_list("group_id", flat=True))
    restored = {}
    old_groups = set()
    count = 0
    for track in batch.tracks.select_related("group", "folder"):
        previous_group = eligible.get(track.external_id)
        old = track.group
        if previous_group is None or old.action not in allowed or old.pk in reviewed:
            continue
        title, _, _, _ = parse_filename(track.filename)
        key = (previous_group, normalize(title))
        group = restored.get(key)
        if group is None:
            group = ImportGroup.objects.create(
                batch=batch, title=title, normalized_title=normalize(title),
                action=ImportGroup.Action.DEFER, latest_date=track.folder.inferred_date,
                likely_medley=bool(MEDLEY.search(title)),
            )
            restored[key] = group
        elif track.folder.inferred_date and (not group.latest_date or track.folder.inferred_date > group.latest_date):
            group.latest_date = track.folder.inferred_date
            group.save(update_fields=["latest_date"])
        old_groups.add(old.pk)
        track.group = group
        track.save(update_fields=["group"])
        count += 1
    old_groups = list(old_groups)
    for start in range(0, len(old_groups), 500):
        ImportGroup.objects.filter(pk__in=old_groups[start:start + 500], tracks__isnull=True).exclude(
            pk__in=ReviewEvent.objects.filter(group__isnull=False).values("group_id")
        ).delete()
    if count:
        ReviewEvent.objects.create(batch=batch, actor=user, action="restore_deferred", details={"tracks": count})
    return count


def is_audio(item):
    mime_type = item.get("mimeType", "")
    return mime_type.lower().startswith("audio/") or (
        mime_type == "application/octet-stream"
        and PurePath(item["name"]).suffix.lower() in AUDIO_EXTENSIONS
    )


def normalize(title):
    return " ".join(unicodedata.normalize("NFKC", title).casefold().split())


def parse_filename(filename):
    suffix = PurePath(filename).suffix
    title = filename[:-len(suffix)] if suffix.lower() in AUDIO_EXTENSIONS else filename
    match = re.match(r"^(\d+)", title)
    prefix, order, issue = "", None, ""
    if match:
        prefix = match.group(1)
        if len(prefix) <= 2 and int(prefix) > 0 and title[len(prefix):].strip(" -_."):
            order = int(prefix)
            title = title[len(prefix):].lstrip(" -_.")
        else:
            issue = "ambiguous leading number"
    return title.strip(), prefix, order, issue


def suggestions(title, aliases, limit=5):
    query = normalize(title)
    compact = re.sub(r"\W+", "", query)
    if len(compact) < 4:
        return []
    candidates = {}
    for alias in aliases:
        other = normalize(alias.title)
        other_compact = re.sub(r"\W+", "", other)
        if len(other_compact) < 4:
            continue
        tokens = set(re.findall(r"\w+", query)) & set(re.findall(r"\w+", other))
        distinctive = {token for token in tokens if len(token) >= 4}
        substring = len(compact) >= 6 and (compact in other_compact or other_compact in compact)
        floor = max(0.7 if distinctive else 0, 0.75 if substring else 0)
        matcher = SequenceMatcher(None, compact, other_compact)
        upper = matcher.real_quick_ratio()
        if not floor and upper < 0.58:
            continue
        if upper > floor:
            upper = matcher.quick_ratio()
        if not floor and upper < 0.58:
            continue
        ratio = matcher.ratio() if upper > floor else 0
        if ratio < 0.58 and not distinctive and not substring:
            continue
        score = max(ratio, floor)
        reason = "similar spelling"
        if distinctive:
            reason = "shared words: " + ", ".join(sorted(distinctive))
        elif substring:
            reason = "compact title contains the other"
        candidate = {"song": alias.song, "score": round(score * 100), "reason": reason}
        if alias.song_id not in candidates or score > candidates[alias.song_id][0]:
            candidates[alias.song_id] = (score, candidate)
    return [item[1] for item in sorted(candidates.values(), key=lambda item: (-item[0], item[1]["song"].title.casefold()))[:limit]]


@transaction.atomic
def stage_discovery(job_id, user):
    CatalogLock.objects.select_for_update().get(pk=1)
    job = DiscoveryJob.objects.select_for_update().get(pk=job_id, owner=user)
    if job.status != DiscoveryJob.Status.SUCCEEDED or not job.result:
        raise ImportProblem("Only a completed discovery can be staged.")
    batch = ImportBatch.objects.filter(discovery=job, status=ImportBatch.Status.DRAFT).first()
    if batch:
        restore_deferred(batch.pk, user)
        return batch
    batch = ImportBatch.objects.create(discovery=job, owner=user)
    aliases = defaultdict(set)
    for normalized, song_id in SongAlias.objects.values_list("normalized_title", "song_id"):
        aliases[normalized].add(song_id)
    existing = set(TrackSource.objects.filter(provider=PROVIDER).values_list("external_id", flat=True))
    groups = {}
    seen = set()
    for year in job.result["years"]:
        for session in year["sessions"]:
            folder = ImportFolder.objects.create(
                batch=batch, external_id=session["id"], name=session["name"], year=year["name"],
                inferred_date=session["date"], date_issue=session["date_issue"] or "",
            )
            pending = []
            orders = Counter()
            for item in session["files"]:
                if not item.get("id") or not item.get("name") or not item.get("mimeType"):
                    raise ImportProblem("The discovery has incomplete file metadata; run discovery again.")
                if not is_audio(item):
                    continue
                if item["id"] in seen:
                    raise ImportProblem("The discovery contains a duplicate file ID; run discovery again.")
                seen.add(item["id"])
                title, prefix, order, issue = parse_filename(item["name"])
                if not title:
                    raise ImportProblem("An audio file has an empty title; resolve it in Drive.")
                normalized = normalize(title)
                medley = bool(MEDLEY.search(title))
                already_exists = item["id"] in existing
                key = (normalized, item["id"] if medley or already_exists else None)
                group = groups.get(key)
                session_date = date.fromisoformat(session["date"]) if session["date"] else None
                if group is None:
                    action = ImportGroup.Action.UNREVIEWED
                    targets = []
                    if already_exists:
                        action = ImportGroup.Action.KEEP
                    elif not medley and len(aliases[normalized]) == 1:
                        action = ImportGroup.Action.AUTO
                        targets = list(aliases[normalized])
                    group = ImportGroup.objects.create(
                        batch=batch, title=title, normalized_title=normalized, action=action,
                        targets=targets, latest_date=session_date, likely_medley=medley,
                    )
                    groups[key] = group
                elif session_date and (not group.latest_date or session_date > group.latest_date):
                    group.latest_date = session_date
                    group.save(update_fields=["latest_date"])
                if order:
                    orders[order] += 1
                pending.append(ImportTrack(
                    batch=batch, folder=folder, group=group, external_id=item["id"],
                    filename=item["name"], mime_type=item["mimeType"], raw_prefix=prefix,
                    track_order=order, order_issue=issue, existing=already_exists,
                ))
            for track in pending:
                if track.track_order and orders[track.track_order] > 1:
                    track.order_issue = "repeated track number"
            ImportTrack.objects.bulk_create(pending)
    restore_deferred(batch.pk, user, fresh=True)
    return batch


@transaction.atomic
def apply_batch(batch_id, user):
    CatalogLock.objects.select_for_update().get(pk=1)
    batch = ImportBatch.objects.select_for_update().select_related("discovery").get(pk=batch_id, owner=user)
    if batch.status == ImportBatch.Status.APPLIED:
        return batch
    groups = list(batch.groups.all())
    if any(group.action == ImportGroup.Action.UNREVIEWED for group in groups):
        raise ImportProblem("Review or defer every group before applying the import.")
    root = batch.discovery.folder_id
    folders = {}
    existing_folders = {f.external_id: f for f in SourceFolder.objects.filter(provider=PROVIDER)}
    for staged in batch.folders.all():
        folder = existing_folders.get(staged.external_id)
        if folder is None:
            rehearsal = Rehearsal.objects.create(date=staged.inferred_date)
            folder = SourceFolder(provider=PROVIDER, external_id=staged.external_id, rehearsal=rehearsal)
        elif folder.rehearsal.provisional and folder.rehearsal.folders.count() == 1:
            folder.rehearsal.date = staged.inferred_date
            folder.rehearsal.save(update_fields=["date"])
        folder.root_id, folder.name, folder.year = root, staged.name, staged.year
        folder.inferred_date, folder.date_issue = staged.inferred_date, staged.date_issue
        folder.save()
        folders[staged.pk] = folder
    existing_tracks = {t.external_id: t for t in TrackSource.objects.filter(provider=PROVIDER).select_related("folder")}
    deferred_eligible = deferred_source_groups(batch)
    staged_tracks = list(batch.tracks.select_related("group", "folder"))
    seen = set()
    grouped_tracks = defaultdict(list)
    new_count = 0
    for staged in staged_tracks:
        seen.add(staged.external_id)
        if staged.group.action == ImportGroup.Action.DEFER:
            continue
        track = existing_tracks.get(staged.external_id)
        if track is None:
            track = TrackSource(provider=PROVIDER, external_id=staged.external_id)
            new_count += 1
            previous = None
        else:
            previous = {
                "filename": track.filename, "folder_id": track.folder.external_id,
                "mime_type": track.mime_type, "raw_prefix": track.raw_prefix,
                "track_order": track.track_order, "order_issue": track.order_issue,
                "missing": track.missing,
            }
        title, _, _, _ = parse_filename(staged.filename)
        track.folder = folders[staged.folder_id]
        track.filename, track.mime_type = staged.filename, staged.mime_type
        track.title, track.normalized_title = title, normalize(title)
        track.raw_prefix, track.track_order, track.order_issue = staged.raw_prefix, staged.track_order, staged.order_issue
        track.missing = False
        track.save()
        current = {
            "filename": track.filename, "folder_id": track.folder.external_id,
            "mime_type": track.mime_type, "raw_prefix": track.raw_prefix,
            "track_order": track.track_order, "order_issue": track.order_issue,
            "missing": track.missing,
        }
        if previous is not None and previous != current:
            ReviewEvent.objects.create(batch=batch, track=track, actor=user, action="source_updated", details={"before": previous, "after": current})
        grouped_tracks[staged.group_id].append((track, staged.external_id in existing_tracks))
    missing_tracks = [t for t in existing_tracks.values() if t.folder.root_id == root and t.external_id not in seen and not t.missing]
    missing = [track.pk for track in missing_tracks]
    for start in range(0, len(missing), 500):
        TrackSource.objects.filter(pk__in=missing[start:start + 500]).update(missing=True)
    ReviewEvent.objects.bulk_create([
        ReviewEvent(batch=batch, track=track, actor=user, action="source_missing")
        for track in missing_tracks
    ])
    created_songs = links = 0
    for group in groups:
        tracks = []
        for track, was_existing in grouped_tracks[group.pk]:
            if not was_existing or (
                group.action in (ImportGroup.Action.CREATE, ImportGroup.Action.LINK)
                and track.external_id in deferred_eligible
            ):
                tracks.append((track, was_existing))
            elif group.action in (ImportGroup.Action.CREATE, ImportGroup.Action.LINK):
                raise ImportProblem("A deferred source has changed since review. Refresh the draft and review its current associations.")
        if not tracks:
            continue
        targets = group.targets
        if group.action == ImportGroup.Action.CREATE:
            if not group.new_title.strip():
                raise ImportProblem("A new song needs a title.")
            song = Song.objects.create(title=group.new_title.strip())
            created_songs += 1
            targets = [song.pk]
        elif group.action == ImportGroup.Action.AUTO:
            current = set(SongAlias.objects.filter(normalized_title=group.normalized_title).values_list("song_id", flat=True))
            if current != set(targets):
                raise ImportProblem("An automatic alias is no longer unambiguous. Review this group again.")
        if group.action in (ImportGroup.Action.CREATE, ImportGroup.Action.LINK, ImportGroup.Action.AUTO):
            songs = {s.pk: s for s in Song.objects.filter(pk__in=targets)}
            if not targets or len(songs) != len(targets):
                raise ImportProblem("A selected song no longer exists or is duplicated.")
            for track, _ in tracks:
                for position, song_id in enumerate(targets, 1):
                    SongTrack.objects.create(song=songs[song_id], track=track, position=position if len(targets) > 1 else None, origin=group.action, approved_by=user)
                    ReviewEvent.objects.create(batch=batch, group=group, track=track, song=songs[song_id], actor=user, action="link", details={"reason": group.action})
                    links += 1
            if len(targets) == 1 and not group.likely_medley and group.action != ImportGroup.Action.AUTO:
                SongAlias.objects.get_or_create(song_id=targets[0], normalized_title=group.normalized_title, defaults={"title": group.title, "source": tracks[0][0], "approved_by": user})
    batch.status = ImportBatch.Status.APPLIED
    batch.applied_at = timezone.now()
    batch.summary = {"tracks": len(staged_tracks), "deferred": sum(track.group.action == ImportGroup.Action.DEFER for track in staged_tracks), "new_tracks": new_count, "new_songs": created_songs, "links": links, "missing": len(missing)}
    batch.save(update_fields=["status", "applied_at", "summary"])
    return batch
