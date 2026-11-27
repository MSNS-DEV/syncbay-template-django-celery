"""Real SMTP: send a newsletter batch through Mailpit (compose test overlay) and read it back."""

import json
import os
import socket
import uuid
from urllib.request import urlopen

import pytest

from newsletter.models import Delivery, Newsletter, Subscriber
from newsletter.tasks import send_newsletter

SMTP_PORT = int(os.environ.get("TEST_SMTP_PORT", "15503"))
MAILPIT_API = os.environ.get("TEST_MAILPIT_URL", "http://127.0.0.1:15525")


def _reachable() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", SMTP_PORT), timeout=1):
            return True
    except OSError:
        return False


pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not _reachable(), reason="Mailpit SMTP not published (compose.test.yaml)"),
]


def search(query: str) -> dict:
    with urlopen(f"{MAILPIT_API}/api/v1/search?query={query}", timeout=5) as response:  # noqa: S310
        return json.load(response)


def test_batch_over_real_smtp(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    settings.EMAIL_HOST = "127.0.0.1"
    settings.EMAIL_PORT = SMTP_PORT
    tag = uuid.uuid4().hex[:10]
    for i in range(3):
        Subscriber.objects.create(email=f"smtp-{tag}-{i}@example.com", status="active")
    newsletter = Newsletter.objects.create(subject=f"SMTP test {tag}", body_markdown="Hello over **SMTP**.")
    send_newsletter.delay(newsletter.pk)
    assert Delivery.objects.filter(newsletter=newsletter, status="sent").count() == 3
    found = search(f"subject:{tag}")
    assert found["messages_count"] == 3
    message_id = found["messages"][0]["ID"]
    with urlopen(f"{MAILPIT_API}/api/v1/message/{message_id}/headers", timeout=5) as response:  # noqa: S310
        headers = json.load(response)
    assert headers["List-Unsubscribe-Post"] == ["List-Unsubscribe=One-Click"]
    assert headers["List-Unsubscribe"][0].startswith("<http://localhost:8000/unsubscribe/")
