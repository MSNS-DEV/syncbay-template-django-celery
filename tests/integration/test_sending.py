"""Batch sending in Celery eager mode, with an in-memory backend that can simulate SMTP errors."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from newsletter.models import Delivery, ImportJob, Newsletter, Subscriber
from newsletter.tasks import housekeeping, send_newsletter

pytestmark = pytest.mark.django_db


def make_subscribers(n, status="active"):
    return [Subscriber.objects.create(email=f"s{i}-{status}@example.com", status=status) for i in range(n)]


def make_newsletter():
    return Newsletter.objects.create(
        subject="Issue 1",
        body_markdown="# Hello\n\nThis is **issue one**.",
        site_url="https://news.example.com",
    )


def test_send_creates_deliveries_and_messages(settings):
    settings.NEWSLETTER_BATCH_SIZE = 2
    make_subscribers(5)
    make_subscribers(2, status="pending")
    make_subscribers(1, status="unsubscribed")
    newsletter = make_newsletter()

    assert send_newsletter.delay(newsletter.pk).get() == 5
    newsletter.refresh_from_db()
    assert newsletter.status == Newsletter.Status.SENT
    assert newsletter.finished_at is not None
    assert Delivery.objects.filter(newsletter=newsletter, status="sent").count() == 5
    assert len(mail.outbox) == 5
    message = mail.outbox[0]
    assert message.subject == "Issue 1"
    unsubscribe = message.extra_headers["List-Unsubscribe"]
    assert unsubscribe.startswith("<https://news.example.com/unsubscribe/")
    assert message.extra_headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    html, mimetype = message.alternatives[0]
    assert mimetype == "text/html"
    assert "<strong>issue one</strong>" in html
    assert "issue one" in message.body and "**" not in message.body

    # Re-running is a no-op: nothing is sent twice.
    assert send_newsletter.delay(newsletter.pk).get() == 0
    assert len(mail.outbox) == 5


def test_permanent_failure_marks_only_that_recipient(flaky_mail, settings):
    settings.NEWSLETTER_BATCH_SIZE = 10
    subs = make_subscribers(3)
    flaky_mail.refused = {subs[1].email}
    newsletter = make_newsletter()
    send_newsletter.delay(newsletter.pk)
    statuses = dict(Delivery.objects.values_list("email", "status"))
    assert statuses == {subs[0].email: "sent", subs[1].email: "failed", subs[2].email: "sent"}
    failed = Delivery.objects.get(email=subs[1].email)
    assert "550" in failed.error
    newsletter.refresh_from_db()
    assert newsletter.status == Newsletter.Status.SENT


def test_transient_failure_is_retried_without_duplicates(flaky_mail, settings):
    settings.NEWSLETTER_BATCH_SIZE = 10
    settings.SEND_MAX_RETRIES = 3
    make_subscribers(3)
    flaky_mail.transient_failures = 2
    newsletter = make_newsletter()
    send_newsletter.delay(newsletter.pk)
    assert Delivery.objects.filter(status="sent").count() == 3
    assert len(mail.outbox) == 3
    assert len({m.to[0] for m in mail.outbox}) == 3
    assert flaky_mail.opened == 3  # first attempt + two retries
    # The first recipient in the batch failed twice, then went out on the third attempt.
    assert sorted(Delivery.objects.values_list("attempts", flat=True)) == [1, 1, 3]


def test_gives_up_after_max_retries(flaky_mail, settings):
    settings.SEND_MAX_RETRIES = 1
    make_subscribers(2)
    flaky_mail.transient_failures = 100
    newsletter = make_newsletter()
    send_newsletter.delay(newsletter.pk)
    assert Delivery.objects.filter(status="failed").count() == 2
    assert Delivery.objects.first().error.startswith("gave up after retries")
    newsletter.refresh_from_db()
    assert newsletter.status == Newsletter.Status.FAILED


def test_unsubscribed_before_delivery_is_not_sent(settings):
    subs = make_subscribers(2)
    newsletter = make_newsletter()
    Delivery.objects.create(newsletter=newsletter, subscriber=subs[0], email=subs[0].email)
    Subscriber.objects.filter(pk=subs[0].pk).update(status="unsubscribed")
    send_newsletter.delay(newsletter.pk)
    assert Delivery.objects.get(subscriber=subs[0]).status == "failed"
    assert [m.to[0] for m in mail.outbox] == [subs[1].email]


def test_no_recipients_finishes_immediately():
    newsletter = make_newsletter()
    assert send_newsletter.delay(newsletter.pk).get() == 0
    newsletter.refresh_from_db()
    assert newsletter.status == Newsletter.Status.SENT


def test_send_now_view_runs_task(staff_client, django_capture_on_commit_callbacks):
    make_subscribers(2)
    newsletter = make_newsletter()
    with django_capture_on_commit_callbacks(execute=True):
        response = staff_client.post(f"/staff/newsletters/{newsletter.pk}/send/")
    assert response.status_code == 302
    newsletter.refresh_from_db()
    assert newsletter.status == Newsletter.Status.SENT
    assert newsletter.site_url == "http://testserver"
    stats = staff_client.get(f"/staff/api/newsletters/{newsletter.pk}/stats/").json()
    assert stats == {"id": newsletter.pk, "status": "sent", "total": 2, "queued": 0, "sent": 2, "failed": 0}
    page = staff_client.get(f"/staff/newsletters/{newsletter.pk}/?status=sent")
    assert b"s0-active@example.com" in page.content


def test_housekeeping_removes_stale_pending():
    old = Subscriber.objects.create(email="old@example.com", status="pending")
    Subscriber.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=40))
    Subscriber.objects.create(email="fresh@example.com", status="pending")
    ImportJob.objects.create(filename="x.csv", csv_text="email\n", finished_at=timezone.now())
    result = housekeeping.delay().get()
    assert result["pending_removed"] == 1
    assert result["imports_cleared"] == 1
    assert list(Subscriber.objects.values_list("email", flat=True)) == ["fresh@example.com"]


def test_bootstrap_creates_admin_once(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "Boss@Example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "a-long-enough-password-42")
    monkeypatch.setenv("SEED_DEMO_DATA", "true")
    call_command("bootstrap")
    user = get_user_model().objects.get()
    assert user.username == "boss@example.com" and user.is_superuser and user.is_staff
    assert Newsletter.objects.filter(status="draft").count() == 1
    monkeypatch.setenv("ADMIN_PASSWORD", "another-password-entirely-99")
    call_command("bootstrap")  # existing admin and seed are left alone
    assert get_user_model().objects.count() == 1
    assert Newsletter.objects.count() == 1
    assert user.check_password("a-long-enough-password-42")


@pytest.mark.parametrize(
    ("email", "password", "message"),
    [
        ("", "", "ADMIN_EMAIL and ADMIN_PASSWORD"),
        ("boss@example.com", "short", "too weak"),
        ("nope", "x" * 20, "valid email"),
    ],
)
def test_bootstrap_fails_fast(monkeypatch, email, password, message):
    monkeypatch.setenv("ADMIN_EMAIL", email)
    monkeypatch.setenv("ADMIN_PASSWORD", password)
    with pytest.raises(CommandError, match=message):
        call_command("bootstrap")
