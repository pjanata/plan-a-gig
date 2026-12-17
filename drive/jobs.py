import time
import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from drive.client import discover_from_drive
from drive.discovery import DiscoveryError
from drive.models import DiscoveryJob
from members.access import is_organizer

LEASE_DURATION = timedelta(minutes=5)
HEARTBEAT_SECONDS = 30


class LeaseLost(Exception):
    pass


def eligible_jobs(now):
    return Q(status=DiscoveryJob.Status.PENDING) | Q(
        status=DiscoveryJob.Status.RUNNING, lease_expires_at__lte=now
    )


def claim_job(job_id=None, launch_token=None):
    if (job_id is None) != (launch_token is None):
        raise ValueError("A targeted job and launch token must be provided together.")
    while True:
        now = timezone.now()
        eligible = DiscoveryJob.objects.filter(eligible_jobs(now))
        if job_id is not None:
            eligible = eligible.filter(pk=job_id, launch_token=launch_token)
        candidate_id = (
            eligible
            .order_by("created_at", "id")
            .values_list("pk", flat=True)
            .first()
        )
        if candidate_id is None:
            return None
        token = launch_token if job_id is not None else uuid.uuid4()
        claimed = eligible.filter(pk=candidate_id).update(
            status=DiscoveryJob.Status.RUNNING,
            lease_token=token,
            lease_expires_at=now + LEASE_DURATION,
            error="",
        )
        if claimed:
            return candidate_id, token


def process_job(job_id, token):
    job = DiscoveryJob.objects.filter(pk=job_id, lease_token=token).first()
    if job is None:
        return
    last_heartbeat = time.monotonic()

    def check_access():
        owner = get_user_model().objects.filter(pk=job.owner_id, is_active=True).first()
        if owner is None or not is_organizer(owner):
            raise DiscoveryError("Organizer access was revoked before discovery completed.")

    def progress():
        nonlocal last_heartbeat
        if time.monotonic() - last_heartbeat < HEARTBEAT_SECONDS:
            return
        check_access()
        updated = DiscoveryJob.objects.filter(
            pk=job_id, status=DiscoveryJob.Status.RUNNING, lease_token=token
        ).update(lease_expires_at=timezone.now() + LEASE_DURATION)
        if not updated:
            raise LeaseLost
        last_heartbeat = time.monotonic()

    try:
        check_access()
        result = discover_from_drive(job.folder_id, progress=progress)
        check_access()
    except LeaseLost:
        return
    except DiscoveryError as exc:
        DiscoveryJob.objects.filter(
            pk=job_id, status=DiscoveryJob.Status.RUNNING, lease_token=token
        ).update(
            status=DiscoveryJob.Status.FAILED,
            error=str(exc),
            finished_at=timezone.now(),
            lease_token=None,
            lease_expires_at=None,
            launch_token=None,
            launch_expires_at=None,
        )
        return

    DiscoveryJob.objects.filter(
        pk=job_id, status=DiscoveryJob.Status.RUNNING, lease_token=token
    ).update(
        status=DiscoveryJob.Status.SUCCEEDED,
        result=result,
        finished_at=timezone.now(),
        lease_token=None,
        lease_expires_at=None,
        launch_token=None,
        launch_expires_at=None,
    )
