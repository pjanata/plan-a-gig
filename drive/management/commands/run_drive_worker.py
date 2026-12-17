import time
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from drive.jobs import claim_job, process_job


class Command(BaseCommand):
    help = "Run background Google Drive discovery jobs."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--once", action="store_true", help="Process at most one job.")
        group.add_argument("--job", type=uuid.UUID, help="Process a specific queued job.")
        parser.add_argument("--launch-token", type=uuid.UUID)
        parser.add_argument("--poll-interval", type=float, default=5)

    def handle(self, *args, **options):
        interval = options["poll_interval"]
        if not 0 < interval <= 300:
            raise CommandError("--poll-interval must be greater than 0 and at most 300.")
        if bool(options["job"]) != bool(options["launch_token"]):
            raise CommandError("--job and --launch-token must be used together.")
        while True:
            close_old_connections()
            claimed = claim_job(options["job"], options["launch_token"])
            if claimed:
                process_job(*claimed)
            if options["once"] or options["job"]:
                return
            if not claimed:
                time.sleep(interval)
