import json
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from newsletter import services
from newsletter.models import ImportJob, Newsletter, Subscriber

pytestmark = pytest.mark.django_db


def test_staff_pages_require_staff(client):
    response = client.get("/staff/")
    assert response.status_code == 302
    assert response["Location"].startswith("/accounts/login/")
    assert client.get("/staff/api/tasks/x/").status_code == 403
    user = get_user_model().objects.create_user(username="u@example.com", password="pw")
    client.force_login(user)
    assert client.get("/staff/").status_code == 302


def test_login_rate_limit(client, settings):
    settings.LOGIN_RATE_LIMIT = 2
    for _ in range(2):
        assert (
            client.post("/accounts/login/", {"username": "x@example.com", "password": "nope"}).status_code
            == 200
        )
    response = client.post("/accounts/login/", {"username": "x@example.com", "password": "nope"})
    assert response.status_code == 429


def test_dashboard_and_list_filters(staff_client):
    Subscriber.objects.create(email="ada@example.com", name="Ada", status="active")
    Subscriber.objects.create(email="bob@example.com", name="Bob", status="pending")
    assert staff_client.get("/staff/").status_code == 200
    response = staff_client.get("/staff/subscribers/", {"q": "ada"})
    assert b"ada@example.com" in response.content
    assert b"bob@example.com" not in response.content
    response = staff_client.get("/staff/subscribers/", {"status": "pending"})
    assert b"bob@example.com" in response.content
    assert b"ada@example.com" not in response.content


def test_export_csv(staff_client):
    Subscriber.objects.create(email="ada@example.com", name="Ada", status="active")
    Subscriber.objects.create(email="bob@example.com", status="unsubscribed")
    response = staff_client.get("/staff/subscribers/export.csv", {"status": "active"})
    assert response["Content-Disposition"].startswith("attachment;")
    body = b"".join(response.streaming_content).decode()
    lines = body.strip().splitlines()
    assert lines[0] == "email,name,status,source,created_at,confirmed_at"
    assert len(lines) == 2
    assert lines[1].startswith("ada@example.com,Ada,active,form,")


def test_csv_import_with_report(staff_client, django_capture_on_commit_callbacks):
    Subscriber.objects.create(email="gone@example.com", status="unsubscribed")
    Subscriber.objects.create(email="known@example.com", name="Old", status="active")
    csv_bytes = (
        b"email,name\nnew1@example.com,New One\nNEW2@example.com,\nbroken,\n"
        b"gone@example.com,Gone\nknown@example.com,Known\nnew1@example.com,dup\n"
    )
    upload = SimpleUploadedFile("people.csv", csv_bytes, content_type="text/csv")
    with django_capture_on_commit_callbacks(execute=True):
        response = staff_client.post("/staff/subscribers/import/", {"file": upload})
    assert response.status_code == 302
    job = ImportJob.objects.get()
    assert response["Location"] == f"/staff/imports/{job.pk}/"
    assert job.status == ImportJob.Status.DONE
    assert (job.created_count, job.updated_count, job.skipped_count) == (2, 1, 3)
    assert job.csv_text == ""
    reasons = {(r["row"], r["reason"]) for r in job.report}
    assert reasons == {(4, "invalid email"), (5, "unsubscribed"), (7, "duplicate in file")}
    assert Subscriber.objects.get(email="new2@example.com").status == "active"
    assert Subscriber.objects.get(email="gone@example.com").status == "unsubscribed"
    assert Subscriber.objects.get(email="known@example.com").name == "Known"

    status = staff_client.get(f"/staff/api/tasks/{job.task_id}/").json()
    assert status["state"] == "SUCCESS"
    assert status["ready"] is True
    assert status["job"]["created"] == 2
    assert len(status["job"]["report"]) == 3
    assert staff_client.get("/staff/api/tasks/unknown-task/").status_code == 404
    assert staff_client.get(f"/staff/imports/{job.pk}/").status_code == 200


def test_csv_import_without_email_column_fails_cleanly(staff_client, django_capture_on_commit_callbacks):
    upload = SimpleUploadedFile("bad.csv", b"name\nAda\n", content_type="text/csv")
    with django_capture_on_commit_callbacks(execute=True):
        staff_client.post("/staff/subscribers/import/", {"file": upload})
    job = ImportJob.objects.get()
    assert job.status == ImportJob.Status.FAILED
    assert "email" in job.error
    assert staff_client.get(f"/staff/api/tasks/{job.task_id}/").json()["state"] == "FAILURE"


def test_import_rejects_oversized_file(staff_client, settings):
    settings.IMPORT_MAX_BYTES = 1024
    upload = SimpleUploadedFile("big.csv", b"email\n" + b"a@example.com\n" * 200)
    response = staff_client.post("/staff/subscribers/import/", {"file": upload})
    assert response.status_code == 400
    assert not ImportJob.objects.exists()


def test_compose_preview_and_validation(staff_client):
    response = staff_client.post(
        "/staff/newsletters/new/",
        {"subject": "Hi", "body_markdown": "# Title\n\nSome **text** here.", "action": "preview"},
    )
    assert response.status_code == 200
    assert b"<h1>Title</h1>" in response.content
    assert not Newsletter.objects.exists()
    response = staff_client.post(
        "/staff/newsletters/new/", {"subject": " ", "body_markdown": "short", "action": "save"}
    )
    assert response.status_code == 400
    response = staff_client.post(
        "/staff/newsletters/new/",
        {"subject": "Hi", "body_markdown": "# Title\n\nSome text.", "action": "save"},
    )
    newsletter = Newsletter.objects.get()
    assert response["Location"] == f"/staff/newsletters/{newsletter.pk}/"
    assert newsletter.created_by == staff_client.user


def test_schedule_and_cancel(staff_client):
    newsletter = Newsletter.objects.create(subject="Later", body_markdown="Body text for later.")
    when = (timezone.now() + timedelta(days=1)).replace(second=0, microsecond=0)
    response = staff_client.post(
        f"/staff/newsletters/{newsletter.pk}/schedule/",
        {"send_at": timezone.localtime(when).strftime("%Y-%m-%dT%H:%M")},
    )
    assert response.status_code == 302
    newsletter.refresh_from_db()
    assert newsletter.status == Newsletter.Status.SCHEDULED
    assert newsletter.scheduled_at == when
    task = PeriodicTask.objects.get(pk=newsletter.periodic_task_id)
    assert task.one_off and task.clocked.clocked_time == when
    assert json.loads(task.args) == [newsletter.pk]
    assert task.task == "newsletter.tasks.send_newsletter"

    past = staff_client.post(f"/staff/newsletters/{newsletter.pk}/schedule/", {"send_at": "2020-01-01T10:00"})
    assert past.status_code == 400

    staff_client.post(f"/staff/newsletters/{newsletter.pk}/cancel/")
    newsletter.refresh_from_db()
    assert newsletter.status == Newsletter.Status.DRAFT
    assert newsletter.periodic_task is None
    assert not PeriodicTask.objects.filter(name__startswith=f"newsletter-{newsletter.pk}-").exists()


def test_sent_newsletter_cannot_be_resent():
    newsletter = Newsletter.objects.create(subject="Done", body_markdown="Already sent.", status="sent")
    with pytest.raises(services.ScheduleError):
        services.send_now(newsletter, "http://testserver")
