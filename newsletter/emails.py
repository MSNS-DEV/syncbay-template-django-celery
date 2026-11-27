"""Build the confirmation and newsletter email messages."""

from __future__ import annotations

import smtplib

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse

from newsletter.models import Newsletter, Subscriber
from newsletter.tokens import make_confirm_token, make_unsubscribe_token


def base_url(fallback: str = "") -> str:
    """Absolute origin for links in emails: ``SITE_URL``, else the origin captured from a request."""
    return (settings.SITE_URL or fallback or "http://localhost:8000").rstrip("/")


def brand_context() -> dict[str, str]:
    return {
        "brand_name": settings.BRAND_NAME,
        "brand_primary": settings.BRAND_PRIMARY,
        "brand_logo_url": settings.BRAND_LOGO_URL,
    }


def unsubscribe_url(subscriber: Subscriber, origin: str) -> str:
    token = make_unsubscribe_token(subscriber.pk, subscriber.email)
    return origin + reverse("unsubscribe", args=[token])


def confirmation_message(subscriber: Subscriber, origin: str) -> EmailMultiAlternatives:
    token = make_confirm_token(subscriber.pk, subscriber.email)
    context = brand_context() | {
        "name": subscriber.name,
        "confirm_url": origin + reverse("confirm", args=[token]),
        "valid_days": max(settings.CONFIRM_TOKEN_MAX_AGE // 86400, 1),
    }
    message = EmailMultiAlternatives(
        subject=f"Confirm your subscription to {settings.BRAND_NAME}",
        body=render_to_string("newsletter/email/confirm.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[subscriber.email],
    )
    message.attach_alternative(render_to_string("newsletter/email/confirm.html", context), "text/html")
    return message


def newsletter_message(
    newsletter: Newsletter,
    subscriber: Subscriber,
    origin: str,
    html_body: str,
    text_body: str,
) -> EmailMultiAlternatives:
    unsubscribe = unsubscribe_url(subscriber, origin)
    context = brand_context() | {
        "subject": newsletter.subject,
        "html_body": html_body,
        "text_body": text_body,
        "unsubscribe_url": unsubscribe,
        "email": subscriber.email,
    }
    message = EmailMultiAlternatives(
        subject=newsletter.subject,
        body=render_to_string("newsletter/email/newsletter.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[subscriber.email],
        headers={
            # RFC 2369 + RFC 8058 one-click unsubscribe.
            "List-Unsubscribe": f"<{unsubscribe}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            "List-Id": f"{settings.BRAND_NAME} <newsletter.{_list_host(origin)}>",
            "Precedence": "bulk",
            "X-Newsletter-Id": str(newsletter.pk),
        },
    )
    message.attach_alternative(render_to_string("newsletter/email/newsletter.html", context), "text/html")
    return message


def _list_host(origin: str) -> str:
    host = origin.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    return host or "localhost"


def is_permanent_smtp_error(exc: BaseException) -> bool:
    """5xx answers about the recipient or message are permanent; everything else is retried."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = [code for code, _ in exc.recipients.values()]
        return bool(codes) and all(code >= 500 for code in codes)
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return False  # a configuration problem: retrying after a fix can still succeed
    if isinstance(exc, smtplib.SMTPResponseException):
        return exc.smtp_code >= 500
    return False
