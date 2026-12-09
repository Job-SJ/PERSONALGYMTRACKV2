from allauth.account.decorators import reauthentication_required
from allauth.core import ratelimit
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.sessions.models import Session
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .forms import DeleteAccountForm
from .sessions import SessionStore


def home(request):
    return redirect("workspace" if request.user.is_authenticated else "account_login")


def email_delivery(request):
    return {"console_email": settings.EMAIL_BACKEND == "django.core.mail.backends.console.EmailBackend"}


@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
@reauthentication_required
def delete_account(request):
    if request.method == "POST":
        limited = ratelimit.consume_or_429(
            request, action="account_delete", user=request.user
        )
        if limited:
            return limited
    form = DeleteAccountForm(
        request.POST if request.method == "POST" else None, user=request.user
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user_id = str(request.user.pk)
            session_keys = []
            for session in Session.objects.iterator():
                data = SessionStore().decode(session.session_data)
                if user_id in (
                    data.get("_auth_user_id"),
                    data.get("account_authentication_methods_user"),
                ):
                    session_keys.append(session.session_key)
            Session.objects.filter(session_key__in=session_keys).delete()
            request.user.delete()
        logout(request)
        messages.success(request, "Your account has been deleted.")
        return redirect("account_login")
    return render(request, "account/delete.html", {"form": form})


def csrf_failure(request, reason=""):
    return render(
        request,
        "error.html",
        {
            "error_title": "Let's try that again",
            "error_message": "Your form expired or could not be verified. Reload the page before trying again.",
        },
        status=403,
    )


def bad_request(request, exception):
    return render(
        request,
        "error.html",
        {"error_title": "We couldn't read that request"},
        status=400,
    )


def permission_denied(request, exception):
    return render(
        request,
        "error.html",
        {"error_title": "This action isn't available"},
        status=403,
    )


def not_found(request, exception):
    return render(request, "error.html", {"error_title": "Page not found"}, status=404)


def server_error(request):
    return render(
        request,
        "error.html",
        {
            "error_title": "Something went wrong",
            "error_message": "Please try again in a moment. If the problem continues, contact the person hosting this instance.",
        },
        status=500,
    )
