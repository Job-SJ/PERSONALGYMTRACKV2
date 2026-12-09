"""Initialize a local installation while preserving existing secrets and data."""

import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet
from dotenv import dotenv_values, load_dotenv

root = Path(__file__).resolve().parent.parent
target = root / ".env"
existing = target.exists()
source = target if existing else root / ".env.example"
content = source.read_text(encoding="utf-8-sig")
values = dotenv_values(source)
data_dir = Path(os.environ.get("DATA_DIR") or values.get("DATA_DIR") or root / "data")
database = root / data_dir / "db.sqlite3"
has_database = database.exists()
generators = {
    "DJANGO_SECRET_KEY": lambda: secrets.token_urlsafe(64),
    "MFA_ENCRYPTION_KEY": lambda: Fernet.generate_key().decode(),
    "INTEGRATION_ENCRYPTION_KEY": lambda: Fernet.generate_key().decode(),
}
additions = {}
for name, generate in generators.items():
    if os.environ.get(name) or values.get(name):
        continue
    if has_database:
        if name != "INTEGRATION_ENCRYPTION_KEY":
            sys.exit(f"Restore {name} before initializing the existing database.")
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            has_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'fitness_connection'"
            ).fetchone()
            if has_table and db.execute("SELECT 1 FROM fitness_connection LIMIT 1").fetchone():
                sys.exit(f"Restore {name} before initializing the existing database.")
    additions[name] = generate()

if not existing or additions:
    lines = [
        line for line in content.splitlines()
        if line.partition("=")[0].strip().removeprefix("export ").strip() not in additions
    ]
    lines.extend(f"{name}={value}" for name, value in additions.items())
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=root, prefix=".env.setup-", delete=False
    ) as output:
        output.write("\n".join(lines) + "\n")
    try:
        # Keep a concurrently created or edited configuration intact.
        if existing and target.read_text(encoding="utf-8-sig") != content:
            sys.exit("Configuration changed during setup. Run setup again.")
        if existing:
            os.replace(output.name, target)
        else:
            os.link(output.name, target)
    finally:
        Path(output.name).unlink(missing_ok=True)

load_dotenv(target)
if os.environ.get("DJANGO_DEBUG", "").lower() != "true":
    sys.exit("Configuration is ready. This script initializes development databases only.")
for args in (["migrate", "--noinput"], ["createcachetable"], ["check"]):
    subprocess.run([sys.executable, "manage.py", *args], cwd=root, check=True)
print("Local setup is ready. Run python manage.py runserver 127.0.0.1:8000.")
