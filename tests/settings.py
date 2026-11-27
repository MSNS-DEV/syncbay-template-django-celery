"""Test settings: safe defaults for required env vars, then the real settings with test overrides.

Postgres and Redis come from the compose test overlay (compose.test.yaml) unless overridden:
TEST_DATABASE_URL (default postgres on 127.0.0.1:15501) and TEST_REDIS_URL (127.0.0.1:15502/15).
"""

import os

os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-secret-key-0123456789abcdef-xyz")
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://newsletter:newsletter@127.0.0.1:15501/newsletter"
)
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:15502/15")
os.environ.setdefault("CELERY_TASK_ALWAYS_EAGER", "true")
for key in ("EMAIL_URL", "SMTP_HOST", "SITE_URL"):
    os.environ.pop(key, None)

from newsletter_site.settings import *  # noqa: E402, F403

EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # fast tests only
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
CELERY_RESULT_BACKEND = "cache+memory://"
CELERY_BROKER_URL = "memory://"
# Eager tasks re-run on self.retry() only when exceptions are not propagated; failures still
# surface through the assertions on database state.
CELERY_TASK_EAGER_PROPAGATES = False
