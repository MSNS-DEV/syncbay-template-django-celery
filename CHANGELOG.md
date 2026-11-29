# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.0] - 2026-11-27

### Added

- Public subscribe form with double opt-in (signed, expiring confirmation links), a honeypot
  field and a per-IP rate limit in Redis.
- One-click unsubscribe: per-recipient signed links plus `List-Unsubscribe` and
  `List-Unsubscribe-Post` (RFC 8058) headers.
- Staff UI: dashboard, subscriber search/filter/delete, CSV export, CSV import as a Celery task
  with live progress and a report of skipped rows.
- Newsletters in Markdown (sanitised HTML + plain text), preview, send now or schedule
  (django-celery-beat clocked one-off tasks), batch sending with per-recipient delivery
  records and retries with backoff on transient SMTP errors.
- One image for web and worker: a small supervisor runs gunicorn and a Celery worker with
  embedded beat (`ROLE=all|web|worker`), forwarding SIGTERM for graceful shutdown.
- `/health` with database, Redis and worker-heartbeat checks; JSON logs; first admin from
  `ADMIN_EMAIL`/`ADMIN_PASSWORD`; Django admin.
- Docker Compose stack with PostgreSQL, Redis and Mailpit; `syncbay.json` deploy manifest.
- Tests: ruff, mypy (django-stubs), pytest unit and integration suites, Playwright e2e.
- Community health files (contributing guide, Contributor Covenant 2.1, security policy, issue
  forms, pull request template) and a `release-announce` workflow that posts release notes to the
  Announcements discussion category.

### Security

- Each address gets at most 3 confirmation emails per 24 h, so sign-ups from rotating IPs can no
  longer mail-bomb an address through your SMTP account.
