"""Public pages: landing, subscribe, confirm, unsubscribe, brand CSS."""

from __future__ import annotations

import json
import logging

from django.conf import settings
from django.contrib.auth.views import LoginView
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from newsletter import services
from newsletter.forms import StaffLoginForm, SubscribeForm
from newsletter.ratelimit import client_ip, hit
from newsletter.tokens import InvalidToken, read_confirm_token, read_unsubscribe_token

log = logging.getLogger(__name__)


def request_origin(request: HttpRequest) -> str:
    return request.build_absolute_uri("/").rstrip("/")


@require_GET
def home(request: HttpRequest) -> HttpResponse:
    return render(request, "newsletter/public/home.html", {"form": SubscribeForm()})


@require_POST
def subscribe(request: HttpRequest) -> HttpResponse:
    form = SubscribeForm(request.POST)
    if not form.is_valid():
        return render(request, "newsletter/public/home.html", {"form": form}, status=400)
    if form.is_bot:
        log.info("subscribe honeypot triggered")
        return render(request, "newsletter/public/check_inbox.html")
    allowed, retry_after = hit(
        "subscribe", client_ip(request), settings.SUBSCRIBE_RATE_LIMIT, settings.SUBSCRIBE_RATE_WINDOW
    )
    if not allowed:
        response = render(
            request,
            "newsletter/public/home.html",
            {"form": form, "rate_limited": True, "retry_minutes": max(retry_after // 60, 1)},
            status=429,
        )
        response["Retry-After"] = str(retry_after)
        return response
    email = form.cleaned_data["email"].strip().lower()
    per_address, _ = hit(
        "confirm-email", email, settings.CONFIRM_EMAILS_PER_ADDRESS, settings.CONFIRM_EMAILS_WINDOW
    )
    if not per_address:
        # Same answer as a success, so the page does not reveal anything about the address.
        log.info("confirmation email suppressed: per-address limit reached")
        return render(request, "newsletter/public/check_inbox.html")
    services.subscribe(email, form.cleaned_data["name"], request_origin(request))
    return render(request, "newsletter/public/check_inbox.html")


@never_cache
@require_GET
def confirm(request: HttpRequest, token: str) -> HttpResponse:
    try:
        subscriber_id, email = read_confirm_token(token)
    except InvalidToken:
        return render(request, "newsletter/public/token_error.html", {"kind": "confirm"}, status=400)
    subscriber = services.confirm(subscriber_id, email)
    if subscriber is None:
        return render(request, "newsletter/public/token_error.html", {"kind": "confirm"}, status=400)
    return render(request, "newsletter/public/confirmed.html", {"subscriber": subscriber})


@never_cache
@csrf_exempt  # the signed token is the credential; mail clients POST here (RFC 8058)
@require_http_methods(["GET", "POST"])
def unsubscribe(request: HttpRequest, token: str) -> HttpResponse:
    try:
        subscriber_id, email = read_unsubscribe_token(token)
    except InvalidToken:
        return render(request, "newsletter/public/token_error.html", {"kind": "unsubscribe"}, status=400)
    if request.method == "GET":
        return render(request, "newsletter/public/unsubscribe.html", {"email": email, "token": token})
    subscriber = services.unsubscribe(subscriber_id, email)
    if subscriber is None:
        return render(request, "newsletter/public/token_error.html", {"kind": "unsubscribe"}, status=400)
    log.info("unsubscribed", extra={"subscriber_id": subscriber_id})
    return render(request, "newsletter/public/unsubscribed.html", {"email": email})


@require_GET
def brand_css(request: HttpRequest) -> HttpResponse:
    name = json.dumps(settings.BRAND_NAME.replace("<", "").replace("\n", " "))
    css = f":root {{ --brand-primary: {settings.BRAND_PRIMARY}; --brand-name: {name}; }}\n"
    response = HttpResponse(css, content_type="text/css; charset=utf-8")
    response["Cache-Control"] = "public, max-age=300"
    return response


class RateLimitedLoginView(LoginView):
    form_class = StaffLoginForm
    template_name = "newsletter/public/login.html"
    redirect_authenticated_user = True

    def post(self, request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        allowed, retry_after = hit("login", client_ip(request), settings.LOGIN_RATE_LIMIT, 60)
        if not allowed:
            response = render(
                request,
                self.template_name,
                {"form": self.get_form(), "rate_limited": True, "retry_after": retry_after},
                status=429,
            )
            response["Retry-After"] = str(retry_after)
            return response
        return super().post(request, *args, **kwargs)
