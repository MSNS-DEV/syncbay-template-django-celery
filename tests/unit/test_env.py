import pytest

from newsletter_site.env import (
    ConfigError,
    brand_color,
    env_bool,
    env_int,
    parse_database_url,
    parse_email_url,
)


def test_parse_database_url_with_options():
    db = parse_database_url("postgres://us%40r:p%3Ass@db.example.com:6543/news?sslmode=require")
    assert db["NAME"] == "news"
    assert db["USER"] == "us@r"
    assert db["PASSWORD"] == "p:ss"
    assert db["HOST"] == "db.example.com"
    assert db["PORT"] == "6543"
    assert db["OPTIONS"] == {"sslmode": "require"}


@pytest.mark.parametrize("url", ["mysql://u:p@h/db", "postgres://u:p@h/"])
def test_parse_database_url_rejects_bad_urls(url):
    with pytest.raises(ConfigError):
        parse_database_url(url)


def test_parse_email_url_variants():
    plain = parse_email_url("smtp://mailpit:1025")
    assert plain["EMAIL_HOST"] == "mailpit"
    assert plain["EMAIL_PORT"] == 1025
    assert not plain["EMAIL_USE_TLS"]
    assert not plain["EMAIL_USE_SSL"]

    tls = parse_email_url("smtp+tls://apikey:s%2Fecret@smtp.example.com?from=News%20%3Cn%40example.com%3E")
    assert tls["EMAIL_PORT"] == 587
    assert tls["EMAIL_USE_TLS"]
    assert tls["EMAIL_HOST_USER"] == "apikey"
    assert tls["EMAIL_HOST_PASSWORD"] == "s/ecret"
    assert tls["FROM"] == "News <n@example.com>"

    ssl = parse_email_url("smtps://u:p@smtp.example.com")
    assert ssl["EMAIL_PORT"] == 465
    assert ssl["EMAIL_USE_SSL"]

    console = parse_email_url("console://")
    assert console["EMAIL_BACKEND"].endswith("console.EmailBackend")


@pytest.mark.parametrize("url", ["http://smtp.example.com", "smtp://"])
def test_parse_email_url_rejects_bad_urls(url):
    with pytest.raises(ConfigError):
        parse_email_url(url)


def test_brand_color():
    assert brand_color("#ff0000") == "#ff0000"
    assert brand_color("#abc") == "#abc"
    assert brand_color("red; background:url(x)") == "#06b6d4"


def test_env_bool_and_int(monkeypatch):
    monkeypatch.setenv("X_FLAG", "yes")
    assert env_bool("X_FLAG", False) is True
    monkeypatch.setenv("X_FLAG", "maybe")
    with pytest.raises(ConfigError):
        env_bool("X_FLAG", False)
    monkeypatch.setenv("X_NUM", "0")
    with pytest.raises(ConfigError):
        env_int("X_NUM", 5, minimum=1)
    monkeypatch.delenv("X_NUM")
    assert env_int("X_NUM", 5) == 5
