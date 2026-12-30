#!/usr/bin/env bash
set -e

# Single-service startup for Render:
# - Runs controller_bot.py (owns the Render HTTP Keep-Alive on $PORT)
# - If you also have bot.py, uncomment the line below to run it in background:
# python bot.py &

exec python controller_bot.py
