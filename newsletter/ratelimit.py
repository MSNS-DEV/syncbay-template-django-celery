"""Fixed-window rate limits in Redis, keyed by client IP."""

from __future__ import annotations

import hashlib
import logging

from django.conf import settings
from django.http import HttpRequest

from newsletter.redis_client import get_redis

log = logging.getLogger(__name__)


def client_ip(request: HttpRequest) -> str:
    """The client IP, trusting ``TRUSTED_PROXY_HOPS`` entries of ``X-Forwarded-For``."""
    hops = settings.TRUSTED_PROXY_HOPS
    remote = str(request.META.get("REMOTE_ADDR", "") or "unknown")
    if hops <= 0:
        return remote
    forwarded = [p.strip() for p in str(request.META.get("HTTP_X_FORWARDED_FOR", "")).split(",")]
    chain = [p for p in forwarded if p] + [remote]
    # The right-most `hops` entries were added by our proxies; the one before them is the client.
    index = len(chain) - 1 - hops
    return chain[index] if index >= 0 else chain[0]


def hit(scope: str, identity: str, limit: int, window: int) -> tuple[bool, int]:
    """Count one hit. Returns ``(allowed, retry_after_seconds)``.

    Fails open (allows the request) if Redis is unreachable, logging a warning.
    """
    digest = hashlib.sha256(identity.encode()).hexdigest()[:32]
    key = f"rl:{scope}:{digest}"
    try:
        client = get_redis()
        pipe = client.pipeline()
        pipe.incr(key)
        pipe.expire(key, window, nx=True)
        pipe.ttl(key)
        count, _, ttl = pipe.execute()
    except Exception:
        log.warning("rate limit unavailable, allowing request", exc_info=True)
        return True, 0
    if int(count) > limit:
        return False, max(int(ttl), 1)
    return True, 0
