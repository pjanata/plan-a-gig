from fractions import Fraction
from math import sqrt
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Count, F, Min, Sum
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_http_methods

from catalog.models import Song
from catalog.reporting import catalog_data
from gigs.forms import RatingForm
from gigs.models import BallotLock, Gig, Vote
from members.access import organizer_required


def _eligible_gig(pk, user, lock=False):
    if not lock:
        return get_object_or_404(Gig, pk=pk, eligible_members=user)
    gig = get_object_or_404(Gig.objects.select_for_update(), pk=pk)
    if not gig.eligible_members.filter(pk=user.pk).exists():
        raise Http404
    return gig


def _open(gig):
    return gig.voting_cutoff is not None and timezone.now() < gig.voting_cutoff


def _closed(gig):
    return gig.voting_cutoff is not None and timezone.now() >= gig.voting_cutoff


def _unvoted_ids(gig, member):
    candidates = set(gig.candidate_songs.values_list("pk", flat=True))
    voted = set(Vote.objects.filter(gig=gig, member=member, song_id__in=candidates).values_list("song_id", flat=True))
    return sorted(candidates - voted)


def _locked(gig, member):
    return BallotLock.objects.filter(gig=gig, member=member).exists()


def _progress(gig, member):
    candidates = gig.candidate_songs.all()
    total = candidates.count()
    rated = Vote.objects.filter(gig=gig, member=member, song__in=candidates).count()
    return {
        "total": total, "rated": rated, "remaining": total - rated,
        "percent": round(rated * 100 / total, 1) if total else 0,
    }


def _ballot_url(gig, data):
    params = {key: data.get(key, "") for key in ("q", "page") if data.get(key)}
    url = reverse("gig_ballot", args=[gig.pk])
    return f"{url}?{urlencode(params)}" if params else url


