#!/bin/sh
# Migrate + bootstrap (serialised by a Postgres advisory lock), then hand PID 1 to the supervisor,
# which runs gunicorn and/or the Celery worker depending on ROLE (all | web | worker).
set -eu
python manage.py startup
exec python supervise.py
