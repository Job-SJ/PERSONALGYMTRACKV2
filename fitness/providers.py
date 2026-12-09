import json
from datetime import timedelta
from email.utils import parsedate_to_datetime
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from .models import Connection, HevyRecord


class ProviderError(Exception):
    def __init__(self, message, status=None, retry_at=None):
        super().__init__(message)
        self.status = status
        self.retry_at = retry_at


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_json(url, *, headers=None, payload=None, timeout=7):
    request = Request(url, headers={"Accept": "application/json", **(headers or {})})
    if payload is not None:
        request.add_header("Content-Type", "application/json")
        request.data = json.dumps(payload).encode()
    try:
        with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            data = response.read(4_000_001)
        if len(data) > 4_000_000:
            raise ValueError
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except HTTPError as error:
        status = error.code
        if status == 429:
            retry_at = timezone.now() + timedelta(minutes=1)
            retry = error.headers.get("Retry-After", "")
            try:
                retry_at = timezone.now() + timedelta(seconds=int(retry))
            except (ValueError, OverflowError):
                try:
                    candidate = parsedate_to_datetime(retry)
                    if candidate.tzinfo:
                        retry_at = candidate
                except (ValueError, TypeError, OverflowError):
                    pass
            raise ProviderError("Service rate limit reached. Try again later.", 429, retry_at) from None
        if status in {401, 403}:
            raise ProviderError("Service declined the credentials or access.", status) from None
        raise ProviderError("Service could not complete the request.", status) from None
    except (OSError, URLError, ValueError, UnicodeError):
        raise ProviderError("Service unavailable or returned invalid data.") from None


def credential_cipher():
    if not settings.INTEGRATION_ENCRYPTION_KEY:
        raise ProviderError("The host must configure INTEGRATION_ENCRYPTION_KEY first.")
    return Fernet(settings.INTEGRATION_ENCRYPTION_KEY.encode())


def encrypt(key):
    return credential_cipher().encrypt(key.encode()).decode()


def decrypt(value):
    try:
        return credential_cipher().decrypt(value.encode()).decode()
    except InvalidToken:
        raise ProviderError("Stored credentials could not be decrypted. Check the host key.") from None


class HevyClient:
    def __init__(self, key, *, max_seconds=22):
        self.headers = {"api-key": key}
        self.deadline = monotonic() + max_seconds

    def get(self, resource, **params):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise ProviderError("Hevy sync timed out. Use the sync_hevy command for a large history.")
        return request_json(
            "https://api.hevyapp.com/v1/" + resource + "?" + urlencode(params),
            headers=self.headers,
            timeout=min(remaining, 7),
        )

    def pages(self, resource, items, *, size=10, **params):
        for page in range(1, 2001):
            result = self.get(resource, page=page, pageSize=size, **params)
            rows = result.get(items)
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise ProviderError("Hevy returned an unexpected data format.")
            yield from rows
            page_count = result.get("page_count")
            if page_count is not None and (type(page_count) is not int or page_count < 0):
                raise ProviderError("Hevy returned invalid pagination.")
            if (page_count is not None and page >= page_count) or (page_count is None and len(rows) < size):
                return
        raise ProviderError("Hevy history exceeded the sync page limit.")


def synchronize(connection, *, full=False, max_seconds=22):
    started = timezone.now()
    if connection.retry_at and connection.retry_at > started:
        raise ProviderError(connection.error or "Wait before syncing again.")
    records = HevyRecord.objects.filter(user=connection.user)
    try:
        client = HevyClient(decrypt(connection.credential), max_seconds=max_seconds)
        changes = {}
        incremental = connection.synced_at is not None and not full
        if incremental:
            since = connection.synced_at - timedelta(minutes=5)
            for event in client.pages("workouts/events", "events", since=since.isoformat()):
                if event["type"] == "deleted":
                    changes.setdefault(event["id"], None)
                elif event["type"] == "updated":
                    workout = event["workout"]
                    changes.setdefault(workout["id"], workout)
                else:
                    raise ValueError
        else:
            changes = {row["id"]: row for row in client.pages("workouts", "workouts")}
        templates = {row["id"]: row for row in client.pages(
            "exercise_templates", "exercise_templates", size=100
        )}
        measurements = {row["date"]: row for row in client.pages(
            "body_measurements", "body_measurements"
        )}
        with transaction.atomic():
            claimed = Connection.objects.filter(
                pk=connection.pk, credential=connection.credential, synced_at=connection.synced_at,
            ).update(synced_at=started, error="", retry_at=None)
            if not claimed:
                raise ProviderError("Connection changed while syncing. Refresh and try again.")
            for kind, entries in (
                ("workout", changes), ("template", templates), ("measurement", measurements)
            ):
                scope = records.filter(kind=kind)
                if kind != "workout" or not incremental:
                    # Delete stale data only after every page was successfully fetched.
                    existing = dict(scope.values_list("external_id", "pk"))
                    stale = [pk for external_id, pk in existing.items() if external_id not in entries]
                    for offset in range(0, len(stale), 500):
                        scope.filter(pk__in=stale[offset:offset + 500]).delete()
                for external_id, row in entries.items():
                    if not isinstance(external_id, str) or not 1 <= len(external_id) <= 64:
                        raise ValueError
                    if row is None:
                        scope.filter(external_id=external_id).delete()
                        continue
                    occurred = None
                    if kind == "workout":
                        occurred = parse_datetime(row["start_time"])
                        if occurred is None or timezone.is_naive(occurred):
                            raise ValueError
                        validate_workout(row)
                        row.pop("media", None)
                    if kind == "template":
                        row.pop("thumbnail_url", None)
                    if kind == "measurement" and parse_date(external_id) is None:
                        raise ValueError
                    if kind == "measurement":
                        row.pop("picture_url", None)
                    if scope.filter(external_id=external_id, payload=row, occurred=occurred).exists():
                        continue
                    scope.update_or_create(
                        user=connection.user, kind=kind, external_id=external_id,
                        defaults={"payload": row, "occurred": occurred},
                    )
    except (KeyError, TypeError, ValueError, ProviderError) as error:
        failure = error if isinstance(error, ProviderError) else ProviderError(
            "Hevy returned an unexpected data format."
        )
        Connection.objects.filter(
            pk=connection.pk, credential=connection.credential, synced_at=connection.synced_at,
        ).update(error=str(failure), retry_at=failure.retry_at)
        raise failure from None


def validate_workout(row):
    exercises = row.get("exercises")
    if not isinstance(exercises, list):
        raise ValueError
    for exercise in exercises:
        if not isinstance(exercise, dict):
            raise ValueError
        for field in ("exercise_template_id", "title"):
            if exercise.get(field) is not None and not isinstance(exercise[field], str):
                raise ValueError
        sets = exercise.get("sets")
        if not isinstance(sets, list) or not all(isinstance(item, dict) for item in sets):
            raise ValueError
        if any(item.get("type") is not None and not isinstance(item["type"], str) for item in sets):
            raise ValueError
