import os
import sqlite3
from contextlib import closing
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connections


class Command(BaseCommand):
    help = "Create a consistent SQLite backup using SQLite's online backup API."

    def add_arguments(self, parser):
        parser.add_argument("destination", type=Path)

    def handle(self, *args, **options):
        connection = connections["default"]
        if connection.vendor != "sqlite":
            raise CommandError(
                "This command is for SQLite. Use pg_dump with PostgreSQL."
            )
        destination = options["destination"].resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise CommandError(
                "Destination already exists; choose a new backup filename."
            ) from None
        os.close(fd)
        connection.ensure_connection()
        try:
            with closing(sqlite3.connect(destination)) as backup:
                connection.connection.backup(backup)
                if backup.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise CommandError("Backup integrity check failed.")
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        self.stdout.write(self.style.SUCCESS(f"Backup created: {destination}"))
