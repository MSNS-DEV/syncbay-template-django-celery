"""Environment parsing helpers. Configuration comes only from environment variables."""

from __future__ import annotations

import os
import re
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit


class ConfigError(RuntimeError):
    """A required environment variable is missing or invalid."""


def env_str(name: str, default: str | None = None, *, required: bool = False) -> str:
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if required:
        raise ConfigError(f"Environment variable {name} is required but not set.")
    return default or ""


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"Environment variable {name} must be true or false, got {raw!r}.")


def env_int(name: str, default: int, *, minimum: int | None = None) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"Environment variable {name} must be an integer, got {raw!r}.") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"Environment variable {name} must be >= {minimum}, got {value}.")
    return value


def env_list(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def parse_database_url(url: str) -> dict[str, Any]:
    """Turn ``postgres://user:pass@host:5432/db?sslmode=require`` into a Django DATABASES entry."""
    parts = urlsplit(url)
    if parts.scheme not in {"postgres", "postgresql", "pgsql", "postgresql+psycopg"}:
        raise ConfigError("DATABASE_URL must start with postgres:// or postgresql://.")
    name = unquote(parts.path.lstrip("/"))
    if not name:
        raise ConfigError("DATABASE_URL must include a database name.")
    options = dict(parse_qsl(parts.query))
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": name,
        "USER": unquote(parts.username or ""),
        "PASSWORD": unquote(parts.password or ""),
        "HOST": parts.hostname or "",
        "PORT": str(parts.port or ""),
        "OPTIONS": options,
    }


SMTP_SECURITY = {"none", "starttls", "ssl"}


def parse_email_url(url: str) -> dict[str, Any]:
    """Parse ``EMAIL_URL``.

    Schemes: ``smtp://`` (plain), ``smtp+tls://`` or ``submission://`` (STARTTLS),
    ``smtps://`` (implicit TLS), ``console://`` (write emails to the log).
    Query ``?from=`` sets the default sender.
    """
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    query = dict(parse_qsl(parts.query))
    if scheme == "console":
        return {"EMAIL_BACKEND": "django.core.mail.backends.console.EmailBackend", "FROM": query.get("from")}
    security = {"smtp": "none", "smtp+tls": "starttls", "submission": "starttls", "smtps": "ssl"}.get(scheme)
    if security is None:
        raise ConfigError("EMAIL_URL must use smtp://, smtp+tls://, smtps:// or console://.")
    if not parts.hostname:
        raise ConfigError("EMAIL_URL must include a host.")
    default_port = {"none": 25, "starttls": 587, "ssl": 465}[security]
    return smtp_settings(
        host=parts.hostname,
        port=parts.port or default_port,
        user=unquote(parts.username or ""),
        password=unquote(parts.password or ""),
        security=security,
    ) | {"FROM": query.get("from")}


def smtp_settings(*, host: str, port: int, user: str, password: str, security: str) -> dict[str, Any]:
    if security not in SMTP_SECURITY:
        raise ConfigError("SMTP_SECURITY must be one of none, starttls, ssl.")
    return {
        "EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "EMAIL_HOST": host,
        "EMAIL_PORT": port,
        "EMAIL_HOST_USER": user,
        "EMAIL_HOST_PASSWORD": password,
        "EMAIL_USE_TLS": security == "starttls",
        "EMAIL_USE_SSL": security == "ssl",
    }


HEX_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}){1,2}$")


def brand_color(raw: str, default: str = "#06b6d4") -> str:
    return raw if HEX_COLOR.match(raw) else default
