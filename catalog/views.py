from collections import Counter, defaultdict
from types import SimpleNamespace
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Count
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from catalog.forms import AttachForm, ReviewForm, SongTitleForm
from catalog.corrections import bulk_sources, delete_song, unattached_candidate_counts, unattached_candidates
from catalog.importing import ImportProblem, apply_batch, normalize, restore_deferred, stage_discovery, suggestions
from catalog.models import CatalogLock, ImportBatch, ImportGroup, ImportTrack, ReviewEvent, Song, SongAlias, SongTrack, TrackSource
from catalog.reporting import catalog_data
from drive.models import DiscoveryJob
from members.access import is_organizer, organizer_required


def preview_groups(batch):
    groups = list(batch.groups.annotate(track_count=Count("tracks")).order_by("-latest_date", "title", "pk"))
    kept = [group for group in groups if group.action == ImportGroup.Action.KEEP and not group.likely_medley]
    if len(kept) < 2:
        return groups, {}

    staged_ids = batch.tracks.filter(group__action=ImportGroup.Action.KEEP).values("external_id")
    origins = {}
    events = ReviewEvent.objects.filter(
        action="link", group__isnull=False, batch__owner=batch.owner,
        batch__status=ImportBatch.Status.APPLIED,
        batch__discovery__folder_id=batch.discovery.folder_id,
        track__provider="google_drive", track__external_id__in=staged_ids,
    ).order_by("-created_at", "-pk").values_list("track__external_id", "group_id")
    for external_id, group_id in events:
        origins.setdefault(external_id, group_id)

    associations = defaultdict(list)
    for external_id, song_id, position in SongTrack.objects.filter(
        track__provider="google_drive", track__external_id__in=staged_ids,
    ).values_list("track__external_id", "song_id", "position").order_by("song_id"):
        associations[external_id].append((song_id, position))

    keys_by_group = defaultdict(set)
    for group_id, external_id in batch.tracks.filter(
        group__action=ImportGroup.Action.KEEP
    ).values_list("group_id", "external_id"):
        origin = origins.get(external_id)
        linked_songs = associations.get(external_id)
        keys_by_group[group_id].add((origin, tuple(linked_songs)) if origin and linked_songs else None)

    representatives = {}
    members = {}
    result = []
    for group in groups:
        keys = keys_by_group[group.pk]
        if group.action != ImportGroup.Action.KEEP or group.likely_medley or len(keys) != 1 or None in keys:
            result.append(group)
            continue
        key = (group.normalized_title, next(iter(keys)))
        representative = representatives.get(key)
        if representative is None:
            representatives[key] = group
            members[group.pk] = [group.pk]
            result.append(group)
        else:
            representative.track_count += group.track_count
            members[representative.pk].append(group.pk)
    member_lookup = {group_id: ids for ids in members.values() for group_id in ids}
    return result, member_lookup


def review_redirect(request, view_name, **kwargs):
    response = redirect(view_name, **kwargs)
    params = {}
    page = request.GET.get("page", "")
    if page.isascii() and page.isdecimal() and len(page) <= 9 and int(page) > 0:
        params["page"] = page
    if request.GET.get("deferred") == "1":
        params["deferred"] = "1"
    if params:
        response["Location"] += "?" + urlencode(params)
    return response


@organizer_required
@never_cache
@require_POST
def stage(request, job_id):
    job = get_object_or_404(DiscoveryJob, pk=job_id, owner=request.user)
    try:
        batch = stage_discovery(job.pk, request.user)
    except ImportProblem as exc:
        messages.error(request, str(exc))
        return redirect("discovery_detail", job_id=job.pk)
    except (IntegrityError, OperationalError):
        messages.error(request, "Could not stage discovery because of a database conflict. Please retry.")
        return redirect("discovery_detail", job_id=job.pk)
    return redirect("import_detail", batch_id=batch.pk)


