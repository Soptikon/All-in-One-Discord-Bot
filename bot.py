"""Free bot by Sop's Services: welcome messages, levels, security, giveaways and tickets.

    python bot.py

It has to run all the time and only once. It works on any number of servers.
The token is in .env, the data in data/bot.db.
"""

import asyncio
import sys
import traceback
from pathlib import Path

import discord
from dotenv import dotenv_values

from db import Database
from giveaways import Giveaways
from levels import Levels
from security import Security
from tickets import Tickets
from ui import ERROR, ping, private
from welcome import Welcome

ROOT = Path(__file__).resolve().parent
PERMISSIONS = discord.Permissions(
    view_channel=True, send_messages=True, read_message_history=True, attach_files=True,
    embed_links=True, manage_messages=True, manage_roles=True, kick_members=True,
    moderate_members=True, view_audit_log=True, manage_threads=True,
    create_private_threads=True, create_public_threads=True, send_messages_in_threads=True)


class ServicesBot(discord.Bot):
    def __init__(self, db):
        super().__init__(
            intents=discord.Intents(
                guilds=True, members=True, guild_messages=True, message_content=True),
            allowed_mentions=ping())
        self.db = db
        self.welcome, self.levels = Welcome(self, db), Levels(self, db)
        self.security, self.giveaways = Security(self, db), Giveaways(self, db)
        self.tickets = Tickets(self, db)
        for cog in (self.welcome, self.levels, self.security, self.giveaways, self.tickets):
            self.add_cog(cog)
        self.background = None

    async def on_ready(self):
        print(f"Bot is online as {self.user} on {len(self.guilds)} server(s). Invite:\n"
              + discord.utils.oauth_url(self.user.id, permissions=PERMISSIONS,
                                        scopes=("bot", "applications.commands")), flush=True)
        if self.background is None:  # on_ready fires again after every reconnect
            self.background = [asyncio.create_task(self.giveaways.loop()),
                               asyncio.create_task(self.cleanup())]

    async def cleanup(self):
        while True:
            await asyncio.sleep(600)
            self.levels.forget()
            self.security.forget()

    async def on_message(self, message):
        if message.guild is None or message.author.bot or message.webhook_id:
            return
        # Messages removed by security earn no XP.
        if message.is_system() or await self.security.check(message):
            return
        await self.levels.on_message(message)

    async def on_message_edit(self, before, after):
        if (after.guild and not after.author.bot and not after.webhook_id
                and before.content != after.content):
            await self.security.check(after, edited=True)

    async def on_member_join(self, member):
        if not await self.security.on_join(member):
            await self.welcome.on_join(member)

    async def on_member_update(self, before, after):
        if before.pending and not after.pending:
            await self.welcome.on_accepted(after)

    async def on_member_remove(self, member):
        if member.bot:
            return
        key = member.guild.id, member.id
        if key in self.security.removed:
            self.security.removed.discard(key)
            return
        await self.welcome.on_leave(member)

    async def on_raw_thread_delete(self, payload):
        self.tickets.on_thread_delete(payload.thread_id)

    async def on_interaction(self, interaction):
        if interaction.guild is None:
            return
        if interaction.type != discord.InteractionType.component:
            await super().on_interaction(interaction)
            return
        name, *args = interaction.data.get("custom_id", "").split(":")
        cog = {"levels": self.levels, "giveaways": self.giveaways, "tickets": self.tickets}.get(name)
        if cog:
            try:
                await cog.on_button(interaction, *args)
            except Exception as error:
                await self.report(interaction, error)

    async def on_application_command_error(self, ctx, error):
        await self.report(ctx.interaction, getattr(error, "original", error))

    async def report(self, interaction, error):
        traceback.print_exception(type(error), error, error.__traceback__)
        text = ("Discord didn't let me do that. Please check my permissions and the position of my role."
                if isinstance(error, discord.Forbidden) else ERROR)
        try:
            await private(interaction, text)
        except discord.HTTPException:  # the interaction has expired in the meantime
            pass


async def main():
    """Returns 2 when a person has to step in and restarting the bot makes no sense."""
    token = (dotenv_values(ROOT / ".env").get("DISCORD_TOKEN") or "").strip()
    if not token:
        print("STOPPED: DISCORD_TOKEN is missing in .env.")
        return 2
    bot = ServicesBot(Database(ROOT / "data" / "bot.db"))
    try:
        await bot.start(token)
    except discord.LoginFailure:
        print("STOPPED: Discord rejected the token. Check DISCORD_TOKEN in .env.")
        return 2
    except discord.PrivilegedIntentsRequired:
        print("STOPPED: turn on Server Members Intent and Message Content Intent "
              "on the Bot page of the Developer Portal.")
        return 2
    finally:
        if not bot.is_closed():
            await bot.close()
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("Bot stopped.")
