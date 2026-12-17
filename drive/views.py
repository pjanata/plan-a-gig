from functools import partial

from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from catalog.importing import is_audio
from drive.forms import DiscoveryForm
from drive.models import DiscoveryJob
from drive.worker_launch import ensure_worker_started
from members.access import organizer_required


@organizer_required
@never_cache
@require_http_methods(["GET", "POST"])
def discovery_index(request):
    form = DiscoveryForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        job = DiscoveryJob.objects.create(
            owner=request.user, folder_id=form.cleaned_data["folder_url"]
        )
        transaction.on_commit(partial(ensure_worker_started, job.pk))
        return redirect("discovery_detail", job_id=job.pk)
    jobs = DiscoveryJob.objects.filter(owner=request.user).order_by("-created_at")[:20]
    return render(request, "drive/discovery_index.html", {"form": form, "jobs": jobs})


@organizer_required
@never_cache
@require_http_methods(["GET"])
def discovery_detail(request, job_id):
    job = get_object_or_404(DiscoveryJob, pk=job_id, owner=request.user)
    if job.status in (DiscoveryJob.Status.PENDING, DiscoveryJob.Status.RUNNING):
        transaction.on_commit(partial(ensure_worker_started, job.pk))
    summary = None
    date_issues = []
    warnings = []
    if job.status == DiscoveryJob.Status.SUCCEEDED:
        years = job.result["years"]
        sessions = [session for year in years for session in year["sessions"]]
        date_issues = [
            {"year": year["name"], "session": session}
            for year in years
            for session in year["sessions"]
            if session["date_issue"]
        ]
        warnings = [
            {"year": year["name"], "session": session, "non_audio": [item for item in session["files"] if not is_audio(item)]}
            for year in years for session in year["sessions"]
            if session["subfolders"] or any(not is_audio(item) for item in session["files"])
        ]
        summary = {
            "years": len(years),
            "sessions": len(sessions),
            "files": sum(len(session["files"]) for session in sessions),
            "issues": len(date_issues),
            "subfolders": sum(len(session["subfolders"]) for session in sessions),
        }
    return render(
        request,
        "drive/discovery_detail.html",
        {"job": job, "summary": summary, "date_issues": date_issues, "warnings": warnings},
    )
