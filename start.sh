#!/bin/bash
# Starts the bot in the background (Linux). Does nothing if it is already running.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
exec 9>.bot.lock
flock -n 9 || { echo "The bot is already running."; exit 0; }
# The running bot holds the lock (fd 9), it is released when the bot exits.
PYTHONUNBUFFERED=1 setsid nohup .venv/bin/python bot.py >> bot.log 2>&1 < /dev/null &
echo "Bot started, PID $!"
