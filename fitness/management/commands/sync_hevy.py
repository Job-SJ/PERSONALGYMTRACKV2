from django.core.management.base import BaseCommand, CommandError

from fitness.models import Connection
from fitness.providers import ProviderError, synchronize


class Command(BaseCommand):
    help = "Refresh a user's connected Hevy account, including large histories."

    def add_arguments(self, parser):
        parser.add_argument("--user-id", type=int, required=True)
        parser.add_argument("--full", action="store_true", help="Reconcile the entire workout history")

    def handle(self, *args, **options):
        connection = Connection.objects.filter(provider="hevy", user_id=options["user_id"]).first()
        if connection is None:
            raise CommandError("No Hevy connection exists for that user ID.")
        try:
            synchronize(connection, full=options["full"], max_seconds=300)
        except ProviderError as error:
            raise CommandError(str(error)) from None
        self.stdout.write("Hevy sync complete.")
