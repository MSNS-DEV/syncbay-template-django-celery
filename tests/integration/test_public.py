import re

import pytest
from django.core import mail

from newsletter.models import Subscriber
from newsletter.tokens import make_unsubscribe_token

pytestmark = pytest.mark.django_db


def subscribe(client, django_capture_on_commit_callbacks, **data):
    with django_capture_on_commit_callbacks(execute=True):
        return client.post("/subscribe/", {"email": "", "name": "", "website": ""} | data)


def test_home_and_security_headers(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Subscribe" in response.content
    assert "frame-ancestors 'none'" in response["Content-Security-Policy"]
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["X-Frame-Options"] == "DENY"


def test_double_opt_in_flow(client, django_capture_on_commit_callbacks):
    response = subscribe(client, django_capture_on_commit_callbacks, email="New@Example.com", name="Ada")
    assert response.status_code == 200
    assert b"Check your inbox" in response.content
    subscriber = Subscriber.objects.get(email="new@example.com")
    assert subscriber.status == Subscriber.Status.PENDING
    assert len(mail.outbox) == 1
    body = mail.outbox[0].body
    link = re.search(r"http://testserver(/confirm/[^\s]+/)", body)
    assert link, body
    response = client.get(link.group(1))
    assert response.status_code == 200
    assert b"subscribed" in response.content
    subscriber.refresh_from_db()
    assert subscriber.status == Subscriber.Status.ACTIVE
    assert subscriber.confirmed_at is not None


def test_existing_active_subscriber_gets_same_answer_and_no_email(client, django_capture_on_commit_callbacks):
    Subscriber.objects.create(email="a@example.com", status=Subscriber.Status.ACTIVE)
    response = subscribe(client, django_capture_on_commit_callbacks, email="a@example.com")
    assert b"Check your inbox" in response.content
    assert len(mail.outbox) == 0


def test_resubscribe_after_unsubscribe_needs_confirmation(client, django_capture_on_commit_callbacks):
    Subscriber.objects.create(email="b@example.com", status=Subscriber.Status.UNSUBSCRIBED)
    subscribe(client, django_capture_on_commit_callbacks, email="b@example.com")
    assert Subscriber.objects.get(email="b@example.com").status == Subscriber.Status.PENDING
    assert len(mail.outbox) == 1


def test_invalid_email_is_400(client, django_capture_on_commit_callbacks):
    response = subscribe(client, django_capture_on_commit_callbacks, email="not-an-email")
    assert response.status_code == 400
    assert b"Enter a valid email address" in response.content
    assert not Subscriber.objects.exists()


def test_honeypot_creates_nothing(client, django_capture_on_commit_callbacks):
    response = subscribe(
        client, django_capture_on_commit_callbacks, email="bot@example.com", website="http://spam"
    )
    assert response.status_code == 200
    assert not Subscriber.objects.exists()
    assert len(mail.outbox) == 0


def test_subscribe_rate_limit(client, settings, django_capture_on_commit_callbacks):
    settings.SUBSCRIBE_RATE_LIMIT = 2
    for i in range(2):
        assert (
            subscribe(client, django_capture_on_commit_callbacks, email=f"r{i}@example.com").status_code
            == 200
        )
    response = subscribe(client, django_capture_on_commit_callbacks, email="r9@example.com")
    assert response.status_code == 429
    assert int(response["Retry-After"]) > 0
    assert not Subscriber.objects.filter(email="r9@example.com").exists()


def test_confirmation_emails_per_address_are_capped(client, settings, django_capture_on_commit_callbacks):
    settings.SUBSCRIBE_RATE_LIMIT = 100  # the per-IP limit is not what stops this
    for _ in range(5):
        response = subscribe(client, django_capture_on_commit_callbacks, email="victim@example.com")
        assert response.status_code == 200
    confirmations = [m for m in mail.outbox if m.to == ["victim@example.com"]]
    assert len(confirmations) == settings.CONFIRM_EMAILS_PER_ADDRESS


def test_bad_confirm_token(client):
    assert client.get("/confirm/garbage/").status_code == 400


def test_unsubscribe_get_is_safe_and_post_unsubscribes(client):
    subscriber = Subscriber.objects.create(email="c@example.com", status=Subscriber.Status.ACTIVE)
    url = f"/unsubscribe/{make_unsubscribe_token(subscriber.pk, subscriber.email)}/"
    assert client.get(url).status_code == 200
    subscriber.refresh_from_db()
    assert subscriber.status == Subscriber.Status.ACTIVE
    # RFC 8058 one-click POST from a mail client: no CSRF token, no cookies.
    response = client.post(url, {"List-Unsubscribe": "One-Click"})
    assert response.status_code == 200
    subscriber.refresh_from_db()
    assert subscriber.status == Subscriber.Status.UNSUBSCRIBED
    assert client.post("/unsubscribe/forged/").status_code == 400


def test_health_ignores_host_header(client):
    response = client.get("/health", HTTP_HOST="runner.internal.example")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["checks"]["db"] == "ok"
    assert data["checks"]["redis"] == "ok"
    assert data["checks"]["worker"] in {"ok", "stale"}
    assert response["Cache-Control"] == "no-store"


def test_disallowed_host_rejected_elsewhere(client):
    assert client.get("/", HTTP_HOST="evil.example").status_code == 400


def test_brand_css(client, settings):
    response = client.get("/brand.css")
    assert response["Content-Type"].startswith("text/css")
    assert b"--brand-primary: #06b6d4" in response.content