@organizer_required
@never_cache
@require_http_methods(["GET"])
def import_detail(request, batch_id):
    batch = get_object_or_404(ImportBatch.objects.select_related("discovery"), pk=batch_id, owner=request.user)
    groups, _ = preview_groups(batch)
    counts = Counter(group.action for group in groups)
    deferred_only = request.GET.get("deferred") == "1"
    if deferred_only:
        groups = [group for group in groups if group.action == ImportGroup.Action.DEFER]
    page = Paginator(groups, 40).get_page(request.GET.get("page"))
    duplicate_dates = (batch.folders.filter(inferred_date__isnull=False).values("inferred_date")
                       .annotate(total=Count("id")).filter(total__gt=1).order_by("inferred_date"))
    staged = {track.external_id: track for track in batch.tracks.select_related("folder", "group")}
    current = list(TrackSource.objects.filter(provider="google_drive").select_related("folder"))
    current_by_id = {track.external_id: track for track in current}
    missing = [track for track in current if track.folder.root_id == batch.discovery.folder_id and track.external_id not in staged and not track.missing]
    changed = [
        track for external_id, track in staged.items()
        if track.group.action != ImportGroup.Action.DEFER and external_id in current_by_id
        and (track.filename != current_by_id[external_id].filename
             or track.folder.external_id != current_by_id[external_id].folder.external_id)
    ]
    return render(request, "catalog/import_detail.html", {
        "batch": batch, "page": page, "counts": counts, "duplicate_dates": duplicate_dates,
        "staged_count": len(staged),
        "new_count": sum(key not in current_by_id and track.group.action != ImportGroup.Action.DEFER for key, track in staged.items()),
        "changed": changed[:50], "changed_count": len(changed),
        "missing": missing[:50], "missing_count": len(missing),
        "deferred_only": deferred_only,
        "has_previous_deferrals": ImportTrack.objects.filter(
            batch__owner=request.user, batch__discovery__folder_id=batch.discovery.folder_id,
            batch__status=ImportBatch.Status.APPLIED, group__action=ImportGroup.Action.DEFER,
        ).exists(),
    })


@organizer_required
@never_cache
@require_http_methods(["GET", "POST"])
def review_group(request, batch_id, group_id):
    batch = get_object_or_404(ImportBatch, pk=batch_id, owner=request.user)
    group = get_object_or_404(ImportGroup, pk=group_id, batch=batch)
    if batch.status != ImportBatch.Status.DRAFT:
        raise Http404
    initial = {"action": group.action if group.action in ("link", "create", "defer") else "defer", "new_title": group.new_title or group.title}
    for index, target in enumerate(group.targets[:3], 1):
        initial[f"song{index}"] = target
    initial["additional_song_ids"] = ", ".join(str(target) for target in group.targets[3:])
    form = ReviewForm(request.POST or None, initial=initial)
    aliases = list(SongAlias.objects.select_related("song").all())
    aliases.extend(SimpleNamespace(song=song, song_id=song.pk, title=song.title) for song in Song.objects.all())
    candidates = suggestions(group.title, aliases)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            CatalogLock.objects.select_for_update().get(pk=1)
            locked = ImportBatch.objects.select_for_update().get(pk=batch.pk, owner=request.user)
            if locked.status != ImportBatch.Status.DRAFT:
                messages.error(request, "This import has already been applied.")
                return review_redirect(request, "import_detail", batch_id=batch.pk)
            selected = form.cleaned_data["songs"]
            if Song.objects.filter(pk__in=[song.pk for song in selected]).count() != len(selected):
                messages.error(request, "A selected song no longer exists. Review this group again.")
                return review_redirect(request, "review_group", batch_id=batch.pk, group_id=group.pk)
            group = ImportGroup.objects.select_for_update().get(pk=group.pk, batch=locked)
            group.action = form.cleaned_data["action"]
            group.new_title = form.cleaned_data["new_title"]
            group.targets = [song.pk for song in form.cleaned_data["songs"]]
            group.save(update_fields=["action", "new_title", "targets"])
            ReviewEvent.objects.create(batch=batch, group=group, actor=request.user, action="review", details={
                "decision": group.action, "new_title": group.new_title, "targets": group.targets,
                "suggestions": [{"song_id": candidate["song"].pk, "title": candidate["song"].title,
                                 "score": candidate["score"], "reason": candidate["reason"]} for candidate in candidates],
            })
        return review_redirect(request, "import_detail", batch_id=batch.pk)
    group_ids = [group.pk]
    if group.action == ImportGroup.Action.KEEP:
        _, members = preview_groups(batch)
        group_ids = members.get(group.pk, group_ids)
    tracks = batch.tracks.filter(group_id__in=group_ids).select_related("folder").order_by("-folder__inferred_date", "filename")
    return render(request, "catalog/review_group.html", {"batch": batch, "group": group, "tracks": tracks, "form": form, "candidates": candidates})


