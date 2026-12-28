#!/bin/bash
# Installation on Linux: bash install.sh
# Can be run again, for example after an update. The token and data stay.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
DIR=$PWD
fail() { echo; echo "Stopped: $*"; exit 1; }

SUDO=
[ "$(id -u)" = 0 ] || SUDO=sudo

echo "Sop's Services bot: installation"

# ---------- Python and libraries ----------
ready() { python3 -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; }
if ! ready && command -v apt-get >/dev/null; then
    echo "Installing Python..."
    $SUDO apt-get update -qq && $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-venv >/dev/null
fi
ready || fail "Python 3.10 or newer with the venv module is required. Install it and run this again."

echo "Installing libraries, this can take a minute..."
[ -x .venv/bin/python ] && .venv/bin/python -m pip --version >/dev/null 2>&1 \
    || python3 -m venv --clear .venv || fail "could not create .venv."
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt \
    || fail "could not install the libraries. Check your internet connection."

# ---------- token ----------
.venv/bin/python install.py || exit 1

# ---------- startup ----------
# The service also starts the bot after a server reboot. It is named after the folder, the prefix avoids a clash with system services.
NAME=discord-$(basename "$DIR" | tr -cs 'A-Za-z0-9_\n-' '-')
UNIT=/etc/systemd/system/$NAME.service
touch bot.log
SIZE=$(stat -c %s bot.log)

service() {
    [ -d /run/systemd/system ] || return 1
    if [ -e "$UNIT" ] && ! grep -qxF "WorkingDirectory=${DIR//%/%%}" "$UNIT"; then
        fail "a service named $NAME already exists for another folder. Rename this folder and run this again."
    fi
    echo "Setting up automatic start..."
    $SUDO tee "$UNIT" >/dev/null <<EOF || return 1
[Unit]
Description=Sop's Services Discord bot
Wants=network-online.target
After=network-online.target

[Service]
User=$(id -un)
WorkingDirectory=${DIR//%/%%}
Environment=PYTHONUNBUFFERED=1
ExecStart=/bin/bash -c 'exec flock -n -E 2 .bot.lock .venv/bin/python bot.py >> bot.log 2>&1'
Restart=always
RestartSec=10
# 2 = an error a restart won't fix (wrong token, intent turned off, bot already running)
RestartPreventExitStatus=2

[Install]
WantedBy=multi-user.target
EOF
    $SUDO systemctl daemon-reload && $SUDO systemctl enable -q "$NAME" || return 1
    $SUDO systemctl stop "$NAME"
    flock -n .bot.lock true || fail "the bot is already running. Stop it or reboot the server, then run this again."
    $SUDO systemctl start "$NAME"
}

if service; then
    HELP="It starts again by itself after a reboot.

  Stop:     ${SUDO:+sudo }systemctl stop $NAME
  Start:    ${SUDO:+sudo }systemctl start $NAME
  Restart:  ${SUDO:+sudo }systemctl restart $NAME"
else
    flock -n .bot.lock true || fail "the bot is already running. Stop it or reboot the server, then run this again."
    bash start.sh || exit 1
    HELP="After a reboot, start it again with: bash start.sh"
fi

# It's done only when the bot really connects.
for _ in $(seq 30); do
    NEW=$(tail -c +$((SIZE + 1)) bot.log)
    case $NEW in
        *"Bot is online"*)
            echo; echo "Done, your bot is online. $HELP"
            echo "  Log:      $DIR/bot.log"
            exit 0 ;;
        *STOPPED:*) break ;;
    esac
    sleep 1
done
echo "$NEW" | tail -n 15
fail "the bot did not come online. The reason should be above or in $DIR/bot.log."
