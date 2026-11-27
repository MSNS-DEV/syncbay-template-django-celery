"""Celery tasks: confirmation emails, CSV imports, newsletter sending and housekeeping."""

from __future__ import annotations

import logging
import smtplib
from datetime import timedelta
from typing import Any

from celery import Task, shared_task
from django.conf import settings
from django.core.mail import get_connection
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from newsletter.csvio import CsvFormatError, parse_subscribers_csv
from newsletter.emails import (
    base_url,
    confirmation_message,
    is_permanent_smtp_error,
    newsletter_message,
)
from newsletter.models import Delivery, ImportJob, Newsletter, Subscriber
from newsletter.rendering import render_html, render_text

log = logging.getLogger(__name__)

TRANSIENT_ERRORS = (smtplib.SMTPException, OSError)
IMPORT_CHUNK = 500
REPORT_LIMIT = 500


@shared_task(
    autoretry_for=TRANSIENT_ERRORS,
    retry_backoff=10,
    retry_backoff_max=300,
    max_retries=5,
)
def send_confirmation_email(subscriber_id: int, origin: str = "") -> None:
    subscriber = Subscriber.objects.filter(pk=subscriber_id).first()
    if subscriber is None or subscriber.status != Subscriber.Status.PENDING:
        return
    confirmation_message(subscriber, base_url(origin)).send()
    log.info("confirmation email sent", extra={"subscriber_id": subscriber_id})


# ------------------------------------------------------------------------------------------
# CSV import
# ------------------------------------------------------------------------------------------


@shared_task(bind=True, ignore_result=False)
def import_subscribers(self: Task[Any, Any], job_id: int) -> dict[str, Any]:
    job = ImportJob.objects.get(pk=job_id)
    ImportJob.objects.filter(pk=job_id).update(status=ImportJob.Status.RUNNING)
    try:
        parsed = parse_subscribers_csv(job.csv_text)
    except CsvFormatError as exc:
        ImportJob.objects.filter(pk=job_id).update(
            status=ImportJob.Status.FAILED, error=str(exc), finished_at=timezone.now(), csv_text=""
        )
        return {"job_id": job_id, "status": "failed", "error": str(exc)}

    skipped = [s.as_dict() for s in parsed.skipped]
    created = updated = 0
    total = len(parsed.rows)
    self.update_state(state="PROGRESS", meta={"processed": 0, "total": total, "job_id": job_id})
    for start in range(0, total, IMPORT_CHUNK):
        chunk = parsed.rows[start : start + IMPORT_CHUNK]
        with transaction.atomic():
            existing = {
                s.email: s
                for s in Subscriber.objects.select_for_update().filter(email__in=[r.email for r in chunk])
            }
            new: list[Subscriber] = []
            now = timezone.now()
            for row in chunk:
                current = existing.get(row.email)
                if current is None:
                    new.append(
                        Subscriber(
                            email=row.email,
                            name=row.name,
                            status=Subscriber.Status.ACTIVE,
                            source=Subscriber.Source.IMPORT,
                            confirmed_at=now,
                        )
                    )
                elif current.status == Subscriber.Status.UNSUBSCRIBED:
                    skipped.append({"row": row.row, "email": row.email, "reason": "unsubscribed"})
                else:
                    if row.name and row.name != current.name:
                        current.name = row.name
                        current.save(update_fields=["name"])
                    updated += 1
            Subscriber.objects.bulk_create(new, ignore_conflicts=True)
            created += len(new)
        processed = min(start + IMPORT_CHUNK, total)
        self.update_state(state="PROGRESS", meta={"processed": processed, "total": total, "job_id": job_id})
        ImportJob.objects.filter(pk=job_id).update(total_rows=parsed.total)

    skipped.sort(key=lambda item: int(str(item["row"])))
    ImportJob.objects.filter(pk=job_id).update(
        status=ImportJob.Status.DONE,
        total_rows=parsed.total,
        created_count=created,
        updated_count=updated,
        skipped_count=len(skipped),
        report=skipped[:REPORT_LIMIT],
        finished_at=timezone.now(),
        csv_text="",
    )
    log.info(
        "import finished",
        extra={"job_id": job_id, "added": created, "updated": updated, "skipped": len(skipped)},
    )
    return {
        "job_id": job_id,
        "status": "done",
        "processed": total,
        "total": total,
        "created": created,
        "updated": updated,
        "skipped": len(skipped),
    }


