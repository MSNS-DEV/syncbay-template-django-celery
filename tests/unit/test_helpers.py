import json
import logging
import smtplib

from django.test import RequestFactory, override_settings

from newsletter.emails import is_permanent_smtp_error
from newsletter.health import worker_state
from newsletter.ratelimit import client_ip
from newsletter_site.logging import JsonFormatter
from newsletter_site.middleware import loggable_path


def test_worker_state():
    assert worker_state(None) == "stale"
    assert worker_state("garbage") == "stale"
    assert worker_state("1000", now=1030) == "ok"
    assert worker_state("1000", now=1200) == "stale"


def test_smtp_error_classification():
    assert is_permanent_smtp_error(smtplib.SMTPRecipientsRefused({"a@x": (550, b"no such user")}))
    assert not is_permanent_smtp_error(smtplib.SMTPRecipientsRefused({"a@x": (451, b"try later")}))
    assert is_permanent_smtp_error(smtplib.SMTPDataError(554, b"rejected"))
    assert not is_permanent_smtp_error(smtplib.SMTPServerDisconnected("gone"))
    assert not is_permanent_smtp_error(smtplib.SMTPAuthenticationError(535, b"bad auth"))
    assert not is_permanent_smtp_error(ConnectionRefusedError())


def test_client_ip_respects_proxy_hops():
    rf = RequestFactory()
    request = rf.get("/", REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.9")
    with override_settings(TRUSTED_PROXY_HOPS=0):
        assert client_ip(request) == "10.0.0.1"
    with override_settings(TRUSTED_PROXY_HOPS=1):
        assert client_ip(request) == "203.0.113.9"
    with override_settings(TRUSTED_PROXY_HOPS=5):
        assert client_ip(request) == "6.6.6.6"


def test_tokens_never_logged():
    assert loggable_path("/confirm/abc:def/") == "/confirm/<token>/"
    assert loggable_path("/unsubscribe/xyz/") == "/unsubscribe/<token>/"
    assert loggable_path("/staff/") == "/staff/"


def test_json_formatter_includes_extra_and_stack():
    record = logging.LogRecord("x", logging.ERROR, __file__, 1, "boom %s", ("now",), None)
    record.status = 500
    try:
        raise ValueError("bad")
    except ValueError:
        import sys

        record.exc_info = sys.exc_info()
    data = json.loads(JsonFormatter().format(record))
    assert data["message"] == "boom now"
    assert data["status"] == 500
    assert "ValueError: bad" in data["stack"]
