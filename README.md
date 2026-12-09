# PERSONALGYMTRACK

A small, self-hosted personal fitness application. This rebuild exists to keep the software understandable, the data local, and hosting straightforward.

The workspace includes a nutrition log, read-only Hevy history, local strength and bodyweight analytics, and an optional OpenRouter coach. Verified email and TOTP are required to sign in.

## Stack and structure

Python 3.11 or newer, Django 5.2 LTS, SQLite, Django templates, plain CSS and a small theme switcher. There are no external fonts, analytics, frontend build tools or authentication providers.

- `config/`: configuration, URLs, WSGI and sanitized logging.
- `accounts/`: registration policy, access control, account deletion, encrypted sessions and tests.
- `fitness/`: fitness records, integration clients, analytics and coach.
- `templates/`, `static/`: the interface, including light and dark themes.
- `scripts/`: local configuration and container startup.

django-allauth owns authentication, email verification, TOTP and recovery codes. `cryptography` provides Fernet encryption for authenticator secrets and server-side session contents, including pending enrollment secrets. WhiteNoise serves static files; Gunicorn runs the Linux container. python-dotenv loads local configuration. Django's default password hashers and the libraries' own migrations are used. Fitness tables are created by additive Django migrations.

## Local development

From the repository directory, use Python 3.11 or a newer version supported by Django 5.2.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/setup_local.py
python manage.py runserver 127.0.0.1:8000
```

On Windows PowerShell, call the virtual environment directly.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts/setup_local.py
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Use `python -m venv .venv` if you have Python installed and the `py` launcher is unavailable.

Open **http://127.0.0.1:8000**. Start with a synthetic address such as `alex@example.test`. Verification and password-reset emails appear in the terminal; development does not send real mail. Open the verification link, confirm the address, sign in, and connect an authenticator app. Save the recovery codes when shown. An additional password confirmation is required before initial enrollment.

Setup creates `.env` and generates independent Django, MFA and integration keys. It then applies Django migrations, creates the `auth_rate_limits` table and checks the configuration. Re-running setup preserves existing values and accounts. If an existing database has credentials and a key is missing, restore the original key from your backup. The database lives at `data/db.sqlite3` unless `DATA_DIR` is set. Git ignores configuration, SQLite files, backups and local screenshots. Keep personal installations out of shared or synchronized folders.

## Configuration

See [.env.example](.env.example). Environment variables take precedence over `.env`.

| Variable | Purpose |
| --- | --- |
| `DJANGO_DEBUG` | `true` for local development; production defaults to `false`. |
| `DJANGO_SECRET_KEY` | Random Django signing key, at least 50 characters. |
| `MFA_ENCRYPTION_KEY` | Independent Fernet key. Keep it separate from database backups. |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hostnames, without schemes or ports. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Comma-separated HTTPS origins for production. |
| `DJANGO_TRUST_PROXY` | Enable only behind the documented trusted reverse proxy. |
| `REGISTRATION_OPEN` | `false` closes registration; existing users can still sign in. |
| `REGISTRATION_ALLOWED_EMAILS` | Optional comma-separated allowlist when registration is open. |
| `DJANGO_TIME_ZONE` | IANA time zone for diary dates and workout comparisons, such as `Europe/Amsterdam`. Defaults to UTC. |
| `INTEGRATION_ENCRYPTION_KEY` | Separate Fernet key for Hevy and OpenRouter credentials. Required to connect either provider. |
| `HEVY_COACH_SHARING` | Defaults to `false`. Enable only after Hevy approves the relevant AI use. |
| `OPEN_FOOD_FACTS_CONTACT` | Optional public operator contact used in the Open Food Facts User-Agent. |
| `DATA_DIR` | Private database directory; defaults to `data/`, `/data` in Docker. |
| `EMAIL_BACKEND` | Console in development; SMTP in production. |
| `DEFAULT_FROM_EMAIL` | Sending address; use a real permitted sender in production. |
| `EMAIL_HOST`, `EMAIL_PORT` | SMTP server and port; port defaults to 587. |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | SMTP credentials, if required. |
| `EMAIL_USE_TLS`, `EMAIL_USE_SSL` | STARTTLS or implicit TLS. Enable one, never both. |

Production requires Django and MFA keys, explicit allowed hosts and an SMTP backend. The separate integration key is required when connecting Hevy or OpenRouter. Keep existing keys when upgrading. Key rotation requires an operator-managed migration.

## SMTP delivery

Development uses the console backend from `.env.example`. The verification and reset screens point to the terminal that is running Django. Open the link printed there to continue.

For real email, update these values in your existing `.env` and restart the app.

```dotenv
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
DEFAULT_FROM_EMAIL=PERSONALGYMTRACK <noreply@example.com>
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=
EMAIL_USE_TLS=true
EMAIL_USE_SSL=false
```

Use your provider's SMTP host and an approved sender address. Fill in the credentials if the provider requires them. For implicit TLS on port 465, set `EMAIL_USE_TLS=false` and `EMAIL_USE_SSL=true`.

```sh
python manage.py check_email
python manage.py check_email --to recipient@example.com
```

The first command validates configuration without connecting. The second reports whether the SMTP server accepted a test message. Check the recipient inbox to confirm delivery. For Docker, prefix the commands with `docker compose exec web`.

## Hevy

In **Account → Hevy connection**, enter your personal API key from the [Hevy developer settings](https://hevy.com/settings). A personal key requires Hevy Pro. Open **Hevy → Import workout history** to run the initial full import. Later refreshes read update and delete events with a short overlap. **Reconcile full history** re-reads all workouts. The app reads workouts, exercise templates and body measurements with GET requests and keeps a local copy. Media files are omitted. For a history too large for the web request, use:

```sh
python manage.py sync_hevy --user-id 1
python manage.py sync_hevy --user-id 1 --full
```

Replace `1` with the account’s actual Django user ID. Find it with `python manage.py shell` and `get_user_model().objects.values_list("id", "email")` after importing `get_user_model` from `django.contrib.auth`. A 429 response blocks further sync attempts until the indicated retry time. If a sync fails, the last successful snapshot remains available. Disconnecting removes the connection and local Hevy imports. Use this as a personal Hevy companion and review [Hevy’s developer terms](https://developers.hevy.com/terms) before offering the integration to others. A public OAuth integration requires separate registration and review.

## Nutrition and progress

The food log works with manual entries. Enter the weight eaten or the serving size and number of servings. Each nutrient scales from its per-100 g value. Unknown values stay blank, partial totals display a missing-entry count, and empty days represent missing observations. Copy a meal into an empty destination meal and mark entries as favorites to reuse them. Product search and barcode lookup send only the search term or barcode to [Open Food Facts](https://world.openfoodfacts.org/). A browser with native BarcodeDetector support can scan locally over HTTPS or loopback. Package labels take precedence over database values.

Open Food Facts product data is attributed in the log and available under the [ODbL](https://opendatacommons.org/licenses/odbl/1-0/). The app only queries on submit and caches name results for an hour and barcode results for a day. Empty results expire after five minutes. Product data imported into a diary appears in that user’s export. Review ODbL obligations before redistributing copied product data.

Progress compares the last 7, 30 or 90 calendar days with the preceding equal-length period. Frequency counts imported workouts, while active days count unique workout dates. Filtered frequency counts workouts containing the selected exercise or muscle group. Weekly counts use Monday starts and can cover partial weeks. Muscle counts credit a working set to its primary muscle once when valid reps are available. Load metrics use positive external weights and complete reps from Hevy `weight_reps` exercises. Warm-ups, assisted lifts, bodyweight movements and unknown exercise types are excluded from load metrics. Volume adds recorded kg × reps. An actual load record is the first logged set to exceed the best earlier load for that exercise. Estimated 1RM uses actual weight for one rep and Epley (kg × (1 + reps ÷ 30)) for 2–10 reps. A possible plateau requires at least four recent and two earlier training days, with peak estimates within 2%. Treat it as an observation about logged sets. When both sources contain a weigh-in for a given date, the manually recorded weight takes precedence.

## Optional coach

In **Account → Optional AI coach**, enter your own [OpenRouter](https://openrouter.ai/) key, a model ID in `provider/model` format and a daily request limit. Grant consent explicitly and select the context to include with each message. OpenRouter receives the current question and selected summaries. Past turns are saved locally for reference. Nutrition context contains dated calorie and protein totals, relevant goals and manual bodyweight. Training context includes bounded summaries of workout dates, duration, volume, muscle counts, actual load records and estimated strength. Enable Hevy-derived summaries only for an approved use. Notes, images, passwords, integration credentials and account identifiers are excluded from the summary. Avoid pasting secrets into chat.

The request requires OpenRouter’s ZDR and data-collection-denial routing controls. Configure strict retention in your OpenRouter account if required, and review the [provider options](https://openrouter.ai/docs/guides/get-started/sovereign-ai) and [retention controls](https://openrouter.ai/blog/insights/zero-data-retention/) for your account. Models without eligible endpoints fail with an error. Requests have a daily count cap and an output-token cap. The local count includes failed provider attempts. Responses return as a whole after completion. The rest of the app works without OpenRouter.

## Authentication and privacy

Every application route is protected by default. Only explicitly listed authentication and enrollment routes are exempt. Access to the workspace requires a verified primary email, an enrolled TOTP authenticator, and evidence of successful MFA in the current server-side session. Staff status provides no bypass, and no admin site is exposed.

Authentication attempts use allauth rate limits backed by a shared database cache. The supplied production server runs **one synchronous worker** to keep SQLite and cache updates simple. Do not increase workers or threads without reviewing rate-limit atomicity and database concurrency. The Caddy example overwrites forwarded headers; the app port must remain bound to loopback.

Password recovery does not reset or bypass MFA. Recovery codes are single-use and shown once; regenerating them invalidates the previous set. Transfer your authenticator through its own backup/export feature when replacing a device. Turning MFA off, email changes and administrative MFA recovery are deliberately unavailable. Losing both your authenticator and recovery codes means there is no self-service recovery path.

Account deletion requires a recent authentication check, the current password and an explicit confirmation. It removes the user's account, authenticators, email records, associated sessions, fitness records and coach history. The data export requires recent authentication and excludes credentials and security secrets. Theme preference stays in browser storage. Existing backups retain deleted data until they expire. Keep a documented backup retention period.

Run `python manage.py clearsessions` regularly. For public registration, review abandoned accounts with `python manage.py prune_unverified`; add `--delete` to remove unverified, non-staff accounts older than seven days. Registration is rate limited but this is not a DDoS protection service.

## Self-hosting

Use a Linux host with Docker Compose and Caddy. Create `.env` using the local setup above, then configure it for the server:

```dotenv
DJANGO_DEBUG=false
DJANGO_ALLOWED_HOSTS=gym.example.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://gym.example.com
DJANGO_TRUST_PROXY=true
REGISTRATION_OPEN=false
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
DEFAULT_FROM_EMAIL=PERSONALGYMTRACK <noreply@example.com>
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_USE_TLS=true
EMAIL_USE_SSL=false
```

Keep the generated keys and add the SMTP credentials required by your mail server. Protect `.env` with `chmod 600 .env`. To admit the first user, temporarily set `REGISTRATION_OPEN=true` and put their address in `REGISTRATION_ALLOWED_EMAILS`. Close registration afterward and recreate the container to apply changes.

```sh
docker compose up -d --build
docker compose logs web
```

Startup applies migrations, creates the rate-limit cache table, collects static files and checks production settings before starting Gunicorn. The container runs as UID 10001, with the SQLite database in the persistent `pgt_data` volume. The only published port is `127.0.0.1:8000`; the database has no network port. Do not use `docker compose down -v` unless you intend to delete the data volume.

Copy [Caddyfile.example](Caddyfile.example) into your host's Caddy configuration, replace the hostname, point DNS to the server and allow ports 80/443. Caddy handles certificates and proxies to the loopback app port. The app enables HTTPS redirects, secure cookies and HSTS in production. Keep this dedicated hostname on HTTPS. No paid cloud service is required; SMTP may be self-hosted.

Before upgrades, make a backup, review dependency release notes, run the tests and rebuild with `docker compose build --pull`. Direct dependencies are pinned in `requirements.txt`; keep them current. Linux container and SMTP delivery must be checked on the actual deployment host.

## Backups and restoration

Create a consistent snapshot with SQLite's backup API, rather than copying an active database file:

```sh
python manage.py backup_db backups/pgt-2026-12-02.sqlite3
# Docker:
docker compose exec web python manage.py backup_db /data/backups/pgt-2026-12-02.sqlite3
docker compose cp web:/data/backups/pgt-2026-12-02.sqlite3 ./backups/pgt-2026-12-02.sqlite3
```

The command refuses to overwrite a file and runs an integrity check. Copy backups off the host into access-controlled, encrypted storage. The database itself is **not fully encrypted**: email addresses and fitness data require filesystem or backup encryption. Store `.env`/encryption keys securely and separately; the matching keys are needed to restore MFA and integration credentials.

For restoration, stop the app, preserve the current database, and restore the snapshot using the same application version and keys. For a local installation, replace `data/db.sqlite3`. For Docker, with the existing container stopped:

```sh
docker compose stop web
docker compose cp ./backups/pgt-2026-12-02.sqlite3 web:/data/db.sqlite3
docker compose run --rm --no-deps --user 0 web chown 10001:10001 /data/db.sqlite3
docker compose run --rm --no-deps web python manage.py shell -c "from django.contrib.sessions.models import Session; Session.objects.all().delete()"
docker compose start web
```

Restore only a cleanly stopped database; remove any old SQLite journal/WAL sidecars before replacement if the host had an unclean shutdown. Restore into an isolated copy first, run `PRAGMA integrity_check`, then test sign-in, TOTP and a new backup. Clear sessions after restoration so old sessions do not become valid again. Take care that restoring an older snapshot can also restore deleted users and previously used recovery codes; reconcile deletions and regenerate affected recovery codes before reopening access.

## Verification

```sh
python manage.py test --settings=config.test_settings
python manage.py makemigrations --check --dry-run --settings=config.test_settings
python manage.py check --deploy --fail-level WARNING  # with production configuration
```

Tests cover the complete authentication journey, expired verification, mandatory MFA, code replay, recovery, rate limits, ownership, CSRF, escaping, session revocation, deletion, setup, workout synchronization, nutrition and progress calculations, coach authorization, and backup integrity. They use a separate temporary database and synthetic users.

Combined verification with the browser test and dependency audit:

```sh
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python manage.py test accounts.tests accounts.browser_tests fitness.tests --settings=config.test_settings
python -m pip_audit -r requirements.txt
```

Set `BROWSER_CHANNEL=chrome` to use an installed Chrome instead of downloading Chromium. The browser test exercises registration through deletion, checks responsive layouts and saves synthetic screenshots under the ignored `.local/screenshots/` directory. Passing tests and dependency audits do not guarantee the absence of vulnerabilities.

## License

[MIT](LICENSE).