@organizer_required
@never_cache
@require_POST
def split_track(request, batch_id, track_id):
    with transaction.atomic():
        batch = get_object_or_404(ImportBatch.objects.select_for_update(), pk=batch_id, owner=request.user, status=ImportBatch.Status.DRAFT)
        track = get_object_or_404(ImportTrack.objects.select_related("group"), pk=track_id, batch=batch)
        old = track.group
        if old.action == ImportGroup.Action.KEEP:
            messages.error(request, "Use the catalog or orphan page to change an imported source.")
            return review_redirect(request, "review_group", batch_id=batch.pk, group_id=old.pk)
        if old.tracks.count() > 1:
            group = ImportGroup.objects.create(batch=batch, title=old.title, normalized_title=old.normalized_title, latest_date=track.folder.inferred_date, likely_medley=old.likely_medley)
            track.group = group
            track.save(update_fields=["group"])
            ReviewEvent.objects.create(batch=batch, group=group, actor=request.user, action="split", details={"file_id": track.external_id})
            return review_redirect(request, "review_group", batch_id=batch.pk, group_id=group.pk)
    return review_redirect(request, "review_group", batch_id=batch_id, group_id=track.group_id)


@organizer_required
@never_cache
@require_POST
def defer_unreviewed(request, batch_id):
    with transaction.atomic():
        batch = get_object_or_404(ImportBatch.objects.select_for_update(), pk=batch_id, owner=request.user, status=ImportBatch.Status.DRAFT)
        count = batch.groups.filter(action=ImportGroup.Action.UNREVIEWED).update(action=ImportGroup.Action.DEFER)
        ReviewEvent.objects.create(batch=batch, actor=request.user, action="defer_unreviewed", details={"groups": count})
    return redirect("import_detail", batch_id=batch.pk)


@organizer_required
@never_cache
@require_POST
def restore_review(request, batch_id):
    get_object_or_404(ImportBatch, pk=batch_id, owner=request.user, status=ImportBatch.Status.DRAFT)
    try:
        count = restore_deferred(batch_id, request.user)
    except ImportBatch.DoesNotExist:
        messages.error(request, "This import has already been applied.")
        return redirect("import_detail", batch_id=batch_id)
    except (IntegrityError, OperationalError):
        messages.error(request, "Could not restore deferred groups because of a database conflict. Please retry.")
        return redirect("import_detail", batch_id=batch_id)
    messages.info(request, f"Restored {count} deferred sources for review. Existing catalog records were not deleted.")
    response = redirect("import_detail", batch_id=batch_id)
    response["Location"] += "?deferred=1"
    return response


@organizer_required
@never_cache
@require_POST
def commit(request, batch_id):
    get_object_or_404(ImportBatch, pk=batch_id, owner=request.user)
    try:
        apply_batch(batch_id, request.user)
    except ImportProblem as exc:
        messages.error(request, str(exc))
    except (IntegrityError, OperationalError):
        messages.error(request, "The import encountered a database conflict and was rolled back. Please retry.")
    return redirect("import_detail", batch_id=batch_id)


@login_required
@never_cache
@require_http_methods(["GET"])
def song_list(request):
    return render(request, "catalog/song_list.html", {
        "catalog_data": catalog_data(organizer=is_organizer(request.user)),
    })


@organizer_required
@never_cache
@require_http_methods(["GET"])
def song_candidates(request):
    try:
        counts = unattached_candidate_counts(list(Song.objects.all()), request.user)
    except OperationalError:
        return JsonResponse({"error": "Candidate matching is temporarily unavailable. Please retry."}, status=503)
    return JsonResponse({"counts": counts})


@login_required
@never_cache
@require_http_methods(["GET"])
def song_frequency(request):
    return render(request, "catalog/song_frequency.html", {"catalog_data": catalog_data()})


@login_required
@never_cache
@require_http_methods(["GET"])
def song_page(request, song_id):
    song = get_object_or_404(Song, pk=song_id)
    if is_organizer(request.user):
        return redirect("song_detail", song_id=song.pk)
    rehearsal_count = song.sources.values("folder__rehearsal_id").distinct().count()
    return render(request, "catalog/song_page.html", {
        "song": song, "rehearsal_count": rehearsal_count,
        "links": associated_sources(song),
    })


def associated_sources(song):
    return song.song_tracks.select_related("track__folder").order_by(
        "-track__folder__year", "-track__folder__inferred_date",
        "track__track_order", "track__filename",
    )


