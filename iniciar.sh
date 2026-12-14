#!/usr/bin/env bash
# Arranque de MediQA en desarrollo.
set -e
cd "$(dirname "$0")"
[ -f .env ] && set -a && . ./.env && set +a
export DATABASE_URL="${DATABASE_URL:-postgresql+psycopg2://postgres:mediqa@127.0.0.1:5433/mediqa}"
echo "→ MediQA en http://localhost:8000"
exec uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
