from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from catalog.transfer import import_transfer


class Command(BaseCommand):
    help = "Import a catalog transfer into an empty destination."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--organizer", required=True)

    def handle(self, *args, **options):
        try:
            with open(options["path"], encoding="utf-8", newline="") as stream:
                counts = import_transfer(stream, options["organizer"])
        except OSError as exc:
            raise CommandError(f"Could not read transfer file: {exc.strerror}") from None
        except (DatabaseError, UnicodeError):
            raise CommandError("Import failed; database changes were rolled back.") from None
        self.stdout.write("Imported records:")
        for label, count in counts.items():
            self.stdout.write(f"  {label}: {count}")
