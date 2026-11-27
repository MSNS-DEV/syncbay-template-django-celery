# syntax=docker/dockerfile:1

# ---- builder: install locked dependencies into a virtualenv, collect static files ----
FROM python:3.12-alpine3.22 AS builder
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=0 \
    UV_PROJECT_ENVIRONMENT=/opt/venv PIP_DISABLE_PIP_VERSION_CHECK=1
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /src
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project \
 && find /opt/venv -name '*.so' -exec strip --strip-unneeded {} + 2>/dev/null; \
    find /opt/venv -type d -name tests -prune -exec rm -rf {} + \
 && SITE=/opt/venv/lib/python3.12/site-packages \
 # Django's own locale files are unused (USE_I18N=False); they are ~30 MB.
 && find "$SITE/django" \( -name '*.po' -o -name '*.mo' \) -delete \
 # Ship third-party packages as bytecode only (smaller image); the app keeps its sources.
 && /opt/venv/bin/python -m compileall -q -b -j 0 "$SITE" >/dev/null \
 && find "$SITE" -name '*.py' -delete \
 && find "$SITE" -type d -name __pycache__ -prune -exec rm -rf {} +
COPY manage.py supervise.py docker-entrypoint.sh ./
COPY newsletter_site ./newsletter_site
COPY newsletter ./newsletter
# Static files are collected at build time; the dummy values only let settings import.
RUN DJANGO_SECRET_KEY=build-only-not-a-secret-0123456789abcdef \
    DATABASE_URL=postgres://build:build@localhost:5432/build REDIS_URL=redis://localhost:6379/0 \
    /opt/venv/bin/python manage.py collectstatic --noinput -v 0 \
 && /opt/venv/bin/python -m compileall -q manage.py supervise.py newsletter_site newsletter

# ---- runtime ----
FROM python:3.12-alpine3.22
RUN addgroup -S app && adduser -S -G app -h /app -s /sbin/nologin app
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PORT=8000 ROLE=all
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder --chown=root:root /src /app
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --retries=3 \
  CMD wget -qO- "http://127.0.0.1:${PORT}/health" >/dev/null || exit 1
STOPSIGNAL SIGTERM
CMD ["/app/docker-entrypoint.sh"]
