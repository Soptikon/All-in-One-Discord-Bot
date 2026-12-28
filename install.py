"""Second part of the installation: token, intents and invite. Run by install.sh and install.bat.

The token is sent only to Discord and saved to .env.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

import discord
from dotenv import dotenv_values, set_key

from bot import PERMISSIONS

ENV = Path(__file__).resolve().parent / ".env"
API = "https://discord.com/api/v10/applications/@me"
AGENT = f"DiscordBot (https://github.com/Pycord-Development/pycord, {discord.__version__})"
# Each intent has two bits: for verified bots and for bots under 100 servers (the API can turn that one on).
INTENTS = {"Server Members Intent": (1 << 14, 1 << 15), "Message Content Intent": (1 << 18, 1 << 19)}


def request(token, changes=None):
    """The application the token belongs to. With `changes` it is updated."""
    call = urllib.request.Request(
        API, method="PATCH" if changes else "GET",
        data=json.dumps(changes).encode() if changes else None,
        headers={"Authorization": f"Bot {token}", "User-Agent": AGENT,
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(call, timeout=20) as response:
        return json.load(response)


def missing(app):
    flags = app.get("flags") or 0
    return [name for name, (verified, limited) in INTENTS.items() if not flags & (verified | limited)]


def find_app(token):
    """The application, or None when the token isn't valid."""
    if not re.fullmatch(r"[\w.-]+", token, re.ASCII):
        return None
    try:
        return request(token)
    except urllib.error.HTTPError as error:
        if error.code == 401:
            return None
        raise


def ask_token():
    print("\nYour bot needs a token:\n"
          "  1. Open https://discord.com/developers/applications and click New Application.\n"
          "  2. Open the Bot page on the left, click Reset Token and copy it.\n"
          "Never share the token. Anyone who has it controls your bot.\n")
    while True:
        token = input("Paste the token here and press Enter: ").strip()
        token = token.removeprefix("DISCORD_TOKEN=").strip("\"' ")
        app = find_app(token) if token else None
        if app:
            os.system("cls" if os.name == "nt" else "clear")  # so the token doesn't stay on the screen
            return token, app
        print("\nDiscord did not accept that. Copy the token from the Bot page, "
              "not the Client Secret or Public Key.\n")


def enable_intents(token, app):
    if not missing(app):
        return
    flags = app.get("flags") or 0
    for verified, limited in INTENTS.values():
        if not flags & verified:
            flags |= limited
    try:
        app = request(token, {"flags": flags})
    except urllib.error.HTTPError:
        pass  # it didn't work automatically, the user turns them on
    while names := missing(app):
        print(f"\nOne more step. Open https://discord.com/developers/applications/{app['id']}/bot\n"
              f"and turn on: {', '.join(names)}. Then click Save Changes.\n")
        input("Press Enter when it's done: ")
        app = request(token)


def main():
    token = (dotenv_values(ENV).get("DISCORD_TOKEN") or "").strip()
    app = find_app(token) if token else None  # a repeated installation doesn't ask for the token again
    if not app:
        token, app = ask_token()
        ENV.touch(mode=0o600)
        set_key(ENV, "DISCORD_TOKEN", token, quote_mode="never")
        ENV.chmod(0o600)
    enable_intents(token, app)
    invite = discord.utils.oauth_url(app["id"], permissions=PERMISSIONS,
                                     scopes=("bot", "applications.commands"))
    print(f"\nToken OK: {app['name']}\n\nInvite the bot to your server:\n{invite}\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nInstallation cancelled. Run it again any time.")
    except urllib.error.HTTPError as error:
        sys.exit(f"\nDiscord returned an error ({error.code}). Try again in a few minutes.")
    except OSError as error:  # URLError and timeouts too
        sys.exit(f"\nSomething went wrong: {error}\nCheck your internet connection and try again.")