# ------------------------------------------------------------------------------------------
# Sending
# ------------------------------------------------------------------------------------------


@shared_task
def send_newsletter(newsletter_id: int) -> int:
    """Snapshot recipients and queue batches. Returns the number of queued deliveries."""
    with transaction.atomic():
        newsletter = Newsletter.objects.select_for_update().filter(pk=newsletter_id).first()
        if newsletter is None:
            log.warning("newsletter vanished before sending", extra={"newsletter_id": newsletter_id})
            return 0
        if newsletter.status not in {
            Newsletter.Status.DRAFT,
            Newsletter.Status.QUEUED,
            Newsletter.Status.SCHEDULED,
        }:
            log.info(
                "newsletter already sending or sent; skipping",
                extra={"newsletter_id": newsletter_id, "status": newsletter.status},
            )
            return 0
        newsletter.status = Newsletter.Status.SENDING
        newsletter.started_at = timezone.now()
        newsletter.save(update_fields=["status", "started_at", "updated_at"])
        recipients = Subscriber.objects.filter(status=Subscriber.Status.ACTIVE).values_list("pk", "email")
        batch: list[Delivery] = []
        for pk, email in recipients.iterator(chunk_size=2000):
            batch.append(Delivery(newsletter_id=newsletter_id, subscriber_id=pk, email=email))
            if len(batch) >= 2000:
                Delivery.objects.bulk_create(batch, ignore_conflicts=True)
                batch = []
        Delivery.objects.bulk_create(batch, ignore_conflicts=True)

    ids = list(
        Delivery.objects.filter(newsletter_id=newsletter_id, status=Delivery.Status.QUEUED)
        .order_by("id")
        .values_list("id", flat=True)
    )
    size = settings.NEWSLETTER_BATCH_SIZE
    for start in range(0, len(ids), size):
        send_batch.delay(newsletter_id, ids[start : start + size])
    log.info(
        "newsletter queued",
        extra={"newsletter_id": newsletter_id, "recipients": len(ids), "batch_size": size},
    )
    if not ids:
        finalize_newsletter(newsletter_id)
    return len(ids)


