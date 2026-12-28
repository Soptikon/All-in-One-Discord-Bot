# All-in-One Discord Bot by Sop's Services

A free, self-hosted Discord bot with tickets, giveaways, levels, welcome messages and security.
One bot can run on many servers, each with its own settings.

**Want a custom module or your own bot?** [Join Sop's Services](https://discord.gg/MVRJuyw65d)

## Features

- **Tickets:** members open a private thread with a button. Topics, claiming, transcripts, logs, stats and a blacklist.
- **Giveaways:** entry with a button, required role, pause, edit and reroll. Running giveaways survive a restart.
- **Levels:** XP for chatting, a leaderboard and role rewards.
- **Welcome:** welcome image, custom welcome and goodbye messages, automatic role.
- **Security:** anti-link, anti-spam, anti-raid, anti-bot, mass-mention and bad-word filters, lockdown.

Everything is set up with slash commands, no config files to edit.

## Install

You need Python 3.10 or newer and a bot token from the
[Discord Developer Portal](https://discord.com/developers/applications).
Download the files with **Code → Download ZIP** and extract them.

**Windows:** install [Python](https://www.python.org/downloads/) (tick *Add python.exe to PATH*), then double-click
`install.bat`. The bot runs as long as its window is open. Next time, use `start.bat`.

**Linux server:** run this in the bot folder. With systemd, the bot also starts by itself after a reboot.

```bash
bash install.sh
```

**Hosting panel:**

1. Upload the files and set the start file to `bot.py`.
2. Rename `.env.example` to `.env` and put your token in it.
3. In the Developer Portal, open the Bot page and turn on **Server Members Intent** and **Message Content Intent**.
4. Start the bot. The invite link is in the console.

Run the bot in one place only, otherwise it answers twice.

## First setup

| Module | Commands |
|---|---|
| Welcome | `/welcome-setup`, `/welcome-message`, `/welcome-test`, optionally `/goodbye-setup` and `/autorole` |
| Levels | `/level-setup`, `/level-reward-add` |
| Security | `/security-logs`, `/whitelist`, then `/security-setup` to turn it on |
| Giveaways | `/gstart` |
| Tickets | `/ticketsetup`, `/ticketcategory`, `/ticketlogs`, `/ticketpanel` |

- If the bot should give out roles, move its own role above them in Server Settings → Roles.
- Before you use `/antilink`, add channels where invites are allowed with `/whitelist channel:`.
- Only people with Manage Server see the setup commands. You can change that in Server Settings → Integrations.

## Good to know

- **Update:** replace the files, keep `.env` and `data`, and run the installer again.
- **Backup:** settings, levels, giveaways and tickets are saved in the `data` folder.
- **Problems:** on Linux look into `bot.log`, on Windows into the bot window.
- **Token:** never share `.env`. Anyone who has your token controls your bot.

## Support

The bot is free and provided as is, without support for setup or hosting.
Paid custom work is available on [Discord](https://discord.gg/MVRJuyw65d).

## License

[PolyForm Noncommercial 1.0.0](LICENSE). You can use, change and share this bot for free for noncommercial purposes.
Selling it or using it commercially, changed or not, is not allowed. For a commercial license, ask on
[Discord](https://discord.gg/MVRJuyw65d).

The Inter font in `assets` has its own license, the [SIL Open Font License 1.1](https://openfontlicense.org).
