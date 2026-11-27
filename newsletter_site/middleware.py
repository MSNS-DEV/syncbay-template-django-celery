"""Request logging, the health endpoint and security headers."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable

from django.http import HttpRequest, HttpResponse, JsonResponse

from newsletter.health import run_checks

log = logging.getLogger("newsletter.request")

# Confirm/unsubscribe tokens are credentials; never write them to the log.
_TOKEN_PATH = re.compile(r"^/(confirm|unsubscribe)/[^/]+/?")

Handler = Callable[[HttpRequest], HttpResponse]


def loggable_path(path: str) -> str:
    return _TOKEN_PATH.sub(lambda m: f"/{m.group(1)}/<token>/", path)


class RequestLogMiddleware:
    def __init__(self, get_response: Handler) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        started = time.perf_counter()
        response = self.get_response(request)
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        log.info(
            "request",
            extra={
                "method": request.method,
                "path": loggable_path(request.path),
                "status": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response


class HealthMiddleware:
    """Answer ``/health`` before host validation, so platform probes work with any Host header."""

    def __init__(self, get_response: Handler) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.path != "/health" or request.method not in {"GET", "HEAD"}:
            return self.get_response(request)
        healthy, checks = run_checks()
        response = JsonResponse(
            {"status": "ok" if healthy else "error", "checks": checks},
            status=200 if healthy else 503,
        )
        response["Cache-Control"] = "no-store"
        return response


CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data: https:",
        "font-src 'self'",
        "connect-src 'self'",
        "form-action 'self'",
        "base-uri 'self'",
        "frame-ancestors 'none'",
        "object-src 'none'",
    ]
)


class SecurityHeadersMiddleware:
    def __init__(self, get_response: Handler) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        # The Django admin uses inline scripts/styles; give it a slightly looser policy.
        if request.path.startswith("/admin/"):
            policy = CSP.replace("style-src 'self'", "style-src 'self' 'unsafe-inline'")
            policy = policy.replace("script-src 'self'", "script-src 'self' 'unsafe-inline'")
        else:
            policy = CSP
        response.setdefault("Content-Security-Policy", policy)
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response
