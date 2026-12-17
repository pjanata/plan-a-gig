import logging
import os
import subprocess
import sys
import threading
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import DatabaseError, close_old_connections
from django.db.models import Q
from django.utils import timezone

from drive.jobs import eligible_jobs
from drive.models import DiscoveryJob

logger = logging.getLogger(__name__)
LAUNCH_WINDOW = timedelta(seconds=30)
STARTUP_ERROR = "The discovery worker could not start or stopped unexpectedly. Check server logs."


def fail_launch(job_id, token):
    DiscoveryJob.objects.filter(
        pk=job_id, launch_token=token
    ).filter(
        Q(status=DiscoveryJob.Status.PENDING)
        | Q(status=DiscoveryJob.Status.RUNNING, lease_token=token)
    ).update(
        status=DiscoveryJob.Status.FAILED,
        error=STARTUP_ERROR,
        finished_at=timezone.now(),
        lease_token=None,
        lease_expires_at=None,
        launch_token=None,
        launch_expires_at=None,
    )


def monitor_worker(process, job_id, token):
    exit_code = process.wait()
    if exit_code == 0:
        return
    logger.error("A discovery worker exited unexpectedly (exit code %s).", exit_code)
    try:
        close_old_connections()
        fail_launch(job_id, token)
    except DatabaseError:
        logger.error("Could not record the discovery worker failure in the database.")
    finally:
        close_old_connections()


def ensure_worker_started(job_id):
    now = timezone.now()
    token = uuid.uuid4()
    acquired = (
        DiscoveryJob.objects.filter(pk=job_id)
        .filter(eligible_jobs(now))
        .filter(Q(launch_expires_at__isnull=True) | Q(launch_expires_at__lte=now))
        .update(launch_token=token, launch_expires_at=now + LAUNCH_WINDOW)
    )
    if not acquired:
        return
    try:
        process = subprocess.Popen(
            [
                sys.executable,
                str(settings.BASE_DIR / "manage.py"),
                "run_drive_worker",
                "--job",
                str(job_id),
                "--launch-token",
                str(token),
            ],
            stdin=subprocess.DEVNULL,
            start_new_session=(os.name == "posix"),
        )
    except OSError:
        logger.error("Could not start a discovery worker.")
        fail_launch(job_id, token)
        return
    threading.Thread(target=monitor_worker, args=(process, job_id, token), daemon=True).start()
