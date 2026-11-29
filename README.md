# Django 5 & Celery Newsletter

A newsletter manager with double opt-in, CSV import and export, and scheduled batch sending. Django 5 and a Celery 5 worker with beat run in **one** container, so a single deploy is complete.

[![CI](https://github.com/MSNS-DEV/syncbay-template-django-celery/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/MSNS-DEV/syncbay-template-django-celery/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/MSNS-DEV/syncbay-template-django-celery)](https://github.com/MSNS-DEV/syncbay-template-django-celery/releases)
[![GitHub stars](https://img.shields.io/github/stars/MSNS-DEV/syncbay-template-django-celery?style=flat)](https://github.com/MSNS-DEV/syncbay-template-django-celery/stargazers)
[![Discussions](https://img.shields.io/github/discussions/MSNS-DEV/syncbay-template-django-celery)](https://github.com/MSNS-DEV/syncbay-template-django-celery/discussions)

![Home page in light mode](docs/screenshots/home-light.png)

[![Deploy to Syncbay](https://syncbay.app/button.svg)](https://syncbay.app/new?template=MSNS-DEV/syncbay-template-django-celery)

## Features

- **Double opt-in sign-up:** a public form (email, optional name) sends a confirmation email with a signed link that expires after 7 days. A hidden honeypot field catches naive bots, and a per-IP rate limit in Redis returns `429` with `Retry-After`. The answer is the same whether or not an address is already subscribed.
- **One-click unsubscribe:** every newsletter has a personal signed link plus the `List-Unsubscribe` and `List-Unsubscribe-Post: List-Unsubscribe=One-Click` headers (RFC 8058), so Gmail and Apple Mail show their own unsubscribe button. Opening the link shows a confirm button; link scanners never unsubscribe anybody.
- **Staff UI** at `/staff/` (separate from the Django admin):
  - Subscribers: search, filter by status and source, delete, and export the current filter as CSV.
  - CSV import runs as a Celery task. The page polls `/staff/api/tasks/<id>/` for progress and then lists every skipped row with the reason (invalid email, missing email, duplicate in file, unsubscribed). People who unsubscribed are never re-added.
  - Newsletters: write Markdown with a server-side preview, then send now or schedule for later.
- **Sending:** the worker snapshots one delivery record per active subscriber and sends in batches (50 per SMTP connection by default). A permanent SMTP error (5xx) fails only that recipient. A transient error (connection loss, 4xx) retries the batch with backoff, and recipients that already got the email are skipped. The detail page updates while sending.
- **Scheduling:** django-celery-beat's database scheduler stores scheduled sends, so they survive restarts. A daily housekeeping task removes sign-ups that were never confirmed.
- **One container, two roles:** a tiny Python supervisor runs gunicorn (1 worker, 4 threads) and `celery worker -B --pool solo`. It forwards SIGTERM to both and exits if either dies. Set `ROLE=web` or `ROLE=worker` to run them as separate services.
- **Operations:** `/health` checks the database and Redis and reports the worker heartbeat. Logs are JSON, one line per request. Migrations run at start under a Postgres advisory lock, and static files are collected at build time and served by whitenoise.
- **Security:** CSRF protection, Secure/HttpOnly/SameSite=Lax cookies when `DEBUG=false`, a strict CSP with `frame-ancestors 'none'`, argon2id password hashing, a rate-limited staff login, Markdown sanitised with nh3, CSV export protected against formula injection, and a non-root container.
- **Small footprint:** the image is about 160 MB, and gunicorn plus the worker and beat idle at about 175 MB of RAM in total (see [`docs/metrics.json`](docs/metrics.json)).

| Sent newsletter | Dark |
| --- | --- |
| ![Sent newsletter](docs/screenshots/newsletter-sent.png) | ![Subscribe page, dark](docs/screenshots/home-dark.png) |

![CSV import finished: 3 added, 3 skipped rows with their reasons](docs/screenshots/import-report.png)

## Quick start

```bash
docker compose up
```

- App: <http://localhost:15500>. Log in at <http://localhost:15500/accounts/login/> as `admin@example.com` / `local-admin-password-123`.
- Mailpit (catches every email): <http://localhost:15525>. Subscribe on the start page, then click the confirmation link in Mailpit.
- Django admin: <http://localhost:15500/admin/>.

Migrations, the first admin account and a demo draft newsletter are created automatically. Set `APP_PORT` or `MAILPIT_PORT` to change the host ports.

## Local development without Docker

You need Python 3.12, [uv](https://docs.astral.sh/uv/), PostgreSQL 16, Redis 7 and an SMTP sink (for example `docker run -p 1025:1025 -p 8025:8025 axllent/mailpit`).

```bash
uv sync                                    # .venv with app + dev dependencies
cp .env.example .env                       # edit DATABASE_URL / REDIS_URL / EMAIL_URL
set -a && . ./.env && set +a
uv run python manage.py startup            # migrate + first admin + schedules
DEBUG=true uv run python manage.py runserver 8000
# in a second terminal (same env):
uv run celery -A newsletter_site worker -B --pool solo --loglevel INFO
```

`uv run python supervise.py` starts gunicorn and the worker together, exactly as the container does.

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `DATABASE_URL` | required | `postgres://…` (`?sslmode=require` supported) |
| `REDIS_URL` | required | Celery broker and result backend, rate limits, worker heartbeat |
| `DJANGO_SECRET_KEY` | required | ≥ 32 characters. It signs sessions and email links, so keep it stable |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | required on first start | Creates the first superuser while none exists (password ≥ 12 characters). An existing admin is never changed |
| `ROLE` | `all` | `all` = gunicorn + worker + beat; `web`; `worker` (runs beat too, so run only one worker service) |
| `PORT` | `8000` | Listen port |
| `DEBUG` | `false` | Debug pages; also turns off Secure cookies |
| `ALLOWED_HOSTS` | `.syncbay.app,localhost,127.0.0.1,[::1]` | Hosts the app answers to. Add your custom domain. `/health` answers on any host |
| `CSRF_TRUSTED_ORIGINS` | `https://*.syncbay.app` | HTTPS origins allowed to POST forms. Add `https://your.domain` |
| `SITE_URL` | – | Public origin for email links. If unset, the origin of the request that started the send is used |
| `TRUSTED_PROXY_HOPS` | `0` | Proxies that append to `X-Forwarded-For` (`1` on Syncbay). Also trusts `X-Forwarded-Proto` |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1,::1` | gunicorn: proxy IPs allowed to set forwarding headers |
| `TIME_ZONE` | `UTC` | Time zone for scheduling and display |
| `EMAIL_URL` | – | `smtp://`, `smtp+tls://` (STARTTLS, 587), `smtps://` (TLS, 465), `console://`; `?from=` sets the sender. Without it (or `SMTP_HOST`), emails are only logged |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_SECURITY` | –, `587`, –, –, `starttls` | Alternative to `EMAIL_URL` (`SMTP_SECURITY`: `none`, `starttls`, `ssl`) |
| `DEFAULT_FROM_EMAIL` | `no-reply@localhost` | Sender address |
| `NEWSLETTER_BATCH_SIZE` | `50` | Recipients per sending task / SMTP connection |
| `SEND_MAX_RETRIES` | `3` | Batch retries after transient SMTP errors (backoff 30 s, 60 s, 120 s …) |
| `SUBSCRIBE_RATE_LIMIT` / `SUBSCRIBE_RATE_WINDOW` | `5` / `600` | Sign-ups per IP per window (seconds) |
| `LOGIN_RATE_LIMIT` | `10` | Staff login attempts per IP per minute |
| `CONFIRM_TOKEN_MAX_AGE` | `604800` | Confirmation link lifetime (seconds) |
| `PENDING_RETENTION_DAYS` | `30` | Unconfirmed sign-ups are deleted after this |
| `IMPORT_MAX_BYTES` | `5242880` | Largest CSV upload |
| `SEED_DEMO_DATA` | `false` (`true` in compose) | Creates one demo draft newsletter on first start |
| `DB_CONN_MAX_AGE` | `60` | Seconds a DB connection is reused (at most one per gunicorn thread) |
| `LOG_LEVEL` | `info` | `debug`, `info`, `warning`, `error` |
| `BRAND_NAME` | `Syncbay` | Name in the header and emails |
| `BRAND_LOGO_URL` | – | Optional logo URL |
| `BRAND_PRIMARY` | `#06b6d4` | Primary colour (hex) |

The app exits at start with a clear message when a required variable is missing or invalid. See [`.env.example`](.env.example).

## Architecture

```mermaid
flowchart LR
  V[Visitor / staff browser] -->|HTTPS| G
  subgraph C[One container: supervise.py]
    G[gunicorn<br/>1 worker x 4 threads<br/>Django + whitenoise]
    W[celery worker -B<br/>solo pool + beat<br/>heartbeat thread]
  end
  G -->|psycopg 3| P[(PostgreSQL<br/>subscribers, newsletters,<br/>deliveries, imports, beat schedule)]
  W --> P
  G -->|enqueue / task state / rate limits| R[(Redis<br/>broker + results)]
  R --> W
  W -->|SMTP batches| M[SMTP server<br/>Mailpit locally]
  M -.->|confirm / unsubscribe links| V
```

- `supervise.py` runs gunicorn and/or the worker (`ROLE`), forwards signals and exits when a child dies. `docker-entrypoint.sh` runs `manage.py startup` first (migrate + bootstrap under an advisory lock).
- `newsletter/tasks.py` holds the Celery tasks: confirmation email, CSV import with progress, `send_newsletter` → `send_batch`, and housekeeping. `newsletter/services.py` holds subscribe, confirm, unsubscribe, send now, schedule and cancel.
- `newsletter/csvio.py` parses CSVs (header aliases, delimiter sniffing, row-level validation). `newsletter/tokens.py` handles the signed links, and `newsletter/rendering.py` turns Markdown into sanitised HTML and plain text.
- `newsletter_site/celery.py` sets up JSON logging for the worker and the 30 s heartbeat in Redis (`/health` reports `"worker": "stale"` after 90 s). The worker status does not change the health status code, because the worker may run in another container.

The full spec is in [`docs/spec.md`](docs/spec.md).

## Tests

```bash
uv run ruff check . && uv run ruff format --check .   # lint + format
uv run mypy                                            # strict, with django-stubs
uv run pytest tests/unit                               # no services needed

# Integration tests use the compose Postgres, Redis and Mailpit (published on loopback):
docker compose -f compose.yaml -f compose.test.yaml up -d --wait
uv run pytest tests/integration

# Playwright end-to-end tests against the running stack (:15500, Mailpit API on :15525)
cd e2e && npm ci && npx playwright install chromium && npm test
```

- Integration tests run Celery in eager mode. They cover the opt-in flow, honeypot and rate limits, CSV import reports, batch sending with simulated permanent and transient SMTP failures (retries without duplicates), scheduling, bootstrap, and one batch over real SMTP into Mailpit.
- The end-to-end suite drives the real worker and beat. It covers health, the light/dark theme and toggle, a validation error, and the full flow: subscribe → confirmation email in Mailpit → confirm → staff login → CSV import with progress and skipped rows → compose → send → delivery records and emails in Mailpit → unsubscribe link. It also checks that a scheduled newsletter goes out through the embedded beat, and refreshes `docs/screenshots/`.

CI (`.github/workflows/ci.yml`) runs all of this, plus `docker build` and `pip-audit`.

## Measured footprint

Measured on 2026-11-27 with Docker 29 on Linux; the raw numbers are in [`docs/metrics.json`](docs/metrics.json). Your hardware will give different numbers.

| Metric | Value |
| --- | --- |
| Image size (`docker image inspect`) | 160.2 MB |
| Idle memory, app container (gunicorn + Celery worker + beat) | 175.2 MB |
| Cold start until `/health` answers 200 | 4,842 ms (4.8 s) |
| Base images | `python:3.12-alpine3.22`, `postgres:16-alpine`, `redis:7-alpine`, `axllent/mailpit:v1.34.0` |

Image size is `docker image inspect --format '{{.Size}}'` divided by 10⁶. Idle memory is `docker stats --no-stream` for the app container after the stack is healthy, five requests and 60 s of idle time. Cold start is the time from `docker compose up -d app`, with the database services already healthy, until `/health` answers 200.

## Deploy on Syncbay

Click **Deploy to Syncbay** above. `syncbay.json` asks for a PostgreSQL database (`DATABASE_URL`) and a Redis instance (`REDIS_URL`), generates `DJANGO_SECRET_KEY` and asks you for `ADMIN_EMAIL` and `ADMIN_PASSWORD`. Set `EMAIL_URL` (for example `smtp+tls://apikey:…@smtp.your-provider.com:587`) and `DEFAULT_FROM_EMAIL` so that emails are actually delivered. `TRUSTED_PROXY_HOPS=1` makes rate limits use the real client IP behind the Syncbay edge. If you add a custom domain, append it to `ALLOWED_HOSTS` and `https://<domain>` to `CSRF_TRUSTED_ORIGINS`, and set `SITE_URL`. The app listens on port 8000, and the health check path is `/health`.

## Community

- **Questions and ideas:** [Discussions](https://github.com/MSNS-DEV/syncbay-template-django-celery/discussions). Ask in Q&A, and share what you built in Show and tell.
- **Bugs and feature requests:** [open an issue](https://github.com/MSNS-DEV/syncbay-template-django-celery/issues/new/choose). New here? Try a [good first issue](https://github.com/MSNS-DEV/syncbay-template-django-celery/labels/good%20first%20issue).
- **Contributing:** read [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md).
- **Security:** report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)

---

Built by [MSNS-DEV](https://github.com/MSNS-DEV) · Deploy on [Syncbay](https://syncbay.app)
