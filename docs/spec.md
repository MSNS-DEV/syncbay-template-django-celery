# Spec: Django 5 & Celery Newsletter (`django-celery`)

## Purpose

A self-hosted newsletter manager that shows how to run Django and Celery as **one** deployable
service. Visitors subscribe through a double opt-in form. Staff manage subscribers, import and
export CSV files, write newsletters in Markdown and send them now or at a scheduled time. All
slow work (emails, imports, sending) runs in a Celery worker with an embedded beat scheduler.

One container image runs both roles. By default (`ROLE=all`) a small Python supervisor starts
gunicorn and one Celery worker with embedded beat, forwards SIGTERM/SIGINT to both and exits
when either dies. `ROLE=web` or `ROLE=worker` splits them into separate services.

## Features

1. **Public subscribe form** at `/` (email, optional name, hidden honeypot field `website`).
   - At most 3 confirmation emails per address per day, whatever the sender IP (further sign-ups
     get the same "check your inbox" page and no email).
   - Per-IP rate limit in Redis (`SUBSCRIBE_RATE_LIMIT` per `SUBSCRIBE_RATE_WINDOW` seconds); over
     the limit the form answers `429` with `Retry-After`.
   - A filled honeypot returns the normal "check your inbox" page and does nothing.
   - Responses never reveal whether an address is already subscribed.
   - New or previously unsubscribed addresses become `pending`, and a Celery task sends a
     confirmation email with a signed, expiring token (`CONFIRM_TOKEN_MAX_AGE`, 7 days).
2. **Double opt-in:** `GET /confirm/<token>/` marks the subscriber `active` and stores
   `confirmed_at`. Invalid or expired tokens show an error page (400).
