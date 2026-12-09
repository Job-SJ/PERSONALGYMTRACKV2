import base64
import logging
import re
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse

from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from allauth.mfa.models import Authenticator
from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.adapters import AccountAdapter, MFAAdapter
from accounts.sessions import SessionStore
from config.logging import SanitizedLogFilter

PASSWORD = "Synthetic-training-journal-47!"
NEW_PASSWORD = "Another-synthetic-passphrase-83!"
User = get_user_model()


def totp_code(secret):
    # Generate a client-side code independently of allauth's verifier.
    generator = TOTP(base64.b32decode(secret), 6, SHA1(), 30)
    return generator.generate(time.time()).decode()


class AuthenticationTests(TransactionTestCase):
    def setUp(self):
        cache.clear()

    def test_delivery_instructions_follow_active_email_backend(self):
        routes = ("account_email_verification_sent", "account_reset_password_done")
        for backend in ("console", "smtp"):
            with override_settings(EMAIL_BACKEND=f"django.core.mail.backends.{backend}.EmailBackend"):
                for route in routes:
                    page = self.client.get(reverse(route))
                    self.assertContains(page, "development terminal" if backend == "console" else "inbox")
                    self.assertNotContains(page, "inbox" if backend == "console" else "development terminal")
                    self.assertNotContains(page, "/accounts/confirm-email/")
                    self.assertNotContains(page, "/accounts/password/reset/key/")

    def create_user(self, email="alex@example.test", verified=True):
        user = User.objects.create_user(
            username=email.split("@")[0], email=email, password=PASSWORD
        )
        EmailAddress.objects.create(
            user=user, email=email, primary=True, verified=verified
        )
        return user

    def password_login(self, user, client=None, password=PASSWORD):
        client = client or self.client
        return client.post(
            reverse("account_login"), {"login": user.email, "password": password}
        )

    def enroll(self, user, client=None):
        client = client or self.client
        self.password_login(user, client)
        # Current allauth requires explicit reauthentication before enrollment.
        client.post(reverse("account_reauthenticate"), {"password": PASSWORD})
        page = client.get(reverse("mfa_activate_totp"))
        self.assertEqual(page.status_code, 200)
        secret = page.context["form"].secret
        response = client.post(
            reverse("mfa_activate_totp"), {"code": totp_code(secret)}
        )
        self.assertRedirects(
            response, reverse("mfa_view_recovery_codes"), fetch_redirect_response=False
        )
        return secret

    def test_complete_registration_verification_enrollment_login_and_logout(self):
        response = self.client.post(
            reverse("account_signup"),
            {
                "email": "alex@example.test",
                "password1": PASSWORD,
                "password2": PASSWORD,
            },
        )
        self.assertRedirects(response, reverse("account_email_verification_sent"))
        user = User.objects.get(email="alex@example.test")
        self.assertFalse(user.emailaddress_set.get().verified)
        self.assertNotEqual(user.password, PASSWORD)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(len(mail.outbox), 1)
        url = re.search(
            r"https?://[^\s]+/accounts/confirm-email/[^\s]+", mail.outbox[0].body
        ).group()
        confirmation_path = urlparse(url).path
        self.client.get(confirmation_path)
        self.assertFalse(
            user.emailaddress_set.get().verified, "GET must not verify an email"
        )
        self.client.post(confirmation_path)
        self.assertTrue(user.emailaddress_set.get().verified)
        self.password_login(user)
        self.assertRedirects(
            self.client.get(reverse("workspace")),
            reverse("mfa_activate_totp"),
            fetch_redirect_response=False,
        )
        secret = self.enroll(user)
        codes_page = self.client.get(reverse("mfa_view_recovery_codes"))
        codes = list(codes_page.context["unused_codes"])
        self.assertEqual(len(codes), 10)
        self.assertContains(codes_page, codes[0])
        hidden_page = self.client.get(reverse("mfa_view_recovery_codes"))
        self.assertNotContains(hidden_page, codes[0])
        self.assertContains(self.client.get(reverse("workspace")), "Today's nutrition")
        self.client.get(reverse("account_logout"))
        self.assertIn("_auth_user_id", self.client.session, "GET must not sign out")
        self.client.post(reverse("account_logout"))
        self.assertNotIn("_auth_user_id", self.client.session)
        login = self.password_login(user)
        self.assertRedirects(
            login, reverse("mfa_authenticate"), fetch_redirect_response=False
        )
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(self.client.get(reverse("workspace")).status_code, 302)
        self.client.post(reverse("mfa_authenticate"), {"code": "not-a-code"})
        self.assertNotIn("_auth_user_id", self.client.session)
        self.client.post(reverse("mfa_authenticate"), {"code": totp_code(secret)})
        self.assertContains(self.client.get(reverse("workspace")), "Today's nutrition")

    def test_unverified_user_and_password_only_session_cannot_access_private_routes(
        self,
    ):
        user = self.create_user(verified=False)
        self.password_login(user)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.client.force_login(user)
        for name in (
            "workspace",
            "settings",
            "account_delete",
            "mfa_activate_totp",
            "mfa_view_recovery_codes",
        ):
            with self.subTest(route=name):
                self.assertRedirects(
                    self.client.get(reverse(name)),
                    reverse("account_email"),
                    fetch_redirect_response=False,
                )
        user.emailaddress_set.update(verified=True)
        for name in (
            "workspace",
            "settings",
            "account_delete",
            "account_change_password",
        ):
            with self.subTest(route=name):
                self.assertRedirects(
                    self.client.get(reverse(name)),
                    reverse("mfa_activate_totp"),
                    fetch_redirect_response=False,
                )

    def test_enrollment_rejects_bad_code_and_encrypts_persisted_secrets(self):
        user = self.create_user()
        self.password_login(user)
        self.client.post(reverse("account_reauthenticate"), {"password": PASSWORD})
        page = self.client.get(reverse("mfa_activate_totp"))
        secret = page.context["form"].secret
        session_row = Session.objects.get(session_key=self.client.session.session_key)
        self.assertNotIn(secret, session_row.session_data)
        self.assertEqual(
            SessionStore().decode(session_row.session_data)["mfa.totp.secret"], secret
        )
        bad = self.client.post(reverse("mfa_activate_totp"), {"code": "bad-code"})
        self.assertEqual(bad.status_code, 200)
        self.assertFalse(Authenticator.objects.filter(user=user).exists())
        self.client.post(reverse("mfa_activate_totp"), {"code": totp_code(secret)})
        authenticator = Authenticator.objects.get(user=user, type="totp")
        self.assertNotEqual(authenticator.data["secret"], secret)
        self.assertEqual(MFAAdapter().decrypt(authenticator.data["secret"]), secret)
        self.assertNotIn("mfa.totp.secret", self.client.session)
        replacement = Client()
        replacement.force_login(user)
        response = replacement.get(reverse("workspace"))
        self.assertTrue(response.url.startswith(reverse("mfa_reauthenticate")))
        self.assertNotIn("verified_totp_enrollment", replacement.session)

    def test_recovery_code_is_single_use_and_totp_cannot_be_disabled(self):
        user = self.create_user()
        self.enroll(user)
        codes = list(
            self.client.get(reverse("mfa_view_recovery_codes")).context["unused_codes"]
        )
        disabled = self.client.post(reverse("mfa_deactivate_totp"))
        self.assertContains(disabled, "cannot deactivate")
        self.assertTrue(Authenticator.objects.filter(user=user, type="totp").exists())
        self.client.post(reverse("account_logout"))
        self.password_login(user)
        self.client.post(reverse("mfa_authenticate"), {"code": codes[0]})
        self.assertEqual(self.client.get(reverse("workspace")).status_code, 200)
        self.client.post(reverse("account_logout"))
        self.password_login(user)
        replay = self.client.post(reverse("mfa_authenticate"), {"code": codes[0]})
        self.assertContains(replay, "Incorrect code")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_totp_replay_is_rejected(self):
        user = self.create_user()
        secret = self.enroll(user)
        self.client.post(reverse("account_logout"))
        with patch("time.time", return_value=1800000001):
            self.password_login(user)
            code = totp_code(secret)
            self.client.post(reverse("mfa_authenticate"), {"code": code})
            self.assertIn("_auth_user_id", self.client.session)
            self.client.post(reverse("account_logout"))
            self.password_login(user)
            self.client.post(reverse("mfa_authenticate"), {"code": code})
            self.assertNotIn("_auth_user_id", self.client.session)

    def test_recovery_login_can_regenerate_codes_without_losing_access(self):
        user = self.create_user()
        self.enroll(user)
        original = list(
            self.client.get(reverse("mfa_view_recovery_codes")).context["unused_codes"]
        )
        self.client.post(reverse("account_logout"))
        self.password_login(user)
        self.client.post(reverse("mfa_authenticate"), {"code": original[0]})
        self.client.post(reverse("mfa_reauthenticate"), {"code": original[1]})
        self.client.post(reverse("mfa_generate_recovery_codes"))
        new_page = self.client.get(reverse("mfa_view_recovery_codes"))
        self.assertEqual(new_page.status_code, 200)
        self.assertEqual(len(new_page.context["unused_codes"]), 10)
        self.assertNotIn(original[2], new_page.context["unused_codes"])
        self.client.post(reverse("account_logout"))
        self.password_login(user)
        self.client.post(reverse("mfa_authenticate"), {"code": original[2]})
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_private_files_are_not_routed(self):
        for path in ("/.env", "/data/db.sqlite3", "/backups/backup.sqlite3", "/admin/"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_password_reset_does_not_remove_mfa_and_invalidates_old_sessions(self):
        user = self.create_user()
        self.enroll(user)
        old_client = self.client
        reset_client = Client()
        reset_client.post(reverse("account_reset_password"), {"email": user.email})
        reset_url = re.search(
            r"https?://[^\s]+/accounts/password/reset/key/[^\s]+", mail.outbox[-1].body
        ).group()
        page = reset_client.get(urlparse(reset_url).path, follow=True)
        self.assertEqual(page.status_code, 200)
        reset_client.post(
            page.request["PATH_INFO"],
            {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD},
        )
        user.refresh_from_db()
        self.assertTrue(user.check_password(NEW_PASSWORD))
        self.assertNotIn("_auth_user_id", reset_client.session)
        self.assertEqual(old_client.get(reverse("workspace")).status_code, 302)
        login = self.password_login(user, client=reset_client, password=NEW_PASSWORD)
        self.assertRedirects(
            login, reverse("mfa_authenticate"), fetch_redirect_response=False
        )
        self.assertTrue(Authenticator.objects.filter(user=user, type="totp").exists())
        self.assertNotIn("_auth_user_id", reset_client.session)
        reused = Client().get(urlparse(reset_url).path, follow=True)
        self.assertContains(reused, "invalid")

    def test_expired_email_confirmation_does_not_verify(self):
        user = self.create_user(verified=False)
        with patch("time.time", return_value=time.time() - 172800):
            key = EmailConfirmationHMAC(user.emailaddress_set.get()).key
        self.client.post(reverse("account_confirm_email", args=[key]))
        self.assertFalse(user.emailaddress_set.get().verified)

    def test_closed_and_allowlisted_registration(self):
        with override_settings(REGISTRATION_OPEN=False):
            response = self.client.post(
                reverse("account_signup"),
                {
                    "email": "alex@example.test",
                    "password1": PASSWORD,
                    "password2": PASSWORD,
                },
            )
            self.assertContains(response, "New accounts are currently closed")
            self.assertEqual(User.objects.count(), 0)
        with override_settings(REGISTRATION_ALLOWED_EMAILS={"invited@example.test"}):
            response = self.client.post(
                reverse("account_signup"),
                {
                    "email": "outsider@example.test",
                    "password1": PASSWORD,
                    "password2": PASSWORD,
                },
            )
            self.assertContains(response, "limited to invited")
            self.assertEqual(User.objects.count(), 0)
            self.client.post(
                reverse("account_signup"),
                {
                    "email": "INVITED@example.test",
                    "password1": PASSWORD,
                    "password2": PASSWORD,
                },
            )
            self.assertEqual(User.objects.count(), 1)

    def test_duplicate_signup_does_not_create_duplicate_user_or_disclose_account(self):
        self.create_user()
        response = self.client.post(
            reverse("account_signup"),
            {
                "email": "ALEX@example.test",
                "password1": PASSWORD,
                "password2": PASSWORD,
            },
        )
        self.assertRedirects(response, reverse("account_email_verification_sent"))
        self.assertEqual(User.objects.count(), 1)

    def test_password_reset_response_does_not_disclose_unknown_account(self):
        user = self.create_user()
        known = self.client.post(
            reverse("account_reset_password"), {"email": user.email}
        )
        unknown = self.client.post(
            reverse("account_reset_password"), {"email": "nobody@example.test"}
        )
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.url, unknown.url)
        self.assertEqual(len(mail.outbox), 1)

    def test_password_and_mfa_attempts_are_rate_limited(self):
        user = self.create_user()
        with override_settings(ACCOUNT_RATE_LIMITS={"login_failed": "2/5m/key"}):
            for _ in range(2):
                self.password_login(user, password="incorrect-passphrase")
            self.password_login(user)
            self.assertNotIn("_auth_user_id", self.client.session)
        cache.clear()
        secret = self.enroll(user)
        self.client.post(reverse("account_logout"))
        with override_settings(ACCOUNT_RATE_LIMITS={"login_failed": "2/5m/key"}):
            self.password_login(user)
            for _ in range(2):
                self.client.post(reverse("mfa_authenticate"), {"code": "wrong"})
            self.client.post(reverse("mfa_authenticate"), {"code": totp_code(secret)})
            self.assertNotIn("_auth_user_id", self.client.session)

    def test_signup_rate_limit_returns_429(self):
        with override_settings(ACCOUNT_RATE_LIMITS={"signup": "1/h/ip"}):
            self.client.post(
                reverse("account_signup"),
                {
                    "email": "one@example.test",
                    "password1": PASSWORD,
                    "password2": PASSWORD,
                },
            )
            response = self.client.post(
                reverse("account_signup"),
                {
                    "email": "two@example.test",
                    "password1": PASSWORD,
                    "password2": PASSWORD,
                },
            )
            self.assertEqual(response.status_code, 429)
            self.assertEqual(User.objects.count(), 1)

    def test_account_isolation_and_deletion_remove_only_the_current_user(self):
        alex = self.create_user()
        self.enroll(alex)
        alex_codes = list(
            self.client.get(reverse("mfa_view_recovery_codes")).context["unused_codes"]
        )
        sam = self.create_user("sam@example.test")
        sam_client = Client()
        self.enroll(sam, sam_client)
        page = sam_client.get(reverse("settings"), {"user_id": alex.pk})
        self.assertContains(page, sam.email)
        self.assertNotContains(page, alex.email)
        sam_codes = sam_client.get(
            reverse("mfa_view_recovery_codes"), {"user_id": alex.pk}
        )
        self.assertNotContains(sam_codes, alex_codes[0])
        sam_session = sam_client.session.session_key
        other_alex_session = Client()
        self.password_login(alex, other_alex_session)
        pending_key = other_alex_session.session.session_key
        self.client.post(
            reverse("account_delete"),
            {"password": "wrong", "confirm": "on", "user_id": sam.pk},
        )
        self.assertTrue(User.objects.filter(pk=alex.pk).exists())
        self.client.get(reverse("account_delete"))
        self.assertTrue(User.objects.filter(pk=alex.pk).exists())
        self.client.post(
            reverse("account_delete"),
            {"password": PASSWORD, "confirm": "on", "user_id": sam.pk},
        )
        self.assertFalse(User.objects.filter(pk=alex.pk).exists())
        self.assertFalse(EmailAddress.objects.filter(user_id=alex.pk).exists())
        self.assertFalse(Authenticator.objects.filter(user_id=alex.pk).exists())
        self.assertFalse(Session.objects.filter(session_key=pending_key).exists())
        self.assertTrue(Session.objects.filter(session_key=sam_session).exists())
        self.assertTrue(User.objects.filter(pk=sam.pk).exists())
        self.assertEqual(sam_client.get(reverse("workspace")).status_code, 200)

    def test_csrf_headers_and_open_redirect_protection(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            reverse("account_login"),
            {"login": "alex@example.test", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 403)
        user = self.create_user()
        self.enroll(user)
        client.cookies = self.client.cookies
        self.assertEqual(
            client.post(
                reverse("account_delete"), {"password": PASSWORD, "confirm": "on"}
            ).status_code,
            403,
        )
        response = self.client.get(reverse("settings"))
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("frame-ancestors 'none'", response["Content-Security-Policy"])
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        self.client.post(reverse("account_logout"))
        response = self.client.post(
            reverse("account_login") + "?next=https://attacker.example",
            {"login": user.email, "password": PASSWORD},
            follow=True,
        )
        self.assertTrue(
            all(
                not url.startswith("https://attacker.example")
                for url, _ in response.redirect_chain
            )
        )

    def test_owned_email_is_escaped_in_settings(self):
        user = self.create_user()
        self.enroll(user)
        User.objects.filter(pk=user.pk).update(email='<script>alert("test")</script>')
        response = self.client.get(reverse("settings"))
        self.assertNotContains(response, '<script>alert("test")</script>')
        self.assertContains(response, "&lt;script&gt;")

    def test_proxy_headers_cannot_spoof_rate_limit_ip_without_trust(self):
        request = self.client.get(
            reverse("account_login"), HTTP_X_FORWARDED_FOR="203.0.113.8"
        ).wsgi_request
        self.assertEqual(AccountAdapter().get_client_ip(request), "127.0.0.1")

    def test_verified_email_constraint_and_authenticator_constraint(self):
        user = self.create_user()
        other = self.create_user("sam@example.test")
        with self.assertRaises(IntegrityError), transaction.atomic():
            EmailAddress.objects.create(user=other, email=user.email, verified=True)
        self.enroll(user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Authenticator.objects.create(user=user, type="totp", data={})

    def test_missing_authenticator_revokes_existing_workspace_access(self):
        user = self.create_user()
        self.enroll(user)
        user_id = user.pk
        Authenticator.objects.filter(user=user, type="totp").delete()
        response = self.client.get(reverse("workspace"))
        self.assertRedirects(
            response, reverse("mfa_activate_totp"), fetch_redirect_response=False
        )
        self.assertEqual(User.objects.get(pk=user_id), user)

    def test_abandoned_registration_cleanup_preserves_verified_recent_and_staff_users(
        self,
    ):
        abandoned = self.create_user("abandoned@example.test", verified=False)
        verified = self.create_user("verified@example.test")
        recent = self.create_user("recent@example.test", verified=False)
        staff = self.create_user("staff@example.test", verified=False)
        User.objects.filter(pk__in=[abandoned.pk, verified.pk, staff.pk]).update(
            date_joined=timezone.now() - timedelta(days=8)
        )
        User.objects.filter(pk=staff.pk).update(is_staff=True)
        call_command("prune_unverified", stdout=StringIO())
        self.assertTrue(User.objects.filter(pk=abandoned.pk).exists())
        call_command("prune_unverified", "--delete", stdout=StringIO())
        self.assertFalse(User.objects.filter(pk=abandoned.pk).exists())
        self.assertEqual(
            set(User.objects.values_list("pk", flat=True)),
            {verified.pk, recent.pk, staff.pk},
        )

    def test_encrypted_sessions_reject_tampering(self):
        store = SessionStore()
        encoded = store.encode({"private": "synthetic-session-secret"})
        self.assertNotIn("synthetic-session-secret", encoded)
        self.assertEqual(store.decode(encoded), {"private": "synthetic-session-secret"})
        self.assertEqual(store.decode(encoded[:20] + "tampered" + encoded[20:]), {})

    def test_log_filter_removes_private_exception_and_request_text(self):
        record = logging.LogRecord(
            "django.request",
            logging.ERROR,
            "",
            0,
            "private@example.test token-value",
            (),
            (ValueError, ValueError("private secret"), None),
        )
        record.status_code = 500
        SanitizedLogFilter().filter(record)
        self.assertNotIn("private", record.getMessage())
        self.assertIsNone(record.exc_info)


class BackupTests(TransactionTestCase):
    def test_backup_is_consistent_and_never_overwrites_a_file(self):
        user = User.objects.create_user(
            username="backup-user", email="backup@example.test", password=PASSWORD
        )
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "backup.sqlite3"
            call_command("backup_db", str(destination), stdout=StringIO())
            with closing(sqlite3.connect(destination)) as backup:
                self.assertEqual(
                    backup.execute("PRAGMA quick_check").fetchone()[0], "ok"
                )
                self.assertEqual(
                    backup.execute(
                        "SELECT email FROM auth_user WHERE id = ?", (user.pk,)
                    ).fetchone()[0],
                    user.email,
                )
            with self.assertRaises(CommandError):
                call_command("backup_db", str(destination), stdout=StringIO())
