"""Health checks: one ``SELECT 1``, one ``PING`` and the worker heartbeat age."""

from __future__ import annotations

import logging
import time

from django.conf import settings
from django.db import connection

from newsletter.redis_client import get_redis

log = logging.getLogger(__name__)


def worker_state(heartbeat: str | None, now: float | None = None) -> str:
    """``ok`` when the worker wrote its heartbeat recently, else ``stale``."""
    if not heartbeat:
        return "stale"
    try:
        age = (now if now is not None else time.time()) - float(heartbeat)
    except ValueError:
        return "stale"
    return "ok" if age < settings.WORKER_STALE_AFTER else "stale"


def run_checks() -> tuple[bool, dict[str, str]]:
    checks: dict[str, str] = {}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        checks["db"] = "ok"
    except Exception:
        log.warning("health: database check failed", exc_info=True)
        checks["db"] = "error"
    try:
        client = get_redis()
        client.ping()
        checks["redis"] = "ok"
        heartbeat = client.get(settings.WORKER_HEARTBEAT_KEY)
        checks["worker"] = worker_state(heartbeat if isinstance(heartbeat, str) else None)
    except Exception:
        log.warning("health: redis check failed", exc_info=True)
        checks["redis"] = "error"
        checks["worker"] = "stale"
    # The worker may run in another container (ROLE=web), so it does not decide the status code.
    healthy = checks["db"] == "ok" and checks["redis"] == "ok"
    return healthy, checks
