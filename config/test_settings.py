import os
import secrets

from cryptography.fernet import Fernet

# Tests use fresh keys and never require a developer's private .env.
os.environ["DJANGO_DEBUG"] = "true"
os.environ["DJANGO_SECRET_KEY"] = secrets.token_urlsafe(64)
os.environ["MFA_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
os.environ["DJANGO_ALLOWED_HOSTS"] = "testserver,localhost,127.0.0.1"
os.environ["EMAIL_BACKEND"] = "django.core.mail.backends.locmem.EmailBackend"
os.environ["EMAIL_USE_TLS"] = "false"
os.environ["EMAIL_USE_SSL"] = "false"
os.environ["DJANGO_TRUST_PROXY"] = "false"

from .settings import *  # noqa: E402,F403

REGISTRATION_OPEN = True
REGISTRATION_ALLOWED_EMAILS = set()
MEDIA_URL = "/unused-test-media/"
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