@shared_task(bind=True, acks_late=True)
def send_batch(self: Task[Any, Any], newsletter_id: int, delivery_ids: list[int]) -> dict[str, int]:
    newsletter = Newsletter.objects.get(pk=newsletter_id)
    pending = list(
        Delivery.objects.filter(id__in=delivery_ids, status=Delivery.Status.QUEUED)
        .select_related("subscriber")
        .order_by("id")
    )
    counts = {"sent": 0, "failed": 0}
    if not pending:
        finalize_newsletter(newsletter_id)
        return counts

    html_body = render_html(newsletter.body_markdown)
    text_body = render_text(newsletter.body_markdown)
    origin = base_url(newsletter.site_url)
    transient: Exception | None = None
    connection = get_connection(fail_silently=False)
    try:
        connection.open()
    except TRANSIENT_ERRORS as exc:
        transient = exc
    else:
        try:
            for delivery in pending:
                subscriber = delivery.subscriber
                if subscriber is None or subscriber.status != Subscriber.Status.ACTIVE:
                    _mark(delivery, Delivery.Status.FAILED, "unsubscribed before delivery")
                    counts["failed"] += 1
                    continue
                message = newsletter_message(newsletter, subscriber, origin, html_body, text_body)
                message.connection = connection
                delivery.attempts += 1
                try:
                    message.send()
                except TRANSIENT_ERRORS as exc:
                    if is_permanent_smtp_error(exc):
                        _mark(delivery, Delivery.Status.FAILED, _describe(exc))
                        counts["failed"] += 1
                        continue
                    delivery.error = _describe(exc)
                    delivery.save(update_fields=["attempts", "error"])
                    transient = exc
                    break
                _mark(delivery, Delivery.Status.SENT, "")
                counts["sent"] += 1
        finally:
            try:
                connection.close()
            except TRANSIENT_ERRORS:
                log.debug("SMTP connection close failed", exc_info=True)

    if transient is not None:
        retries = int(self.request.retries or 0)
        if retries < settings.SEND_MAX_RETRIES:
            log.warning(
                "batch hit a transient SMTP error; retrying",
                extra={"newsletter_id": newsletter_id, "retry": retries + 1, "error": _describe(transient)},
            )
            raise self.retry(exc=transient, countdown=min(30 * 2**retries, 600))
        failed = Delivery.objects.filter(id__in=delivery_ids, status=Delivery.Status.QUEUED).update(
            status=Delivery.Status.FAILED, error=f"gave up after retries: {_describe(transient)}"[:500]
        )
        counts["failed"] += failed
        log.error(
            "batch failed after retries",
            extra={"newsletter_id": newsletter_id, "failed": failed, "error": _describe(transient)},
        )
    log.info("batch finished", extra={"newsletter_id": newsletter_id} | counts)
    finalize_newsletter(newsletter_id)
    return counts


def _describe(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:500]


def _mark(delivery: Delivery, status: str, error: str) -> None:
    delivery.status = status
    delivery.error = error[:500]
    if status == Delivery.Status.SENT:
        delivery.sent_at = timezone.now()
    delivery.save(update_fields=["status", "error", "sent_at", "attempts"])


def finalize_newsletter(newsletter_id: int) -> None:
    """Mark the newsletter sent (or failed, if nothing was delivered) once no delivery is queued."""
    stats = Delivery.objects.filter(newsletter_id=newsletter_id).aggregate(
        queued=Count("id", filter=Q(status=Delivery.Status.QUEUED)),
        sent=Count("id", filter=Q(status=Delivery.Status.SENT)),
        failed=Count("id", filter=Q(status=Delivery.Status.FAILED)),
    )
    if stats["queued"]:
        return
    status = Newsletter.Status.FAILED if stats["failed"] and not stats["sent"] else Newsletter.Status.SENT
    updated = Newsletter.objects.filter(pk=newsletter_id, status=Newsletter.Status.SENDING).update(
        status=status, finished_at=timezone.now()
    )
    if updated:
        log.info("newsletter finished", extra={"newsletter_id": newsletter_id, "status": status} | stats)


# ------------------------------------------------------------------------------------------
# Housekeeping
# ------------------------------------------------------------------------------------------


@shared_task
def housekeeping() -> dict[str, int]:
    from django_celery_beat.models import ClockedSchedule, PeriodicTask

    now = timezone.now()
    cutoff = now - timedelta(days=settings.PENDING_RETENTION_DAYS)
    removed, _ = Subscriber.objects.filter(status=Subscriber.Status.PENDING, created_at__lt=cutoff).delete()
    cleared = ImportJob.objects.filter(finished_at__isnull=False).exclude(csv_text="").update(csv_text="")
    old_one_offs = PeriodicTask.objects.filter(
        one_off=True, enabled=False, clocked__clocked_time__lt=now - timedelta(days=1)
    )
    old_tasks, _ = old_one_offs.delete()
    ClockedSchedule.objects.filter(periodictask__isnull=True, clocked_time__lt=now).delete()
    result = {"pending_removed": removed, "imports_cleared": cleared, "one_off_tasks_removed": old_tasks}
    log.info("housekeeping finished", extra=result)
    return result
