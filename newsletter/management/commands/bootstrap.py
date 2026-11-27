"""Idempotent start-up tasks: first admin, beat housekeeping schedule, demo seed."""

from __future__ import annotations

import logging
import os
from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction
from django_celery_beat.models import CrontabSchedule, PeriodicTask

from newsletter.models import Newsletter

log = logging.getLogger("newsletter.bootstrap")

WELCOME_BODY = """\
Hello and welcome!

This is a **draft** created on first start, so you can see how newsletters work.

## What you can do here

- Edit this draft, press **Preview**, then **Save**.
- Import subscribers from a CSV file (`email,name`) on the *Subscribers* page.
- **Send now**, or schedule the newsletter for later. Sending runs in the Celery worker,
  in batches, with one delivery record per recipient.

Every email includes a one-click unsubscribe link.

Thanks for reading,
the team
"""


class Command(BaseCommand):
    help = "Create the first admin from ADMIN_EMAIL/ADMIN_PASSWORD, beat schedules and demo data."

    def handle(self, *args: Any, **options: Any) -> None:
        self._ensure_admin()
        self._ensure_schedules()
        if os.environ.get("SEED_DEMO_DATA", "false").strip().lower() in {"1", "true", "yes", "on"}:
            self._seed()

    def _ensure_admin(self) -> None:
        user_model = get_user_model()
        if user_model.objects.filter(is_superuser=True).exists():
            return
        email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
        password = os.environ.get("ADMIN_PASSWORD", "")
        if not email or not password:
            raise CommandError(
                "No admin account exists yet. Set ADMIN_EMAIL and ADMIN_PASSWORD to create one."
            )
        try:
            validate_email(email)
        except ValidationError as exc:
            raise CommandError("ADMIN_EMAIL is not a valid email address.") from exc
        candidate = user_model(username=email, email=email)
        try:
            validate_password(password, candidate)
        except ValidationError as exc:
            raise CommandError("ADMIN_PASSWORD is too weak: " + " ".join(exc.messages)) from exc
        with transaction.atomic():
            if user_model.objects.filter(username=email).exists():
                user = user_model.objects.get(username=email)
                user.is_staff = user.is_superuser = True
                user.save(update_fields=["is_staff", "is_superuser"])
            else:
                user_model.objects.create_superuser(username=email, email=email, password=password)
        log.info("created admin account", extra={"email": email})

    def _ensure_schedules(self) -> None:
        crontab, _ = CrontabSchedule.objects.get_or_create(
            minute="17", hour="3", day_of_week="*", day_of_month="*", month_of_year="*",
            timezone="UTC",
        )  # fmt: skip
        PeriodicTask.objects.update_or_create(
            name="newsletter-housekeeping",
            defaults={
                "task": "newsletter.tasks.housekeeping",
                "crontab": crontab,
                "enabled": True,
                "description": "Delete unconfirmed subscribers and clear finished import files.",
            },
        )

    def _seed(self) -> None:
        if Newsletter.objects.exists():
            return
        Newsletter.objects.create(subject="Welcome to your newsletter", body_markdown=WELCOME_BODY)
        log.info("created a demo draft newsletter")
