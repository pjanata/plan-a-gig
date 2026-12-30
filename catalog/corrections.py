from collections import Counter, defaultdict
from types import SimpleNamespace

from django.db import transaction
from django.db.models import F, Subquery, Window
from django.db.models.functions import RowNumber

from catalog.importing import MEDLEY, PROVIDER, ImportProblem, normalize, parse_filename, suggestions
from catalog.models import (
    CatalogLock, ImportBatch, ImportGroup, ImportTrack, Rehearsal, ReviewEvent,
    Song, SongAlias, SongTrack, SourceFolder, TrackSource,
)
from drive.models import DiscoveryJob
from gigs.models import Vote


def unattached_sources(user):
    rows = []
    sources = list(TrackSource.objects.select_related("folder").all())
    existing = {(track.provider, track.external_id) for track in sources}
    attached = set(SongTrack.objects.values_list("track_id", flat=True))
    for track in sources:
        if track.pk in attached or MEDLEY.search(track.title):
            continue
        rows.append({"token": f"source:{track.pk}", "track": track, "title": track.title, "staged": False})

    latest = ImportTrack.objects.filter(
        batch__owner=user,
        batch__discovery__status=DiscoveryJob.Status.SUCCEEDED,
    ).annotate(
        latest_rank=Window(
            expression=RowNumber(),
            partition_by=[F("external_id")],
            order_by=[F("batch__created_at").desc(), F("pk").desc()],
        )
    ).filter(latest_rank=1).values("pk")
    staged = ImportTrack.objects.filter(
        pk__in=Subquery(latest),
        group__action=ImportGroup.Action.DEFER,
    ).select_related("folder", "batch__discovery", "group").defer(
        "batch__discovery__result"
    ).order_by("-batch__created_at", "-pk")
    for track in staged:
        key = (PROVIDER, track.external_id)
        if key in existing:
            continue
        title, _, _, _ = parse_filename(track.filename)
        if track.group.likely_medley or MEDLEY.search(title):
            continue
        rows.append({"token": f"staged:{track.pk}", "track": track, "title": title, "staged": True})
    return rows


def candidate_matches(title, aliases):
    matches = {
        candidate["song"].pk: candidate
        for candidate in suggestions(title, aliases, limit=len({alias.song_id for alias in aliases}))
    }
    normalized = normalize(title)
    for alias in aliases:
        if normalize(alias.title) == normalized:
            matches[alias.song_id] = {"song": alias.song, "score": 100, "reason": "exact title or approved alias"}
    return matches


def unattached_candidates(song, user):
    aliases = list(song.aliases.select_related("song"))
    aliases.append(SimpleNamespace(song=song, song_id=song.pk, title=song.title))
    matches = {}
    rows = []
    for row in unattached_sources(user):
        title = row["title"]
        if title not in matches:
            matches[title] = candidate_matches(title, aliases).get(song.pk)
        if matches[title]:
            rows.append({**row, "match": matches[title]})
    return sorted(rows, key=lambda row: (-row["match"]["score"], row["track"].filename.casefold(), row["token"]))


def unattached_candidate_counts(songs, user):
    if not songs:
        return {}
    aliases = list(SongAlias.objects.filter(song_id__in=[song.pk for song in songs]).select_related("song"))
    aliases.extend(SimpleNamespace(song=song, song_id=song.pk, title=song.title) for song in songs)
    counts = defaultdict(int)
    titles = Counter(row["title"] for row in unattached_sources(user))
    for title, count in titles.items():
        for song_id, match in candidate_matches(title, aliases).items():
            if match["score"] > 70:
                counts[song_id] += count
    return counts


def materialize_source(staged):
    folder = SourceFolder.objects.filter(provider=PROVIDER, external_id=staged.folder.external_id).first()
    if folder is None:
        folder = SourceFolder.objects.create(
            provider=PROVIDER, external_id=staged.folder.external_id,
            root_id=staged.batch.discovery.folder_id, name=staged.folder.name,
            year=staged.folder.year, inferred_date=staged.folder.inferred_date,
            date_issue=staged.folder.date_issue,
            rehearsal=Rehearsal.objects.create(date=staged.folder.inferred_date),
        )
    title, _, _, _ = parse_filename(staged.filename)
    return TrackSource.objects.create(
        provider=PROVIDER, external_id=staged.external_id, folder=folder,
        filename=staged.filename, mime_type=staged.mime_type, title=title,
        normalized_title=normalize(title), raw_prefix=staged.raw_prefix,
        track_order=staged.track_order, order_issue=staged.order_issue,
    )


@transaction.atomic
def delete_song(song_id, user):
    CatalogLock.objects.select_for_update().get(pk=1)
    song = Song.objects.select_for_update().get(pk=song_id)
    if song.song_tracks.exists():
        raise ImportProblem("Remove all recording associations before deleting this song.")
    if song.candidate_gigs.exists() or Vote.objects.filter(song=song).exists():
        raise ImportProblem("This song is referenced by a gig or vote and cannot be deleted.")

    list(ImportBatch.objects.select_for_update().filter(
        status=ImportBatch.Status.DRAFT,
    ).values_list("pk", flat=True))
    groups = ImportGroup.objects.filter(batch__status=ImportBatch.Status.DRAFT).only(
        "pk", "targets", "rejected_targets",
    )
    affected = []
    for group in groups.iterator(chunk_size=2000):
        if song_id in group.targets or song_id in group.rejected_targets:
            affected.append(group.pk)
    for start in range(0, len(affected), 500):
        ImportGroup.objects.filter(pk__in=affected[start:start + 500]).update(
            action=ImportGroup.Action.UNREVIEWED, targets=[], rejected_targets=[], new_title="",
        )

    title = song.title
    song.aliases.all().delete()
    song.delete()
    ReviewEvent.objects.create(
        actor=user, action="delete_song",
        details={"song_id": song_id, "title": title, "reset_draft_groups": len(affected)},
    )
    return title, len(affected)


@transaction.atomic
def bulk_sources(song, user, action, tokens):
    CatalogLock.objects.select_for_update().get(pk=1)
    if not Song.objects.filter(pk=song.pk).exists():
        raise ImportProblem("This song no longer exists.")
    if action not in ("attach", "detach") or not tokens:
        raise ImportProblem("Choose an action and at least one source.")
    tokens = set(tokens)
    if action == "detach":
        links = list(SongTrack.objects.filter(song=song).select_related("track"))
        selected = [link for link in links if f"source:{link.track_id}" in tokens]
        if len(selected) != len(tokens):
            raise ImportProblem("Select only sources currently attached to this song. No changes were made.")
        for link in selected:
            ReviewEvent.objects.create(song=song, track=link.track, actor=user, action="detach", details={"position": link.position})
            link.delete()
    else:
        candidates = {row["token"]: row for row in unattached_candidates(song, user)}
        if not tokens.issubset(candidates):
            raise ImportProblem("A selection is no longer an unattached candidate. Refresh and select candidates again. No changes were made.")
        for token in sorted(tokens):
            row = candidates[token]
            staged = row["track"] if row["staged"] else None
            track = materialize_source(staged) if staged else row["track"]
            SongTrack.objects.create(song=song, track=track, origin="manual", approved_by=user)
            SongAlias.objects.get_or_create(
                song=song, normalized_title=normalize(track.title),
                defaults={"title": track.title, "source": track, "approved_by": user},
            )
            ReviewEvent.objects.create(
                song=song, track=track, actor=user, action="attach",
                batch=staged.batch if staged else None, group=staged.group if staged else None,
                details={"score": row["match"]["score"], "reason": row["match"]["reason"], "bulk": True},
            )
    return len(tokens)
