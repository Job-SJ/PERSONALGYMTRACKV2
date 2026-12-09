"""Optional real-browser journey. Run explicitly; see README for installation."""

import os
import re
import secrets
from pathlib import Path
from urllib.parse import urlparse

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from .tests import totp_code


class AuthenticationBrowserTests(StaticLiveServerTestCase):
    def check_layout(self, page, heading):
        expect(page.get_by_role("heading", name=heading, level=1)).to_be_visible()
        viewport = page.viewport_size
        for width in (320, 390, 768, 1440):
            with self.subTest(page=heading, width=width):
                page.set_viewport_size({"width": width, "height": 900})
                self.assertFalse(page.evaluate("document.documentElement.scrollWidth > innerWidth"))
                duplicate_ids = page.locator("[id]").evaluate_all(
                    "(nodes) => nodes.map(n => n.id).filter((id, i, ids) => ids.indexOf(id) !== i)"
                )
                self.assertEqual(duplicate_ids, [])
        page.set_viewport_size(viewport)

    @override_settings(
        REGISTRATION_OPEN=False,
        EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend",
    )
    def test_console_delivery_and_public_status_pages(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("BROWSER_CHANNEL"))
            page = browser.new_page(viewport={"width": 390, "height": 844})
            for path, heading in (
                (reverse("account_email_verification_sent"), "Verify your email"),
                (reverse("account_reset_password_done"), "Password reset requested"),
                (reverse("account_signup"), "Registration closed"),
                ("/accounts/confirm-email/invalid-key/", "Verification link unavailable"),
                ("/nonexistent-fitness-page/", "Page not found"),
            ):
                page.goto(self.live_server_url + path)
                self.check_layout(page, heading)
                if path in (reverse("account_email_verification_sent"), reverse("account_reset_password_done")):
                    expect(page.get_by_text("development terminal", exact=False)).to_be_visible()
            browser.close()

    def test_browser_journey_and_responsive_layout(self):
        cache.clear()
        screenshots = Path(".local/screenshots")
        screenshots.mkdir(parents=True, exist_ok=True)
        password = secrets.token_urlsafe(24)
        email = "browser@example.test"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("BROWSER_CHANNEL"))
            context = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on(
                "console",
                lambda message: (
                    errors.append(message.text) if message.type == "error" else None
                ),
            )
            page.goto(self.live_server_url)
            expect(
                page.get_by_role("heading", name="Sign in")
            ).to_be_visible()
            self.check_layout(page, "Sign in")
            page.screenshot(
                path=str(screenshots / "sign-in-desktop.png"), full_page=True
            )
            for width in (320, 390, 768):
                page.set_viewport_size({"width": width, "height": 844})
                self.assertFalse(
                    page.evaluate("document.documentElement.scrollWidth > innerWidth")
                )
            page.set_viewport_size({"width": 390, "height": 844})
            page.screenshot(
                path=str(screenshots / "sign-in-mobile.png"), full_page=True
            )
            page.get_by_role("button", name="Switch to light theme").click()
            expect(page.locator("html")).to_have_attribute("data-theme", "light")
            page.reload()
            expect(page.locator("html")).to_have_attribute("data-theme", "light")
            page.screenshot(path=str(screenshots / "sign-in-light.png"), full_page=True)
            page.get_by_role("button", name="Switch to dark theme").click()

            page.get_by_role("link", name="Create an account").click()
            self.check_layout(page, "Create an account")
            page.get_by_label("Email").fill(email)
            page.locator("input[name=password1]").fill(password)
            page.locator("input[name=password2]").fill(password)
            page.get_by_role("button", name="Create account", exact=True).click()
            expect(
                page.get_by_role("heading", name="Verify your email")
            ).to_be_visible()
            self.check_layout(page, "Verify your email")
            expect(page.get_by_text("Open the verification link in your inbox", exact=False)).to_be_visible()
            confirmation = re.search(
                r"https?://[^\s]+/accounts/confirm-email/[^\s]+", mail.outbox[-1].body
            ).group()
            page.goto(self.live_server_url + urlparse(confirmation).path)
            self.check_layout(page, "Confirm your email")
            page.get_by_role("button", name="Confirm email").click()
            page.get_by_label("Email").fill(email)
            page.get_by_label("Password", exact=False).fill(password)
            page.get_by_role("button", name="Sign in", exact=True).click()
            # Enrollment first asks for a fresh password confirmation.
            expect(page.locator("input[name=password]")).to_be_visible()
            self.check_layout(page, "Confirm Access")
            page.locator("input[name=password]").fill(password)
            page.locator("main form button[type=submit]").click()
            self.check_layout(page, "Set up your authenticator")
            secret = page.locator(".manual-key code").text_content()
            page.get_by_label("Authenticator code").fill(totp_code(secret))
            page.get_by_role("button", name="Connect authenticator").click()
            expect(page.get_by_label("Your recovery codes")).to_be_visible()
            self.check_layout(page, "Recovery codes")
            recovery_codes = (
                page.get_by_label("Your recovery codes").input_value().split()
            )
            page.get_by_role("link", name="I've saved my codes").click()
            expect(page.get_by_role("heading", name="Overview")).to_be_visible()
            page.set_viewport_size({"width": 1440, "height": 1000})
            page.screenshot(
                path=str(screenshots / "workspace-desktop.png"), full_page=True
            )
            page.get_by_role("link", name="Account", exact=True).click()
            expect(page.locator(".account-email")).to_have_text(email)
            self.check_layout(page, "Account and settings")
            page.set_viewport_size({"width": 390, "height": 844})
            self.assertFalse(
                page.evaluate("document.documentElement.scrollWidth > innerWidth")
            )
            page.screenshot(
                path=str(screenshots / "settings-mobile.png"), full_page=True
            )
            for name, heading in (
                ("account_change_password", "Change Password"),
                ("mfa_index", "Two-factor settings"),
                ("mfa_view_recovery_codes", "Recovery codes"),
                ("mfa_generate_recovery_codes", "Recovery Codes"),
                ("account_email", "Email Addresses"),
            ):
                page.goto(self.live_server_url + reverse(name))
                self.check_layout(page, heading)
            page.goto(self.live_server_url + "/workspace/")
            nav = page.get_by_role("navigation", name="Fitness workspace")
            for label in ("Overview", "Hevy", "Calories", "Progress", "Coach"):
                nav.get_by_role("link", name=label, exact=True).click()
                expect(page.get_by_role("heading", name=label, exact=True)).to_be_visible()
                self.check_layout(page, label)
            page.locator("header").get_by_role("button", name="Switch to light theme").click()
            page.reload()
            expect(page.locator("html")).to_have_attribute("data-theme", "light")
            page.locator("header").get_by_role("button", name="Switch to dark theme").click()
            page.get_by_label("Title").fill("Training notes")
            page.get_by_role("button", name="New conversation").click()
            expect(page.get_by_role("heading", name="Training notes")).to_be_visible()
            self.check_layout(page, "Coach")
            page.get_by_text("Manage conversation", exact=True).click()
            page.locator("details").get_by_label("Title").fill("Training log")
            page.get_by_role("button", name="Rename", exact=True).click()
            expect(page.get_by_role("heading", name="Training log")).to_be_visible()
            nav.get_by_role("link", name="Calories", exact=True).click()
            food_form = page.locator("#food-form")
            food_form.get_by_label("Meal").select_option("breakfast")
            food_form.get_by_label("Name").fill("Browser oats")
            food_form.get_by_label("Quantity (g)").fill("40")
            food_form.get_by_label("Calories per 100 g (kcal)").fill("350")
            page.get_by_role("button", name="Add food").click()
            expect(page.get_by_text("Browser oats", exact=False)).to_be_visible()
            expect(page.get_by_text("140.0", exact=True)).to_be_visible()
            page.screenshot(path=str(screenshots / "calories-mobile.png"), full_page=True)

            page.get_by_role("button", name="Sign out", exact=True).click()
            page.get_by_label("Email").fill(email)
            page.locator("input[name=password]").fill(password)
            page.get_by_role("button", name="Sign in", exact=True).click()
            expect(
                page.get_by_role("heading", name="Two-factor authentication")
            ).to_be_visible()
            self.check_layout(page, "Two-factor authentication")
            page.get_by_label("Code", exact=False).fill("invalid-code")
            page.get_by_role("button", name="Verify and continue").click()
            expect(page.get_by_text("Incorrect code.", exact=True)).to_be_visible()
            page.get_by_label("Code", exact=False).fill(totp_code(secret))
            page.get_by_role("button", name="Verify and continue").click()
            expect(page.get_by_role("heading", name="Overview")).to_be_visible()

            page.get_by_role("button", name="Sign out", exact=True).click()
            page.get_by_role("link", name="Forgot your password?").click()
            self.check_layout(page, "Password Reset")
            page.get_by_label("Email").fill(email)
            page.locator("main form button[type=submit]").click()
            self.check_layout(page, "Password reset requested")
            reset = re.search(
                r"https?://[^\s]+/accounts/password/reset/key/[^\s]+",
                mail.outbox[-1].body,
            ).group()
            page.goto(self.live_server_url + urlparse(reset).path)
            self.check_layout(page, "Change Password")
            new_password = secrets.token_urlsafe(24)
            page.locator("input[name=password1]").fill(new_password)
            page.locator("input[name=password2]").fill(new_password)
            page.get_by_role("button", name="Change Password", exact=True).click()
            self.check_layout(page, "Change Password")
            page.goto(self.live_server_url + "/accounts/login/")
            page.get_by_label("Email").fill(email)
            page.locator("input[name=password]").fill(new_password)
            page.get_by_role("button", name="Sign in", exact=True).click()
            page.get_by_label("Code", exact=False).fill(recovery_codes[0])
            page.get_by_role("button", name="Verify and continue").click()
            expect(page.get_by_role("heading", name="Overview")).to_be_visible()
            page.get_by_role("link", name="Account", exact=True).click()
            page.get_by_role("link", name="Delete account", exact=True).click()
            self.check_layout(page, "Confirm Access")
            page.locator("input[name=password]").fill(new_password)
            page.locator("main form button[type=submit]").click()
            expect(
                page.get_by_role("heading", name="Delete account")
            ).to_be_visible()
            self.check_layout(page, "Delete account")
            page.get_by_label("Current password").fill(new_password)
            page.get_by_label(
                "I understand that my account will be permanently deleted."
            ).check()
            page.get_by_role("button", name="Permanently delete my account").click()
            expect(
                page.get_by_role("heading", name="Sign in")
            ).to_be_visible()
            self.assertEqual(errors, [])
            browser.close()
        self.assertFalse(get_user_model().objects.filter(email=email).exists())
