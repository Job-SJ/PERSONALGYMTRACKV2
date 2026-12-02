from allauth.account.adapter import DefaultAccountAdapter
from allauth.mfa.adapter import DefaultMFAAdapter
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.exceptions import ValidationError


class AccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request):
        return settings.REGISTRATION_OPEN

    def clean_email(self, email):
        email = super().clean_email(email).strip().lower()
        allowed = settings.REGISTRATION_ALLOWED_EMAILS
        if allowed and email.casefold() not in allowed:
            raise ValidationError("Registration is limited to invited email addresses.")
        return email

    def get_client_ip(self, request):
        # Caddy overwrites this header; the app port must only be reachable locally.
        if settings.SECURE_PROXY_SSL_HEADER:
            return request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[
                -1
            ].strip() or request.META.get("REMOTE_ADDR")
        return request.META.get("REMOTE_ADDR")


class MFAAdapter(DefaultMFAAdapter):
    def encrypt(self, text):
        return (
            Fernet(settings.MFA_ENCRYPTION_KEY.encode()).encrypt(text.encode()).decode()
        )

    def decrypt(self, encrypted_text):
        return (
            Fernet(settings.MFA_ENCRYPTION_KEY.encode())
            .decrypt(encrypted_text.encode())
            .decode()
        )

    def can_delete_authenticator(self, authenticator):
        return False
