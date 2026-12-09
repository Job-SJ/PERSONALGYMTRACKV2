from urllib.parse import urlencode

from allauth.account.authentication import get_authentication_records
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.mfa.signals import authenticator_added
from django.contrib.auth.views import redirect_to_login
from django.dispatch import receiver
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.cache import patch_cache_control
from django.utils.deprecation import MiddlewareMixin


@receiver(authenticator_added)
def remember_totp_enrollment(sender, request, user, authenticator, **kwargs):
    if authenticator.type == Authenticator.Type.TOTP and request.user.pk == user.pk:
        # allauth emits this only after validating the submitted TOTP code.
        request.session["verified_totp_enrollment"] = [str(user.pk), authenticator.pk]


class WorkspaceSecurityMiddleware(MiddlewareMixin):
    public_views = {
        "home",
        "account_login",
        "account_signup",
        "account_logout",
        "account_signup_closed",
        "account_inactive",
        "account_confirm_email",
        "account_email_verification_sent",
        "account_reset_password",
        "account_reset_password_done",
        "account_reset_password_from_key",
        "account_reset_password_from_key_done",
        "mfa_authenticate",
    }
    verification_views = {"account_email", "account_reauthenticate"}
    enrollment_views = {"mfa_activate_totp", "mfa_reauthenticate"}

    def process_view(self, request, view_func, view_args, view_kwargs):
        name = request.resolver_match.url_name
        if name in self.public_views:
            return None
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not EmailAddress.objects.filter(
            user=request.user, verified=True, primary=True
        ).exists():
            if name in self.verification_views:
                return None
            return redirect("account_email")
        if name in self.verification_views | self.enrollment_views:
            return None

        authenticators = Authenticator.objects.filter(user=request.user)
        totp = authenticators.filter(type=Authenticator.Type.TOTP).first()
        if not totp:
            return redirect("mfa_activate_totp")
        enrollment = request.session.get("verified_totp_enrollment")
        if enrollment == [str(request.user.pk), totp.pk]:
            return None
        records = get_authentication_records(request, request.user)
        # A consumed recovery code remains valid evidence for this session, even
        # after its authenticator row is replaced by newly generated codes.
        if any(record.get("method") == "mfa" for record in records):
            return None
        target = reverse("mfa_reauthenticate")
        return redirect(f"{target}?{urlencode({'next': request.get_full_path()})}")

    def process_response(self, request, response):
        patch_cache_control(
            response, private=True, no_store=True, no_cache=True, must_revalidate=True
        )
        response["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        )
        resolved = getattr(request, "resolver_match", None)
        camera = "(self)" if resolved and resolved.url_name == "calories" else "()"
        response["Permissions-Policy"] = f"camera={camera}, microphone=(), geolocation=()"
        return response