3. **Unsubscribe:** every newsletter carries a per-recipient signed link plus RFC 8058 headers
   `List-Unsubscribe: <https://…/unsubscribe/<token>/>` and
   `List-Unsubscribe-Post: List-Unsubscribe=One-Click`. `GET` shows a one-button page (link
   scanners do not unsubscribe anybody); `POST` (the button or a mail client's one-click POST)
   unsubscribes. The token is the credential, so that POST is CSRF-exempt.
4. **Staff UI** under `/staff/` (Django auth, `is_staff` required), separate from `/admin/`:
   - Dashboard: subscriber counts by status, recent newsletters, worker status.
   - Subscribers: search (email/name), filter by status and source, 50 per page, delete.
   - CSV import: upload (≤ `IMPORT_MAX_BYTES`, default 5 MB) → `ImportJob` row (CSV text kept in
     the DB, so it works when web and worker are separate containers) → Celery task. The
     task reports progress through Celery task state (`PROGRESS` with `processed/total`); the
     page polls `GET /staff/api/tasks/<task_id>/`. The finished job lists skipped rows with
     row number and reason (invalid email, duplicate in file, unsubscribed, missing column).
     Imported addresses become `active`; existing active/pending ones get their name updated.
     Addresses that unsubscribed are never re-activated by an import.
   - CSV export of the current filter (`email,name,status,source,created_at,confirmed_at`).
   - Newsletters: compose (subject, Markdown body, server-side preview), edit drafts, send now,
     schedule for a UTC date/time, cancel a schedule. Detail page shows delivery counts and a
     paginated delivery table (filter by status) and polls stats while sending.
5. **Sending:** `send_newsletter(id)` locks the newsletter, snapshots one `Delivery` row per
   active subscriber (unique per newsletter + subscriber), then queues `send_batch` tasks of
   `NEWSLETTER_BATCH_SIZE` (default 50) deliveries. A batch opens one SMTP connection and sends
   each queued delivery as multipart text + HTML. Permanent SMTP errors (5xx, refused
   recipient) mark that delivery `failed`; transient errors (connection, 4xx) retry the batch
   with exponential backoff up to `SEND_MAX_RETRIES` (3), after which the rest are `failed`.
   Already-sent deliveries are skipped on retry, so a retry never sends twice. When no
   delivery is queued, the newsletter becomes `sent`.
6. **Scheduling:** a scheduled newsletter gets a django-celery-beat `ClockedSchedule` +
   one-off `PeriodicTask` (DB scheduler, so it survives restarts). Cancel deletes it.
7. **Housekeeping (beat, daily):** delete `pending` subscribers that never confirmed within
   `PENDING_RETENTION_DAYS` (30) and clear the CSV text of finished import jobs.
8. **Worker heartbeat:** the worker writes `newsletter:worker:heartbeat` (unix time, TTL 120 s)
   to Redis every 30 s from a background thread. `/health` reports `"worker": "ok"` when the
   heartbeat is younger than 90 s, otherwise `"stale"`.
9. **First admin:** on start, if no superuser exists, one is created from `ADMIN_EMAIL` /
   `ADMIN_PASSWORD` (validated with Django's password validators). Startup fails with a clear
   message when neither a superuser nor these variables exist. An existing admin is never changed.
10. **Demo seed:** with `SEED_DEMO_DATA=true` and no newsletters, one draft newsletter that
    explains the features is created. No fake subscribers are created.
11. **Django admin** at `/admin/` for all models, including beat's periodic tasks.

## Data model (`newsletter` app)

- `Subscriber`: `email` (lower-cased, unique), `name`, `status` (`pending|active|unsubscribed`),
  `source` (`form|import|admin`), `created_at`, `confirmed_at`, `unsubscribed_at`.
  Indexes on `status`, `created_at`.
- `ImportJob`: `filename`, `created_by` (FK user, null), `status` (`queued|running|done|failed`),
  `task_id`, `csv_text`, `total_rows`, `created_count`, `updated_count`, `skipped_count`,
  `report` (JSON list of `{row, email, reason}`, first 500), `error`, `created_at`,
  `finished_at`.
- `Newsletter`: `subject`, `body_markdown`, `status` (`draft|scheduled|sending|sent|failed`),
  `scheduled_at`, `periodic_task` (FK beat `PeriodicTask`, null), `site_url` (base for links when
  no `SITE_URL` is set), `created_by`, `created_at`, `updated_at`, `started_at`, `finished_at`.
- `Delivery`: `newsletter` (FK), `subscriber` (FK, `SET_NULL`), `email` (snapshot), `status`
  (`queued|sent|failed`), `attempts`, `error`, `sent_at`. Unique `(newsletter, subscriber)`,
  index `(newsletter, status)`.

## Routes

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| GET | `/` | – | Landing page + subscribe form |
| POST | `/subscribe/` | – (CSRF, rate limit, honeypot) | Subscribe → "check your inbox" |
| GET | `/confirm/<token>/` | token | Confirm subscription |
| GET/POST | `/unsubscribe/<token>/` | token | Unsubscribe page / one-click |
| GET | `/health` | – | DB + Redis + worker heartbeat |
| GET | `/brand.css` | – | `--brand-primary` / `--brand-name` CSS variables |
| GET/POST | `/accounts/login/`, POST `/accounts/logout/` | – | Staff login (rate limited) |
| GET | `/staff/` | staff | Dashboard |
| GET | `/staff/subscribers/` | staff | List/search/filter |
| POST | `/staff/subscribers/<id>/delete/` | staff | Delete subscriber |
| GET | `/staff/subscribers/export.csv` | staff | CSV export |
| GET/POST | `/staff/subscribers/import/` | staff | Upload CSV |
| GET | `/staff/imports/<id>/` | staff | Import progress + report |
| GET | `/staff/api/tasks/<task_id>/` | staff | JSON task state/progress (+ import report) |
| GET | `/staff/newsletters/` | staff | List |
| GET/POST | `/staff/newsletters/new/`, `/staff/newsletters/<id>/edit/` | staff | Compose / preview / save draft |
| GET | `/staff/newsletters/<id>/` | staff | Detail + deliveries |
| POST | `/staff/newsletters/<id>/send/`, `/schedule/`, `/cancel/` | staff | Send now / schedule / cancel |
| GET | `/staff/api/newsletters/<id>/stats/` | staff | JSON delivery counts |
| * | `/admin/` | superuser/staff | Django admin |

## Environment

Required: `DATABASE_URL`, `REDIS_URL`, `DJANGO_SECRET_KEY` (≥ 32 chars); `ADMIN_EMAIL` +
`ADMIN_PASSWORD` until a superuser exists.
Optional: `ROLE`, `PORT`, `DEBUG`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL`,
`TRUSTED_PROXY_HOPS`, `EMAIL_URL` or `SMTP_HOST/SMTP_PORT/SMTP_USER/SMTP_PASSWORD/SMTP_SECURITY`,
`DEFAULT_FROM_EMAIL`, `NEWSLETTER_BATCH_SIZE`, `SEND_MAX_RETRIES`, `SUBSCRIBE_RATE_LIMIT`,
`SUBSCRIBE_RATE_WINDOW`, `LOGIN_RATE_LIMIT`, `CONFIRM_TOKEN_MAX_AGE`, `PENDING_RETENTION_DAYS`,
`IMPORT_MAX_BYTES`, `DB_POOL_SIZE`, `LOG_LEVEL`, `SEED_DEMO_DATA`, `BRAND_NAME`, `BRAND_LOGO_URL`,
`BRAND_PRIMARY`, `TIME_ZONE`. Full table in the README and `.env.example`.

Without `EMAIL_URL`/`SMTP_HOST`, emails are written to the log (console backend) and a warning
is logged at start; this is for local development only.

## Services

PostgreSQL 16 (`DATABASE_URL`), Redis 7 (`REDIS_URL`: Celery broker, result backend, rate
limits, heartbeat). Compose adds Mailpit as a local SMTP sink (UI on port 15525).

## Process model and footprint

Supervisor (`python -m newsletter_site.supervisor`) → `gunicorn` (1 worker, gthread, 4
threads, graceful timeout 10 s) and `celery worker -B --pool solo --concurrency 1
--without-gossip --without-mingle --without-heartbeat`. Entry point runs `migrate`,
`ensure_admin` and the seed before starting them (`ROLE=web|all`; the worker only waits for
the database). Static files are collected at build and served by whitenoise. Target: whole
container idle RAM < 256 MB.

## Non-goals

Bounce/complaint processing, open/click tracking, multiple lists or segments, templates
designer, per-subscriber custom fields, attachments, multi-tenant accounts, a public API.
