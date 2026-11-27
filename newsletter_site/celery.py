"""Celery app, JSON logging for the worker and the worker heartbeat thread."""

from __future__ import annotations

import logging
import logging.config
import os
import threading
import time
from typing import Any

from celery import Celery
from celery.signals import setup_logging, worker_ready, worker_shutdown

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "newsletter_site.settings")

app = Celery("newsletter_site")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

log = logging.getLogger("newsletter.worker")
_stop = threading.Event()


@setup_logging.connect
def _configure_logging(**_: Any) -> None:
    # Use Django's JSON LOGGING config instead of Celery's own handlers.
    from django.conf import settings

    logging.config.dictConfig(settings.LOGGING)


def _heartbeat_loop() -> None:
    from django.conf import settings

    from newsletter.redis_client import get_redis

    while not _stop.is_set():
        try:
            get_redis().set(settings.WORKER_HEARTBEAT_KEY, f"{time.time():.0f}", ex=120)
        except Exception:
            log.warning("worker heartbeat could not be written", exc_info=True)
        _stop.wait(settings.WORKER_HEARTBEAT_INTERVAL)


@worker_ready.connect
def _start_heartbeat(**_: Any) -> None:
    _stop.clear()
    threading.Thread(target=_heartbeat_loop, name="heartbeat", daemon=True).start()
    log.info("worker ready")


@worker_shutdown.connect
def _stop_heartbeat(**_: Any) -> None:
    from django.conf import settings

    from newsletter.redis_client import get_redis

    _stop.set()
    try:
        get_redis().delete(settings.WORKER_HEARTBEAT_KEY)
    except Exception:
        log.debug("heartbeat key not removed", exc_info=True)
    log.info("worker stopped")
