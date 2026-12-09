import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from dotenv import dotenv_values

from .analytics import bodyweights, training
from .coach import ask, local_context
from .models import Bodyweight, Connection, Conversation, FoodEntry, HevyRecord, Message
from .nutrition import discover, totals
from .providers import ProviderError, encrypt, synchronize


class InitializationTests(SimpleTestCase):
    def test_setup_creates_database_and_preserves_keys_on_rerun(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("config", "accounts", "fitness", "static", "scripts"):
                shutil.copytree(settings.BASE_DIR / name, root / name,
                                ignore=shutil.ignore_patterns("__pycache__"))
            for name in (".env.example", "manage.py"):
                shutil.copyfile(settings.BASE_DIR / name, root / name)
            fixture_names = dotenv_values(root / ".env.example")
            env = {name: value for name, value in os.environ.items()
                   if name not in {*fixture_names, "DATA_DIR", "DJANGO_SETTINGS_MODULE"}}
            command = [sys.executable, "scripts/setup_local.py"]
            subprocess.run(command, cwd=root, env=env, check=True, capture_output=True)
            keys = (root / ".env").read_bytes()
            database = root / "data" / "db.sqlite3"
            with closing(sqlite3.connect(database)) as db, db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertTrue({"auth_rate_limits", "auth_user", "fitness_foodentry"} <= tables)
                db.execute("INSERT INTO auth_rate_limits(cache_key,value,expires) VALUES (?,?,?)",
                           ("sentinel", "unchanged", "2099-01-01"))
            subprocess.run(command, cwd=root, env=env, check=True, capture_output=True)
            self.assertEqual(keys, (root / ".env").read_bytes())
            with closing(sqlite3.connect(database)) as db, db:
                self.assertEqual(db.execute("SELECT value FROM auth_rate_limits WHERE cache_key='sentinel'").fetchone(),
                                 ("unchanged",))
                db.execute("INSERT INTO auth_user(username,password,is_superuser,first_name,last_name,email,is_staff,is_active,date_joined) VALUES (?,?,?,?,?,?,?,?,?)",
                           ("local", "", False, "", "", "", False, True, "2026-01-01"))
                db.execute("INSERT INTO fitness_connection(provider,credential,error,model,consent,daily_limit,user_id) VALUES (?,?,?,?,?,?,1)",
                           ("hevy", "existing encrypted key", "", "", False, 5))
            env_file = root / ".env"
            env_file.write_text("\n".join(line for line in keys.decode().splitlines()
                                         if not line.startswith("INTEGRATION_ENCRYPTION_KEY=")))
            refused = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("Restore INTEGRATION_ENCRYPTION_KEY", refused.stderr)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
                       EMAIL_HOST="smtp.example.test", EMAIL_PORT=587,
                       DEFAULT_FROM_EMAIL="Gym <sender@example.test>",
                       EMAIL_HOST_USER="synthetic", EMAIL_HOST_PASSWORD="private-password")
    @patch("accounts.management.commands.check_email.send_mail", return_value=1)
    def test_smtp_check_and_delivery_hide_credentials(self, send):
        output = StringIO()
        call_command("check_email", stdout=output)
        send.assert_not_called()
        call_command("check_email", to="recipient@example.test", stdout=output)
        send.assert_called_once()
        self.assertNotIn("private-password", output.getvalue())
        send.side_effect = OSError("private-password")
        with self.assertRaisesMessage(CommandError, "SMTP failed") as caught:
            call_command("check_email", to="recipient@example.test", stdout=output)
        self.assertNotIn("private-password", str(caught.exception))


