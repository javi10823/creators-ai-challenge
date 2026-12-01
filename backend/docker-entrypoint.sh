#!/bin/sh
# Migrate, seed (idempotent), then serve. One command, no manual steps.
set -e
alembic upgrade head
python -m app.seed
# Behind the host's proxy: trust X-Forwarded-* so https is detected (secure cookies).
export FORWARDED_ALLOW_IPS="${FORWARDED_ALLOW_IPS:-*}"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers
