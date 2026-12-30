from django.contrib import messages
from django.core import signing
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from catalog.models import CatalogLock, Song
from catalog.reporting import catalog_data
from gigs.forms import GigForm, GigSongForm
from gigs.models import Gig
from members.access import organizer_required


@organizer_required
def gig_list(request):
    return render(request, "gigs/gig_list.html", {"gigs": Gig.objects.order_by("name", "pk")})


@organizer_required
def gig_create(request):
    form = GigForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            CatalogLock.objects.select_for_update().get(pk=1)
            gig = form.save()
            gig.candidate_songs.set(Song.objects.all())
        messages.success(request, "Gig created.")
        return redirect("gig_edit", pk=gig.pk)
    return render(request, "gigs/gig_form.html", {"form": form, "gig": None})


@organizer_required
def gig_edit(request, pk):
    gig = get_object_or_404(Gig, pk=pk)
    if request.method == "POST":
        with transaction.atomic():
            gig = get_object_or_404(Gig.objects.select_for_update(), pk=pk)
            form = GigForm(request.POST, instance=gig)
            if form.is_valid():
                form.save()
                messages.success(request, "Gig changes saved.")
                return redirect("gig_edit", pk=gig.pk)
    else:
        form = GigForm(instance=gig)
    return render(request, "gigs/gig_form.html", {"form": form, "gig": gig})


@organizer_required
@never_cache
@require_http_methods(["GET", "POST"])
def gig_songs(request, pk):
    gig = get_object_or_404(Gig, pk=pk)
    current_ids = sorted(gig.candidate_songs.values_list("pk", flat=True))
    revision = signing.dumps({"gig": gig.pk, "songs": current_ids}, salt="gig-songs")
    form = GigSongForm(
        request.POST if request.method == "POST" else None,
        initial={"songs": current_ids, "revision": revision},
    )
    if request.method == "POST" and form.is_valid():
        try:
            previous = signing.loads(form.cleaned_data["revision"], salt="gig-songs")
        except signing.BadSignature:
            previous = None
        with transaction.atomic():
            CatalogLock.objects.select_for_update().get(pk=1)
            locked_gig = Gig.objects.select_for_update().get(pk=gig.pk)
            current_ids = sorted(locked_gig.candidate_songs.values_list("pk", flat=True))
            selected_songs = list(form.cleaned_data["songs"])
            if previous != {"gig": gig.pk, "songs": current_ids}:
                form.add_error(None, "The song selection changed or the form expired. Reload the page before saving.")
            elif Song.objects.filter(pk__in=[song.pk for song in selected_songs]).count() != len(selected_songs):
                form.add_error(None, "A selected song no longer exists. Reload the page before saving.")
            else:
                locked_gig.candidate_songs.set(selected_songs)
                messages.success(request, "Candidate songs saved.")
                return redirect("gig_songs", pk=gig.pk)

    selected_ids = (
        set(request.POST.getlist("songs"))
        if request.method == "POST"
        else {str(pk) for pk in current_ids}
    )
    rows = catalog_data()
    for row in rows:
        row["selected"] = str(row["id"]) in selected_ids
    return render(request, "gigs/gig_songs.html", {"gig": gig, "form": form, "catalog_data": rows})