@organizer_required
@never_cache
@require_http_methods(["GET", "POST"])
def song_detail(request, song_id):
    song = get_object_or_404(Song, pk=song_id)
    candidates_only = request.GET.get("candidates") == "1"
    if request.method == "POST" and "source_action" in request.POST:
        try:
            count = bulk_sources(song, request.user, request.POST["source_action"], request.POST.getlist("sources"))
        except ImportProblem as exc:
            messages.error(request, str(exc))
            if not Song.objects.filter(pk=song.pk).exists():
                return redirect("song_list")
        except (IntegrityError, OperationalError):
            messages.error(request, "The source changes encountered a database conflict and were rolled back. Please retry.")
        else:
            messages.success(request, f"Updated {count} selected sources.")
        response = redirect("song_detail", song_id=song.pk)
        if candidates_only:
            response["Location"] += "?candidates=1"
        return response
    form = SongTitleForm(request.POST or None, initial={"title": song.title})
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            song = get_object_or_404(Song.objects.select_for_update(), pk=song.pk)
            previous = song.title
            song.title = form.cleaned_data["title"]
            song.save(update_fields=["title"])
            ReviewEvent.objects.create(song=song, actor=request.user, action="rename", details={"before": previous, "after": song.title})
        response = redirect("song_detail", song_id=song.pk)
        if candidates_only:
            response["Location"] += "?candidates=1"
        return response
    links = associated_sources(song)
    rehearsal_count = song.sources.values("folder__rehearsal_id").distinct().count()
    return render(request, "catalog/song_detail.html", {
        "song": song, "links": [] if candidates_only else links, "form": form,
        "rehearsal_count": rehearsal_count, "candidates": unattached_candidates(song, request.user),
        "candidates_only": candidates_only,
    })


@organizer_required
@never_cache
@require_http_methods(["GET", "POST"])
def song_delete(request, song_id):
    song = get_object_or_404(Song, pk=song_id)
    if request.method == "POST":
        try:
            title, reset_count = delete_song(song_id, request.user)
        except Song.DoesNotExist:
            messages.error(request, "This song no longer exists.")
            return redirect("song_list")
        except ImportProblem as exc:
            messages.error(request, str(exc))
        except (IntegrityError, OperationalError):
            messages.error(request, "The song could not be deleted because of a database conflict. Please retry.")
        else:
            messages.success(request, f'Deleted "{title}". {reset_count} draft groups need review.')
            return redirect("song_list")
    return render(request, "catalog/song_confirm_delete.html", {"song": song})


@organizer_required
@never_cache
@require_POST
def detach(request, song_id, track_id):
    with transaction.atomic():
        CatalogLock.objects.select_for_update().get(pk=1)
        link = get_object_or_404(SongTrack.objects.select_for_update(), song_id=song_id, track_id=track_id)
        ReviewEvent.objects.create(song=link.song, track=link.track, actor=request.user, action="detach", details={"position": link.position})
        link.delete()
    return redirect("song_detail", song_id=song_id)


@login_required
@never_cache
@require_http_methods(["GET"])
def orphan_list(request):
    tracks = TrackSource.objects.filter(song_tracks__isnull=True).select_related("folder").order_by(
        "-folder__inferred_date", "filename", "pk"
    )
    organizer = is_organizer(request.user)
    orphans = []
    for track in tracks:
        row = {
            "id": track.pk, "title": track.filename, "year": track.folder.year,
            "folder": track.folder.name, "missing": track.missing,
        }
        if organizer:
            row["attach_url"] = reverse("orphan_attach", args=[track.pk])
        orphans.append(row)
    return render(request, "catalog/orphans.html", {"orphans": orphans})


@organizer_required
@never_cache
@require_http_methods(["GET", "POST"])
def attach(request, track_id):
    track = get_object_or_404(TrackSource.objects.select_related("folder"), pk=track_id)
    form = AttachForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            CatalogLock.objects.select_for_update().get(pk=1)
            track = TrackSource.objects.select_for_update().get(pk=track.pk)
            if track.song_tracks.exists():
                messages.error(request, "This source is no longer an orphan.")
                return redirect("orphan_list")
            song = form.cleaned_data["song"]
            if song and not Song.objects.filter(pk=song.pk).exists():
                messages.error(request, "The selected song no longer exists. Choose another song.")
                return redirect("orphan_attach", track_id=track.pk)
            song = song or Song.objects.create(title=form.cleaned_data["new_title"].strip())
            SongTrack.objects.create(song=song, track=track, origin="manual", approved_by=request.user)
            SongAlias.objects.get_or_create(song=song, normalized_title=normalize(track.title), defaults={"title": track.title, "source": track, "approved_by": request.user})
            ReviewEvent.objects.create(song=song, track=track, actor=request.user, action="attach")
        return redirect("song_detail", song_id=song.pk)
    return render(request, "catalog/attach.html", {"track": track, "form": form})

