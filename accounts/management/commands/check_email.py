from email.utils import parseaddr

from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.core.exceptions import ValidationError


class Command(BaseCommand):
    help = "Check SMTP configuration, and optionally send a test email."

    def add_arguments(self, parser):
        parser.add_argument("--to", help="Send a test message to this address")

    def handle(self, *args, **options):
        if settings.EMAIL_BACKEND != "django.core.mail.backends.smtp.EmailBackend":
            raise CommandError("SMTP is disabled. Set EMAIL_BACKEND to the SMTP backend.")
        if not settings.EMAIL_HOST or not 1 <= settings.EMAIL_PORT <= 65535:
            raise CommandError("Set a valid EMAIL_HOST and EMAIL_PORT.")
        if bool(settings.EMAIL_HOST_USER) != bool(settings.EMAIL_HOST_PASSWORD):
            raise CommandError("Set both SMTP credentials, or leave both empty.")
        try:
            validate_email(parseaddr(settings.DEFAULT_FROM_EMAIL)[1])
            if options["to"]:
                validate_email(options["to"])
        except ValidationError:
            raise CommandError("Enter a valid sender and recipient address.") from None
        if not options["to"]:
            self.stdout.write("SMTP configuration is valid. Use --to to test delivery.")
            return
        try:
            sent = send_mail(
                "PERSONALGYMTRACK SMTP test",
                "Your SMTP server accepted a test message from PERSONALGYMTRACK.",
                None,
                [options["to"]],
            )
        except (OSError, ValueError):
            raise CommandError("SMTP failed. Check the server, TLS mode and credentials.") from None
        if sent != 1:
            raise CommandError("SMTP did not accept the test message.")
        self.stdout.write("SMTP accepted the test message. Check the recipient inbox.")
