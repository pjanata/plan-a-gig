import json

from django.core.management.base import BaseCommand, CommandError

from drive.client import discover_from_drive
from drive.discovery import DiscoveryError


class Command(BaseCommand):
    help = "Discover year folders, session folders, and their direct files in Google Drive."

    def add_arguments(self, parser):
        parser.add_argument("folder_id", help="ID of the top-level rehearsal folder.")

    def handle(self, *args, **options):
        try:
            result = discover_from_drive(options["folder_id"])
        except DiscoveryError as exc:
            raise CommandError(str(exc)) from None

        self.stdout.write(json.dumps(result, indent=2, ensure_ascii=False))
