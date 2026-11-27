"""Signed tokens for confirmation (expiring) and unsubscribe (permanent) links."""

from __future__ import annotations

from django.conf import settings
from django.core import signing

CONFIRM_SALT = "newsletter.confirm.v1"
UNSUBSCRIBE_SALT = "newsletter.unsubscribe.v1"


class InvalidToken(Exception):
    """The token is malformed, tampered with or expired."""


def make_confirm_token(subscriber_id: int, email: str) -> str:
    # The email is part of the payload, so a token stops working if the address changes.
    return signing.dumps({"s": subscriber_id, "e": email}, salt=CONFIRM_SALT, compress=True)


def read_confirm_token(token: str, max_age: int | None = None) -> tuple[int, str]:
    try:
        data = signing.loads(
            token,
            salt=CONFIRM_SALT,
            max_age=max_age if max_age is not None else settings.CONFIRM_TOKEN_MAX_AGE,
        )
        return int(data["s"]), str(data["e"])
    except (signing.BadSignature, KeyError, TypeError, ValueError) as exc:
        raise InvalidToken(str(exc)) from exc


def make_unsubscribe_token(subscriber_id: int, email: str) -> str:
    return signing.dumps({"s": subscriber_id, "e": email}, salt=UNSUBSCRIBE_SALT, compress=True)


def read_unsubscribe_token(token: str) -> tuple[int, str]:
    try:
        data = signing.loads(token, salt=UNSUBSCRIBE_SALT)
        return int(data["s"]), str(data["e"])
    except (signing.BadSignature, KeyError, TypeError, ValueError) as exc:
        raise InvalidToken(str(exc)) from exc
