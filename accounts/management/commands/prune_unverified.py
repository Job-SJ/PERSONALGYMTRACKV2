from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone


class Command(BaseCommand):
    help = "Preview or delete abandoned, unverified registrations (default: older than 7 days)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7)
        parser.add_argument(
            "--delete",
            action="store_true",
            help="Delete the previewed class of accounts.",
        )

    def handle(self, *args, **options):
        if options["days"] < 2:
            raise CommandError(
                "Use at least two days so verification links have time to expire."
            )
        users = (
            get_user_model()
            .objects.filter(
                date_joined__lt=timezone.now() - timedelta(days=options["days"]),
                is_staff=False,
                is_superuser=False,
            )
            .exclude(emailaddress__verified=True)
        )
        count = users.count()
        if options["delete"]:
            users.delete()
        verb = "Deleted" if options["delete"] else "Would delete"
        self.stdout.write(f"{verb} {count} unverified account(s).")
