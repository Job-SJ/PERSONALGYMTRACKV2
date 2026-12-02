# PERSONALGYMTRACK

A small, self-hosted personal fitness application. This rebuild exists to keep the software understandable, the data local, and hosting straightforward.

**Phase 1 only:** email sign-in, controlled registration, mandatory email verification and TOTP, recovery codes, password recovery, account settings and deletion. The authenticated workspace is intentionally empty. Workout tracking, nutrition, goals and integrations are not implemented yet.

## Stack and structure

Python 3.13, Django 5.2 LTS, SQLite, Django templates, plain CSS and a small theme switcher. There are no external fonts, analytics, frontend build tools or authentication providers.

- `config/`: configuration, URLs, WSGI and sanitized logging.
- `accounts/`: registration policy, access control, account deletion, encrypted sessions and tests.
- `templates/`, `static/`: the interface, including light and dark themes.
- `scripts/`: local configuration and container startup.

django-allauth owns authentication, email verification, TOTP and recovery codes. `cryptography` provides Fernet encryption for authenticator secrets and server-side session contents, including pending enrollment secrets. WhiteNoise serves static files; Gunicorn runs the Linux container. python-dotenv loads local configuration. Django's default password hashers and the libraries' own migrations are used. There are no fitness models or application schema migrations in this phase.

## Local development

Use a maintained Python 3.13 installation. From this directory:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/setup_local.py
python manage.py migrate
python manage.py createcachetable
python manage.py runserver 127.0.0.1:8000
```

On Windows, replace the activation command with `.venv\Scripts\Activate.ps1`. If PowerShell blocks activation, use `.venv\Scripts\python.exe` in place of `python`; no execution-policy change is needed.

Open **http://127.0.0.1:8000**. Start with a synthetic address such as `alex@example.test`. Verification and password-reset emails appear in the terminal; development does not send real mail. Open the verification link, confirm the address, sign in, and connect an authenticator app. Save the recovery codes when shown. An additional password confirmation is required before initial enrollment.

The setup script creates a private `.env` and generates two independent keys. Running it again preserves existing keys. The database starts empty at `data/db.sqlite3`; there are no seeded users or default passwords. `.env`, databases, screenshots and backups are ignored by Git. Keep development bound to loopback and use synthetic data, especially in synchronized folders such as OneDrive.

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
| `DATA_DIR` | Private database directory; defaults to `data/`, `/data` in Docker. |
| `EMAIL_BACKEND` | Console in development; SMTP in production. |
| `DEFAULT_FROM_EMAIL` | Sending address; use a real permitted sender in production. |
| `EMAIL_HOST`, `EMAIL_PORT` | SMTP server and port; port defaults to 587. |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | SMTP credentials, if required. |
| `EMAIL_USE_TLS`, `EMAIL_USE_SSL` | STARTTLS or implicit TLS. Enable one, never both. |

Production refuses missing keys, unrestricted host configuration and a console email backend. Do not regenerate the encryption key on an existing installation: existing authenticators would become unreadable. Key rotation tooling is not included in Phase 1.

## Authentication and privacy

Every application route is protected by default. Only explicitly listed authentication and enrollment routes are exempt. Access to the workspace requires a verified primary email, an enrolled TOTP authenticator, and evidence of successful MFA in the current server-side session. Staff status provides no bypass, and no admin site is exposed.

Authentication attempts use allauth rate limits backed by a shared database cache. The supplied production server runs **one synchronous worker** to keep SQLite and cache updates simple. Do not increase workers or threads without reviewing rate-limit atomicity and database concurrency. The Caddy example overwrites forwarded headers; the app port must remain bound to loopback.

Password recovery does not reset or bypass MFA. Recovery codes are single-use and shown once; regenerating them invalidates the previous set. Transfer your authenticator through its own backup/export feature when replacing a device. Turning MFA off, email changes and administrative MFA recovery are deliberately unavailable. Losing both your authenticator and recovery codes means there is no self-service recovery path.

Account deletion requires a recent authentication check, the current password and an explicit confirmation. It removes the user's account, authenticators, email records and associated sessions. Existing backups retain deleted data until they expire. Keep a documented backup retention period.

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

The command refuses to overwrite a file and runs an integrity check. Copy backups off the host into access-controlled, encrypted storage. The database itself is **not fully encrypted**: email addresses and future fitness data require filesystem or backup encryption. Store `.env`/encryption keys securely and separately; both the database and matching keys are needed to restore MFA.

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
python manage.py check --deploy --fail-level WARNING  # with production configuration
```

Tests cover the complete authentication journey, expired verification, mandatory MFA, code replay, recovery, rate limits, ownership, CSRF, escaping, session revocation, deletion and backup integrity. They use a separate temporary database and synthetic users.

Optional real-browser verification and dependency audit:

```sh
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python manage.py test accounts.browser_tests --settings=config.test_settings
python -m pip_audit -r requirements.txt
```

Set `BROWSER_CHANNEL=chrome` to use an installed Chrome instead of downloading Chromium. The browser test exercises registration through deletion, checks responsive layouts and saves synthetic screenshots under the ignored `.local/screenshots/` directory. Passing tests and dependency audits do not guarantee the absence of vulnerabilities.

## License

[MIT](LICENSE).