@override_settings(INTEGRATION_ENCRYPTION_KEY=Fernet.generate_key().decode(), HEVY_COACH_SHARING=False)
class FitnessTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("alex", "alex@example.test")
        self.other = get_user_model().objects.create_user("sam", "sam@example.test")
        self.today = timezone.localdate()

    def authenticate(self):
        self.client.force_login(self.user)
        EmailAddress.objects.create(user=self.user, email=self.user.email, primary=True, verified=True)
        totp = Authenticator.objects.create(user=self.user, type=Authenticator.Type.TOTP, data={})
        session = self.client.session
        session["verified_totp_enrollment"] = [str(self.user.pk), totp.pk]
        session.save()

    def workout(self, identity, days_ago, kg=100):
        start = timezone.now() - timedelta(days=days_ago)
        return {
            "id": identity, "title": "Workout", "start_time": start.isoformat(),
            "end_time": (start + timedelta(minutes=45)).isoformat(),
            "exercises": [
                {"title": "Bench press", "exercise_template_id": "bench", "notes": "private note",
                 "sets": [{"type": "normal", "weight_kg": kg, "reps": 5},
                          {"type": "warmup", "weight_kg": 150, "reps": 3},
                          {"type": "normal", "weight_kg": 150, "reps": None}]},
                {"title": "Assisted pull-up", "exercise_template_id": "pull",
                 "sets": [{"type": "normal", "weight_kg": 40, "reps": 6}]},
            ],
        }

    def test_fitness_routes_require_mfa_and_scope_writes(self):
        route = reverse("calories")
        for name in ("workspace", "hevy", "calories", "progress", "coach", "settings", "fitness_export"):
            response = self.client.get(reverse(name))
            self.assertIn("/accounts/login/", response["Location"])
        self.authenticate()
        entry = FoodEntry.objects.create(user=self.other, day=self.today, name="Sam food",
                                         meal="lunch", grams=100)
        convo = Conversation.objects.create(user=self.other, title="Sam private chat")
        self.assertNotContains(self.client.get(route), "Sam food")
        self.assertEqual(self.client.post(route, {"id": entry.pk, "action": "delete"}).status_code, 404)
        self.assertEqual(self.client.get(reverse("conversation", args=[convo.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("conversation", args=[convo.pk]), {
            "action": "delete",
        }).status_code, 404)
        self.assertTrue(FoodEntry.objects.filter(pk=entry.pk).exists())
        self.assertTrue(Conversation.objects.filter(pk=convo.pk).exists())

    def test_export_is_scoped_and_excludes_integration_secrets(self):
        password = "Synthetic-export-password-17!"
        self.user.set_password(password)
        self.user.save(update_fields=["password"])
        self.authenticate()
        token = "synthetic-export-secret"
        Connection.objects.create(user=self.user, provider="hevy", credential=encrypt(token))
        FoodEntry.objects.create(user=self.user, day=self.today, name="Own oats",
                                 meal="breakfast", grams=40)
        FoodEntry.objects.create(user=self.other, day=self.today, name="Other oats",
                                 meal="breakfast", grams=200)
        url = reverse("fitness_export")
        challenge = self.client.get(url)
        self.assertEqual(challenge.status_code, 302)
        self.client.post(challenge["Location"], {"password": password})
        response = self.client.get(url)
        self.assertContains(response, "Own oats")
        self.assertNotContains(response, "Other oats")
        self.assertNotContains(response, token)
        self.assertNotContains(response, "credential")
        self.assertIn("attachment", response["Content-Disposition"])

    def test_logging_servings_edit_and_copy_keep_unknown_nutrients(self):
        self.authenticate()
        yesterday = self.today - timedelta(days=1)
        route = reverse("calories")
        response = self.client.post(f"{route}?date={yesterday}", {
            "action": "add", "name": "Oats", "meal": "breakfast", "serving": "30",
            "servings": "1.5", "kcal": "350", "protein": "", "fat": "0", "favorite": "on",
        })
        self.assertEqual(response.status_code, 302)
        entry = FoodEntry.objects.get(user=self.user)
        self.assertEqual(entry.grams, Decimal("45"))
        self.assertEqual(totals([entry])["kcal"]["value"], Decimal("157.5"))
        self.assertEqual(totals([entry])["protein"], {"value": None, "missing": 1})
        self.assertEqual(totals([entry])["fat"]["value"], Decimal("0"))
        self.assertContains(self.client.get(f"{route}?date={yesterday}&saved={entry.pk}"), "Oats")
        for _ in range(2):
            self.client.post(route, {"action": "copy", "source": yesterday, "meal": "breakfast"})
        copied = FoodEntry.objects.get(user=self.user, day=self.today)
        self.assertFalse(copied.favorite)
        self.assertEqual(self.client.post(route, {
            "action": "edit", "id": copied.pk, "name": "Porridge", "meal": "lunch", "grams": 60,
        }).status_code, 302)
        self.assertContains(self.client.get(route), "Porridge")

    @patch("fitness.nutrition.request_json")
    def test_open_food_facts_normalization_and_cache(self, remote):
        remote.return_value = {"hits": [{
            "code": "12345678", "product_name": "Oats", "serving_quantity": 40,
            "serving_quantity_unit": "g",
            "nutriments": {"energy-kcal_100g": 370, "proteins_100g": None, "fat_100g": -10},
        }]}
        first = discover("Oats")
        self.assertEqual(discover("oats"), first)
        remote.assert_called_once()
        self.assertEqual(urlsplit(remote.call_args.args[0]).hostname, "search.openfoodfacts.org")
        self.assertEqual(first[0]["grams"], "40.00")
        self.assertEqual(first[0]["protein"], "")
        self.assertEqual(first[0]["fat"], "")

    @patch("fitness.providers.request_json")
    def test_full_and_incremental_hevy_sync(self, remote):
        connection = Connection.objects.create(user=self.user, provider="hevy", credential=encrypt("key"))
        self.assertNotEqual(connection.credential, "key")
        initial = self.workout("one", 2)
        second = self.workout("two", 1)
        same_id = HevyRecord.objects.create(user=self.other, kind="workout",
                                            external_id="two", payload=second)
        incremental = False

        def response(url, **kwargs):
            parts = urlsplit(url)
            self.assertEqual(parts.hostname, "api.hevyapp.com")
            self.assertEqual(kwargs["headers"], {"api-key": "key"})
            query = parse_qs(parts.query)
            if parts.path.endswith("/workouts"):
                workout = initial if query["page"] == ["1"] else second
                return {"page_count": 2, "workouts": [workout]}
            if parts.path.endswith("/events"):
                self.assertIn("since", query)
                self.assertTrue(incremental)
                updated = {**initial, "title": "Updated"}
                return {"page_count": 1, "events": [
                    {"type": "updated", "workout": updated}, {"type": "deleted", "id": "two"},
                ]}
            if parts.path.endswith("/exercise_templates"):
                return {"page_count": 1, "exercise_templates": [
                    {"id": "bench", "type": "weight_reps", "primary_muscle_group": "chest"},
                ]}
            return {"page_count": 1, "body_measurements": [{"date": self.today.isoformat(), "weight_kg": 80}]}

        remote.side_effect = response
        synchronize(connection)
        connection.refresh_from_db()
        self.assertEqual(HevyRecord.objects.filter(user=self.user, kind="workout").count(), 2)
        self.assertEqual(bodyweights(self.user), [(self.today, 80)])
        incremental = True
        for _ in range(2):
            synchronize(connection)
            connection.refresh_from_db()
        own = HevyRecord.objects.get(user=self.user, kind="workout")
        self.assertEqual(own.payload["title"], "Updated")
        self.assertTrue(HevyRecord.objects.filter(pk=same_id.pk).exists())
        last_success = connection.synced_at
        remote.side_effect = ProviderError("Rate limited", 429, timezone.now() + timedelta(minutes=2))
        with self.assertRaises(ProviderError):
            synchronize(connection)
        connection.refresh_from_db()
        self.assertEqual(connection.synced_at, last_success)
        self.assertGreater(connection.retry_at, timezone.now())
        self.assertEqual(HevyRecord.objects.get(pk=own.pk).payload["title"], "Updated")

    def test_progress_excludes_assisted_incomplete_and_warmups(self):
        for identity, kind, muscle in (("bench", "weight_reps", "chest"),
                                       ("pull", "assisted_bodyweight_reps", "back")):
            HevyRecord.objects.create(user=self.user, kind="template", external_id=identity,
                                      payload={"type": kind, "primary_muscle_group": muscle})
        for owner, days, kg in ((self.user, 1, 100), (self.user, 9, 90), (self.other, 0, 500)):
            payload = self.workout(str(days), days, kg)
            HevyRecord.objects.create(user=owner, kind="workout", external_id=str(days),
                                      occurred=timezone.now() - timedelta(days=days), payload=payload)
        result = training(self.user, 7)
        self.assertEqual(result["volume"], [500, 450])
        self.assertEqual(result["frequency"], [1, 1])
        self.assertEqual(dict(result["muscles"]), {"chest": 1, "back": 1})
        self.assertEqual(result["records"][0][2:], (100, 5))
        self.assertEqual(result["progression"][0]["peak"], 116.7)
        self.assertEqual(result["progression"][0]["prior"], 105)
        self.assertEqual(training(self.user, 7, muscle="back")["progression"], [])

    @patch("fitness.coach.request_json")
    def test_coach_consent_scoping_privacy_and_usage(self, remote):
        conversation = Conversation.objects.create(user=self.user, title="My chat")
        other = Conversation.objects.create(user=self.other, title="Other chat")
        values = {"prompt": "How am I doing?", "context": "nutrition", "period": 7, "exercise": ""}
        Bodyweight.objects.create(user=self.user, day=self.today, kg=81)
        Bodyweight.objects.create(user=self.other, day=self.today, kg=199)
        HevyRecord.objects.create(user=self.user, kind="measurement", external_id=self.today.isoformat(),
                                  payload={"weight_kg": 83})
        token = "synthetic-token"
        connection = Connection.objects.create(user=self.user, provider="openrouter",
                                               credential=encrypt(token), model="vendor/model",
                                               daily_limit=1)
        self.assertNotEqual(connection.credential, token)
        with self.assertRaises(ProviderError):
            ask(self.user, conversation, values)
        remote.assert_not_called()
        connection.consent = True
        connection.save()
        with self.assertRaises(ProviderError):
            ask(self.user, other, values)
        with self.assertRaises(ProviderError):
            local_context(self.user, "training", 7)
        remote.return_value = {"choices": [{"message": {"content": "Your recorded weight was 81 kg."}}]}
        ask(self.user, conversation, values)
        payload = remote.call_args.kwargs["payload"]
        self.assertTrue(payload["provider"]["zdr"])
        outbound = json.dumps(payload)
        self.assertIn("81.0", outbound)
        self.assertNotIn("199.0", outbound)
        self.assertNotIn(token, outbound)
        self.assertNotIn(self.user.email, outbound)
        self.assertEqual(Message.objects.filter(conversation=conversation).count(), 2)
        with self.assertRaisesMessage(ProviderError, "Daily coach request limit"):
            ask(self.user, conversation, values)
        remote.assert_called_once()
        self.user.delete()
        self.assertFalse(Message.objects.filter(conversation=conversation).exists())
        self.assertFalse(Connection.objects.filter(credential=connection.credential).exists())
