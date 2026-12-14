#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$project_dir"

if [[ ! -x .venv/bin/python ]]; then
  "${PYTHON:-python3.11}" -m venv .venv
  .venv/bin/pip install -r backend/requirements.txt
fi
if [[ ! -d frontend/node_modules ]]; then
  (cd frontend && npm ci --no-fund --no-audit)
fi
mkdir -p var/storage var/staging
export APP_ENV=development
export DATABASE_URL="${DEV_DATABASE_URL:-sqlite:///$project_dir/var/app.db}"
export STORAGE_BACKEND=local
export STORAGE_ROOT="$project_dir/var/storage"
export STAGING_ROOT="$project_dir/var/staging"
export TASK_MODE=eager
export SESSION_COOKIE_SECURE=false
export BOOTSTRAP_ADMIN_USERNAME="${DEV_ADMIN_USERNAME:-admin}"
export BOOTSTRAP_ADMIN_PASSWORD="${DEV_ADMIN_PASSWORD:-Annotate2026!}"
export PUBLIC_ORIGIN="${DEV_ORIGIN:-http://127.0.0.1:5173}"

cleanup() {
  kill "$api_pid" "$web_pid" 2>/dev/null || true
}
trap cleanup EXIT INT TERM
(cd backend && exec ../.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000) &
api_pid=$!
(cd frontend && exec npm run dev -- --host 127.0.0.1 --port 5173 --strictPort) &
web_pid=$!
printf 'Development URL: %s\nDevelopment username: %s\n' "$PUBLIC_ORIGIN" "$BOOTSTRAP_ADMIN_USERNAME"
wait "$api_pid" "$web_pid"
