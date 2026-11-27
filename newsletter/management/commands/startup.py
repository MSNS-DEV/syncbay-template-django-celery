"""Run migrations and bootstrap under a Postgres advisory lock (safe with web + worker starting together)."""

from __future__ import annotations

from typing import Any

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection

LOCK_ID = 727_001_115  # arbitrary constant shared by every container of this app


class Command(BaseCommand):
    help = "Wait for the database, migrate and bootstrap, serialised across containers."

    def handle(self, *args: Any, **options: Any) -> None:
        call_command("wait_for_db", timeout=60)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s)", [LOCK_ID])
        try:
            call_command("migrate", interactive=False, verbosity=0)
            call_command("bootstrap")
        finally:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [LOCK_ID])
            connection.close()
