#!/usr/bin/env bash
set -e

# Launch background auto-account worker (reads config.active & pending_phones_queue from SQLite)
python account_worker.py &
WORKER_PID=$!

cleanup() {
  kill "$WORKER_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

exec python controller_bot.py
