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
from playwright.sync_api import expect, sync_playwright

from .tests import totp_code


class AuthenticationBrowserTests(StaticLiveServerTestCase):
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
                page.get_by_role("heading", name="Make room for yourself.")
            ).to_be_visible()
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
            page.get_by_label("Email").fill(email)
            page.locator("input[name=password1]").fill(password)
            page.locator("input[name=password2]").fill(password)
            page.get_by_role("button", name="Create account", exact=True).click()
            expect(
                page.get_by_role("heading", name="Check your inbox.")
            ).to_be_visible()
            confirmation = re.search(
                r"https?://[^\s]+/accounts/confirm-email/[^\s]+", mail.outbox[-1].body
            ).group()
            page.goto(self.live_server_url + urlparse(confirmation).path)
            page.get_by_role("button", name="Confirm email").click()
            page.get_by_label("Email").fill(email)
            page.get_by_label("Password", exact=False).fill(password)
            page.get_by_role("button", name="Sign in", exact=True).click()
            # Enrollment first asks for a fresh password confirmation.
            expect(page.locator("input[name=password]")).to_be_visible()
            page.locator("input[name=password]").fill(password)
            page.locator("main form button[type=submit]").click()
            expect(page.get_by_role("heading", name="Keep it yours.")).to_be_visible()
            secret = page.locator(".manual-key code").text_content()
            page.get_by_label("Authenticator code").fill(totp_code(secret))
            page.get_by_role("button", name="Connect authenticator").click()
            expect(page.get_by_label("Your recovery codes")).to_be_visible()
            recovery_codes = (
                page.get_by_label("Your recovery codes").input_value().split()
            )
            page.get_by_role("link", name="I've saved my codes").click()
            expect(page.get_by_role("heading", name="You're all set.")).to_be_visible()
            page.set_viewport_size({"width": 1440, "height": 1000})
            page.screenshot(
                path=str(screenshots / "workspace-desktop.png"), full_page=True
            )
            page.get_by_role("link", name="Review account").click()
            expect(page.locator(".account-email")).to_have_text(email)
            page.set_viewport_size({"width": 390, "height": 844})
            self.assertFalse(
                page.evaluate("document.documentElement.scrollWidth > innerWidth")
            )
            page.screenshot(
                path=str(screenshots / "settings-mobile.png"), full_page=True
            )

            page.get_by_role("button", name="Sign out", exact=True).click()
            page.get_by_label("Email").fill(email)
            page.locator("input[name=password]").fill(password)
            page.get_by_role("button", name="Sign in", exact=True).click()
            expect(
                page.get_by_role("heading", name="Just checking it's you.")
            ).to_be_visible()
            page.get_by_label("Code", exact=False).fill("invalid-code")
            page.get_by_role("button", name="Verify and continue").click()
            expect(page.get_by_text("Incorrect code.", exact=True)).to_be_visible()
            page.get_by_label("Code", exact=False).fill(totp_code(secret))
            page.get_by_role("button", name="Verify and continue").click()
            expect(page.get_by_role("heading", name="You're all set.")).to_be_visible()

            page.get_by_role("button", name="Sign out", exact=True).click()
            page.get_by_role("link", name="Forgot your password?").click()
            page.get_by_label("Email").fill(email)
            page.locator("main form button[type=submit]").click()
            reset = re.search(
                r"https?://[^\s]+/accounts/password/reset/key/[^\s]+",
                mail.outbox[-1].body,
            ).group()
            page.goto(self.live_server_url + urlparse(reset).path)
            new_password = secrets.token_urlsafe(24)
            page.locator("input[name=password1]").fill(new_password)
            page.locator("input[name=password2]").fill(new_password)
            page.get_by_role("button", name="Change Password", exact=True).click()
            page.goto(self.live_server_url + "/accounts/login/")
            page.get_by_label("Email").fill(email)
            page.locator("input[name=password]").fill(new_password)
            page.get_by_role("button", name="Sign in", exact=True).click()
            page.get_by_label("Code", exact=False).fill(recovery_codes[0])
            page.get_by_role("button", name="Verify and continue").click()
            expect(page.get_by_role("heading", name="You're all set.")).to_be_visible()
            page.get_by_role("link", name="Review account").click()
            page.get_by_role("link", name="Delete account", exact=True).click()
            page.locator("input[name=password]").fill(new_password)
            page.locator("main form button[type=submit]").click()
            expect(
                page.get_by_role("heading", name="Leaving this space?")
            ).to_be_visible()
            page.get_by_label("Current password").fill(new_password)
            page.get_by_label(
                "I understand that my account will be permanently deleted."
            ).check()
            page.get_by_role("button", name="Permanently delete my account").click()
            expect(
                page.get_by_role("heading", name="Make room for yourself.")
            ).to_be_visible()
            self.assertEqual(errors, [])
            browser.close()
        self.assertFalse(get_user_model().objects.filter(email=email).exists())
