"""Business operations shared by views, admin and tests."""

from __future__ import annotations

import json
import logging
from datetime import datetime

from django.db import transaction
from django.utils import timezone
from django_celery_beat.models import ClockedSchedule, PeriodicTask

from newsletter.models import Newsletter, Subscriber

log = logging.getLogger(__name__)


class ScheduleError(ValueError):
    pass


def subscribe(email: str, name: str, origin: str) -> bool:
    """Start (or restart) double opt-in. Returns True when a confirmation email was queued.

    The caller shows the same message either way, so nobody can tell who is subscribed.
    """
    from newsletter.tasks import send_confirmation_email

    email = email.strip().lower()
    with transaction.atomic():
        subscriber, created = Subscriber.objects.select_for_update().get_or_create(
            email=email, defaults={"name": name, "source": Subscriber.Source.FORM}
        )
        if not created:
            if subscriber.status == Subscriber.Status.ACTIVE:
                return False
            if subscriber.status == Subscriber.Status.UNSUBSCRIBED:
                subscriber.status = Subscriber.Status.PENDING
                subscriber.unsubscribed_at = None
            if name:
                subscriber.name = name
            subscriber.save()
        transaction.on_commit(lambda: send_confirmation_email.delay(subscriber.pk, origin))
    return True


def confirm(subscriber_id: int, email: str) -> Subscriber | None:
    subscriber = Subscriber.objects.filter(pk=subscriber_id, email=email).first()
    if subscriber is None:
        return None
    if subscriber.status != Subscriber.Status.ACTIVE:
        subscriber.status = Subscriber.Status.ACTIVE
        subscriber.confirmed_at = timezone.now()
        subscriber.unsubscribed_at = None
        subscriber.save(update_fields=["status", "confirmed_at", "unsubscribed_at"])
    return subscriber


def unsubscribe(subscriber_id: int, email: str) -> Subscriber | None:
    subscriber = Subscriber.objects.filter(pk=subscriber_id, email=email).first()
    if subscriber is None:
        return None
    if subscriber.status != Subscriber.Status.UNSUBSCRIBED:
        subscriber.status = Subscriber.Status.UNSUBSCRIBED
        subscriber.unsubscribed_at = timezone.now()
        subscriber.save(update_fields=["status", "unsubscribed_at"])
    return subscriber


def send_now(newsletter: Newsletter, origin: str) -> None:
    from newsletter.tasks import send_newsletter

    with transaction.atomic():
        locked = Newsletter.objects.select_for_update().get(pk=newsletter.pk)
        if not locked.editable:
            raise ScheduleError("This newsletter has already been sent.")
        _drop_schedule(locked)
        locked.status = Newsletter.Status.QUEUED
        locked.scheduled_at = None
        locked.site_url = origin
        locked.save(update_fields=["status", "scheduled_at", "site_url", "periodic_task", "updated_at"])
        transaction.on_commit(lambda: send_newsletter.delay(locked.pk))


def schedule(newsletter: Newsletter, when: datetime, origin: str) -> None:
    if when <= timezone.now():
        raise ScheduleError("Choose a time in the future.")
    with transaction.atomic():
        locked = Newsletter.objects.select_for_update().get(pk=newsletter.pk)
        if not locked.editable:
            raise ScheduleError("This newsletter has already been sent.")
        _drop_schedule(locked)
        clocked = ClockedSchedule.objects.create(clocked_time=when)
        task = PeriodicTask.objects.create(
            name=f"newsletter-{locked.pk}-{int(when.timestamp())}-{timezone.now().timestamp():.0f}",
            task="newsletter.tasks.send_newsletter",
            clocked=clocked,
            one_off=True,
            args=json.dumps([locked.pk]),
            description=f"Send newsletter #{locked.pk}: {locked.subject}"[:200],
        )
        locked.periodic_task = task
        locked.status = Newsletter.Status.SCHEDULED
        locked.scheduled_at = when
        locked.site_url = origin
        locked.save(update_fields=["periodic_task", "status", "scheduled_at", "site_url", "updated_at"])
    log.info("newsletter scheduled", extra={"newsletter_id": newsletter.pk, "at": when.isoformat()})


def cancel_schedule(newsletter: Newsletter) -> None:
    with transaction.atomic():
        locked = Newsletter.objects.select_for_update().get(pk=newsletter.pk)
        if locked.status != Newsletter.Status.SCHEDULED:
            raise ScheduleError("This newsletter is not scheduled.")
        _drop_schedule(locked)
        locked.status = Newsletter.Status.DRAFT
        locked.scheduled_at = None
        locked.save(update_fields=["periodic_task", "status", "scheduled_at", "updated_at"])


def _drop_schedule(newsletter: Newsletter) -> None:
    task = newsletter.periodic_task
    if task is not None:
        clocked = task.clocked
        newsletter.periodic_task = None
        task.delete()
        if clocked is not None:
            clocked.delete()
