import os

from django.core.management.base import BaseCommand, CommandError

from catalog.transfer import export_transfer


class Command(BaseCommand):
    help = "Export catalog and relevant discovery/import history to a new private file."

    def add_arguments(self, parser):
        parser.add_argument("path")

    def handle(self, *args, **options):
        path = options["path"]
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError as exc:
            raise CommandError(f"Could not create export file: {exc.strerror}") from None
        completed = False
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                counts = export_transfer(stream)
            completed = True
        finally:
            if not completed:
                os.unlink(path)
        self.stdout.write("Catalog transfer exported to a private file.")
        for label, count in counts.items():
            self.stdout.write(f"  {label}: {count}")
