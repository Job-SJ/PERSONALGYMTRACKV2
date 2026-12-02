"""Create private development configuration without printing any secrets."""

import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet

root = Path(__file__).resolve().parent.parent
target = root / ".env"
content = (
    target.read_text(encoding="utf-8")
    if target.exists()
    else (root / ".env.example").read_text(encoding="utf-8")
)
values = {
    "DJANGO_SECRET_KEY": secrets.token_urlsafe(64),
    "MFA_ENCRYPTION_KEY": Fernet.generate_key().decode(),
}
lines = []
for line in content.splitlines():
    if "=" in line:
        name, value = line.split("=", 1)
        if name in values and not value.strip():
            line = f"{name}={values[name]}"
    lines.append(line)
fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
    output.write("\n".join(lines) + "\n")
print("Local .env is ready. Existing keys were preserved. Do not commit this file.")