def _ballot_response(request, gig, error=None, draft_song=None, draft_rating=None):
    data = request.POST if request.method == "POST" else request.GET
    query = data.get("q", "").strip()
    candidate_ids = set(gig.candidate_songs.values_list("pk", flat=True))
    votes = dict(Vote.objects.filter(
        gig=gig, member=request.user, song_id__in=candidate_ids
    ).values_list("song_id", "rating"))
    rows = []
    for row in catalog_data():
        if row["id"] not in candidate_ids:
            continue
        row["rating"] = votes.get(row["id"])
        row["selected_rating"] = draft_rating if row["id"] == draft_song else row["rating"]
        row["error"] = error if row["id"] == draft_song else None
        if query.casefold() not in row["title"].casefold():
            continue
        rows.append(row)
    rows.sort(key=lambda row: (row["rating"] is not None, -row["rehearsals"], row["title"].casefold(), row["id"]))
    total = len(candidate_ids)
    rated = len(votes)
    return render(request, "gigs/ballot.html", {
        "gig": gig, "songs": rows, "query": query, "open": _open(gig),
        "locked": _locked(gig, request.user),
        "total": total, "rated": rated, "remaining": total - rated,
        "percent": round(rated * 100 / total, 1) if total else 0,
        "ratings": list(reversed(Vote.Rating.choices)), "error": error,
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def ballot(request, pk):
    gig = _eligible_gig(pk, request.user)
    if request.method == "POST":
        json_response = request.headers.get("Accept") == "application/json"
        try:
            song_id = int(request.POST.get("song_id", ""))
        except ValueError:
            if json_response:
                return JsonResponse({"error": "Invalid candidate song."}, status=400)
            return HttpResponseBadRequest("Invalid candidate song.")
        form = RatingForm(request.POST)
        draft = request.POST.get("rating")
        draft_rating = int(draft) if draft in {"0", "1", "2", "3", "4"} else None
        error = "Could not save your vote. Please try again."
        error_status = 400
        saved = False
        progress = {}
        try:
            with transaction.atomic():
                gig = _eligible_gig(pk, request.user, lock=True)
                if not gig.candidate_songs.filter(pk=song_id).exists():
                    if json_response:
                        return JsonResponse({"error": "This song is not a candidate for this gig."}, status=400)
                    return HttpResponseBadRequest("This song is not a candidate for this gig.")
                if _locked(gig, request.user):
                    error = "Your ballot is locked. Ask an organizer to unlock it."
                    error_status = 409
                elif not _open(gig):
                    error = "Voting is not open or the cutoff has passed. Your vote was not saved."
                    error_status = 409
                elif not form.is_valid():
                    error = "Choose a rating from 0 to 4. Your vote was not saved."
                else:
                    Vote.objects.update_or_create(
                        gig=gig, member=request.user, song_id=song_id,
                        defaults={"rating": form.cleaned_data["rating"]},
                    )
                    if json_response:
                        progress = _progress(gig, request.user)
                    saved = True
        except (IntegrityError, OperationalError):
            saved = False
            error = "Could not save your vote because of a database error. Please try again."
            error_status = 503
        if saved:
            if json_response:
                return JsonResponse({"song_id": song_id, "rating": form.cleaned_data["rating"], **progress})
            messages.success(request, "Vote saved.")
            return redirect(_ballot_url(gig, request.POST))
        if json_response:
            return JsonResponse({"error": error}, status=error_status)
        if _closed(gig):
            messages.error(request, error)
            return redirect("gig_results", pk=pk)
        return _ballot_response(request, gig, error=error, draft_song=song_id, draft_rating=draft_rating)
    if _closed(gig):
        return redirect("gig_results", pk=pk)
    return _ballot_response(request, gig)


@login_required
@never_cache
@require_http_methods(["GET"])
@transaction.atomic
def results(request, pk):
    gig = _eligible_gig(pk, request.user, lock=True)
    if not _closed(gig):
        raise Http404

    candidates = set(gig.candidate_songs.values_list("pk", flat=True))
    votes = {
        row["song_id"]: row
        for row in Vote.objects.filter(
            gig=gig, member__in=gig.eligible_members.all(), song_id__in=candidates
        ).values("song_id").annotate(
            count=Count("pk"), total=Sum("rating"), minimum=Min("rating"),
            sum_squares=Sum(F("rating") * F("rating")),
        )
    }
    rows = []
    for song in gig.candidate_songs.all():
        aggregate = votes.get(song.pk)
        if aggregate:
            average = Fraction(aggregate["total"], aggregate["count"])
            variance = Fraction(aggregate["sum_squares"], aggregate["count"]) - average ** 2
        else:
            average = variance = None
        rows.append({
            "id": song.pk, "title": song.title, "song_url": reverse("song_page", args=[song.pk]),
            "count": aggregate["count"] if aggregate else 0, "average": average,
            "variance": variance, "has_zero": aggregate is not None and aggregate["minimum"] == 0,
        })
    rows.sort(key=lambda row: (
        row["average"] is None,
        -row["average"] if row["average"] is not None else 0,
        row["variance"] if row["variance"] is not None else 0,
        row["title"].casefold(),
        row["title"],
        row["id"],
    ))
    for row in rows:
        row["standard_deviation"] = sqrt(float(row["variance"])) if row["variance"] is not None else None
        if row["average"] is not None:
            row["average"] = float(row["average"])
    return render(request, "gigs/results.html", {"gig": gig, "songs": rows})


@login_required
@never_cache
@require_POST
def bulk_review(request, pk):
    gig = _eligible_gig(pk, request.user)
    form = RatingForm(request.POST)
    if _locked(gig, request.user):
        messages.error(request, "Your ballot is locked. Ask an organizer to unlock it.")
        return redirect("gig_ballot", pk=pk)
    if not _open(gig):
        messages.error(request, "Voting is not open or the cutoff has passed.")
        return redirect("gig_ballot", pk=pk)
    if not form.is_valid():
        messages.error(request, "Choose a rating from 0 to 4 before continuing.")
        return redirect("gig_ballot", pk=pk)
    missing = _unvoted_ids(gig, request.user)
    if not missing:
        messages.info(request, "There are no unvoted candidates.")
        return redirect("gig_ballot", pk=pk)
    rating = form.cleaned_data["rating"]
    token = signing.dumps(
        {"gig": gig.pk, "member": request.user.pk, "rating": rating, "songs": missing},
        salt="bulk-votes",
    )
    return render(request, "gigs/bulk_confirm.html", {
        "gig": gig, "rating": rating, "label": Vote.Rating(rating).label,
        "count": len(missing), "token": token,
        "songs": Song.objects.filter(pk__in=missing).order_by("title", "pk"),
    })


@login_required
@never_cache
@require_POST
def bulk_confirm(request, pk):
    gig = _eligible_gig(pk, request.user)
    saved_count = 0
    try:
        data = signing.loads(request.POST.get("token", ""), salt="bulk-votes")
    except signing.BadSignature:
        return HttpResponseBadRequest("Invalid bulk vote confirmation.")
    if (
        not isinstance(data, dict) or data.get("gig") != gig.pk
        or data.get("member") != request.user.pk or data.get("rating") not in Vote.Rating.values
        or not isinstance(data.get("songs"), list)
    ):
        return HttpResponseBadRequest("Invalid bulk vote confirmation.")
    try:
        with transaction.atomic():
            gig = _eligible_gig(pk, request.user, lock=True)
            missing = _unvoted_ids(gig, request.user)
            if _locked(gig, request.user):
                messages.error(request, "Your ballot is locked. No votes were saved.")
            elif not _open(gig):
                messages.error(request, "Voting is not open or the cutoff has passed. No votes were saved.")
            elif missing != data["songs"] or not missing:
                messages.error(request, "The unvoted candidates changed. Review the updated ballot before trying again.")
            else:
                Vote.objects.bulk_create(
                    Vote(gig=gig, member=request.user, song_id=song_id, rating=data["rating"])
                    for song_id in missing
                )
                saved_count = len(missing)
    except (IntegrityError, OperationalError):
        saved_count = 0
        messages.error(request, "Could not save the bulk votes because of a database error. Please try again.")
    if saved_count:
        messages.success(request, f"Saved {saved_count} votes.")
    return redirect("gig_ballot", pk=pk)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def lock_ballot(request, pk):
    gig = _eligible_gig(pk, request.user)
    if request.method == "POST":
        locked = False
        try:
            with transaction.atomic():
                gig = _eligible_gig(pk, request.user, lock=True)
                if _locked(gig, request.user):
                    messages.info(request, "Your ballot is already locked.")
                elif not gig.candidate_songs.exists() or _unvoted_ids(gig, request.user):
                    messages.error(request, "Rate every current candidate before locking your ballot.")
                else:
                    BallotLock.objects.create(gig=gig, member=request.user)
                    locked = True
        except (IntegrityError, OperationalError):
            locked = False
            messages.error(request, "Could not lock your ballot because of a database error. Please try again.")
        if locked:
            messages.success(request, "Your ballot is locked.")
        return redirect("gig_ballot", pk=pk)
    if _locked(gig, request.user):
        messages.info(request, "Your ballot is already locked.")
        return redirect("gig_ballot", pk=pk)
    if not gig.candidate_songs.exists() or _unvoted_ids(gig, request.user):
        messages.error(request, "Rate every current candidate before locking your ballot.")
        return redirect("gig_ballot", pk=pk)
    return render(request, "gigs/lock_confirm.html", {"gig": gig})


@organizer_required
@never_cache
@require_POST
def unlock_ballot(request, pk, member_id):
    try:
        with transaction.atomic():
            gig = get_object_or_404(Gig.objects.select_for_update(), pk=pk)
            member = get_object_or_404(gig.eligible_members, pk=member_id)
            deleted, _ = BallotLock.objects.filter(gig=gig, member=member).delete()
    except (IntegrityError, OperationalError):
        messages.error(request, "Could not unlock the ballot because of a database error. Please try again.")
    else:
        if deleted:
            messages.success(request, f"Unlocked the ballot for {member.get_username()}.")
        else:
            messages.info(request, "That ballot is not locked.")
    return redirect("gig_voting_status", pk=pk)


@organizer_required
@never_cache
@require_http_methods(["GET"])
def voting_status(request, pk):
    gig = get_object_or_404(Gig, pk=pk)
    total = gig.candidate_songs.count()
    counts = dict(Vote.objects.filter(
        gig=gig, song__in=gig.candidate_songs.all()
    ).values_list("member_id").annotate(count=Count("pk")))
    locked_ids = set(gig.ballot_locks.values_list("member_id", flat=True))
    members = [
        {"user": user, "rated": counts.get(user.pk, 0), "complete": total > 0 and counts.get(user.pk, 0) == total,
         "locked": user.pk in locked_ids}
        for user in gig.eligible_members.order_by("username", "pk")
    ]
    return render(request, "gigs/voting_status.html", {"gig": gig, "members": members, "total": total})
