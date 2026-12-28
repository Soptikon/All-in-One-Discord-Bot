"""Welcome messages, goodbye messages and the automatic role."""

import asyncio
import io

import discord
from discord import Option

from card import welcome_card
from common import admin, channel_problem, role_problem
from ui import TextModal, clean, on_off, panel, ping, private

DEFAULTS = {
    "enabled": True, "channel": None, "image": True, "autorole": None,
    "message": "### Welcome, {name}!\n{user}, glad to have you in **{server}**.",
    "goodbye_channel": None,
    "goodbye_message": "### Goodbye, {name}\nThanks for being part of **{server}**.",
}
CARD = "welcome.png"
HINT = "Use {user}, {name}, {server} and {count}"


def fill(text, member):
    values = {"{user}": member.mention, "{name}": clean(member.display_name),
              "{server}": clean(member.guild.name), "{count}": f"{member.guild.member_count:,}"}
    for key, value in values.items():
        text = text.replace(key, value)
    return text


class Welcome(discord.Cog):
    def __init__(self, bot, db):
        self.bot, self.db = bot, db

    def settings(self, guild):
        return self.db.settings(guild.id, "welcome", DEFAULTS)

    async def message(self, member):
        """The welcome message as arguments for send()."""
        text = fill(self.settings(member.guild)["message"], member)
        if self.settings(member.guild)["image"]:
            try:
                avatar = await member.display_avatar.replace(size=256, static_format="png").read()
                card = await asyncio.to_thread(
                    welcome_card, avatar, member.display_name, member.name,
                    member.guild.member_count)
                return {"view": panel(text, image=CARD),
                        "file": discord.File(io.BytesIO(card), CARD)}
            except Exception as e:  # a welcome without an image is still better than none
                print(f"ERROR welcome card: {type(e).__name__}: {e}", flush=True)
        return {"view": panel(text)}

    async def on_join(self, member):
        # Anyone who hasn't accepted the rules yet gets the role afterwards (on_accepted).
        if not member.pending:
            await self.give_role(member)
        channel = member.guild.get_channel(self.settings(member.guild)["channel"] or 0)
        if self.settings(member.guild)["enabled"] and channel:
            await channel.send(**await self.message(member), allowed_mentions=ping(member.id))

    async def on_accepted(self, member):
        await self.give_role(member)

    async def on_leave(self, member):
        channel = member.guild.get_channel(self.settings(member.guild)["goodbye_channel"] or 0)
        if channel:
            await channel.send(view=panel(fill(self.settings(member.guild)["goodbye_message"], member)),
                               allowed_mentions=ping())

    async def give_role(self, member):
        role = member.guild.get_role(self.settings(member.guild)["autorole"] or 0)
        if not role:
            return
        try:
            await member.add_roles(role, reason="Autorole")
        except discord.HTTPException as e:
            print(f"ERROR autorole: HTTP {e.status}: {e.text}", flush=True)

    @admin("welcome-setup", "Configure the welcome channel")
    async def welcome_setup(self, ctx, channel: Option(discord.TextChannel, "Where to welcome new members")):
        problem = channel_problem(channel, "attach_files")
        if not problem:
            self.settings(ctx.guild).change(channel=channel.id, enabled=True)
        await private(ctx, problem or f"### Welcome Messages\nNew members will be welcomed in "
                                      f"{channel.mention}.\n-# See how it looks with /welcome-test.")

    @admin("welcome-message", "Set a custom welcome message")
    async def welcome_message(self, ctx):
        async def save(interaction, text):
            self.settings(ctx.guild).change(message=text)
            await private(interaction, "Welcome message saved. See it with /welcome-test.")
        await ctx.send_modal(TextModal("Welcome message", HINT, save, self.settings(ctx.guild)["message"]))

    @admin("welcome-test", "Test the welcome message")
    async def welcome_test(self, ctx):
        await ctx.defer(ephemeral=True)
        await ctx.followup.send(**await self.message(ctx.author), ephemeral=True,
                                allowed_mentions=ping())
        if not self.settings(ctx.guild)["channel"]:
            await private(ctx, "Nobody sees this yet. Pick a channel with /welcome-setup.")
        elif not self.settings(ctx.guild)["enabled"]:
            await private(ctx, "Welcome messages are off. Turn them on with /welcome-toggle.")

    @admin("welcome-image", "Enable or disable welcome images")
    async def welcome_image(self, ctx, enabled: Option(bool, "Show a welcome image")):
        self.settings(ctx.guild).change(image=enabled)
        await private(ctx, f"**Welcome images** {on_off(enabled)}")

    @admin("welcome-toggle", "Enable or disable welcome messages")
    async def welcome_toggle(self, ctx, enabled: Option(bool, "Send welcome messages")):
        self.settings(ctx.guild).change(enabled=enabled)
        text = f"**Welcome messages** {on_off(enabled)}"
        if enabled and not self.settings(ctx.guild)["channel"]:
            text += "\nPick a channel with /welcome-setup."
        await private(ctx, text)

    @admin("goodbye-setup", "Configure the goodbye channel")
    async def goodbye_setup(self, ctx, channel: Option(
            discord.TextChannel, "Leave empty to turn goodbye messages off", default=None)):
        problem = channel_problem(channel) if channel else None
        if not problem:
            self.settings(ctx.guild).change(goodbye_channel=channel.id if channel else None)
        await private(ctx, problem or (
            f"### Goodbye Messages\nI'll post in {channel.mention} when someone leaves."
            if channel else "**Goodbye messages** Off"))

    @admin("goodbye-message", "Set a custom goodbye message")
    async def goodbye_message(self, ctx):
        async def save(interaction, text):
            self.settings(ctx.guild).change(goodbye_message=text)
            preview = fill(text, interaction.user)
            await private(interaction, "Goodbye message saved. It will look like this:", preview)
        await ctx.send_modal(TextModal(
            "Goodbye message", HINT, save, self.settings(ctx.guild)["goodbye_message"]))

    @admin("autorole", "Set the automatic join role")
    async def autorole(self, ctx, role: Option(discord.Role, "Role for every new member")):
        problem = role_problem(role)
        if not problem:
            self.settings(ctx.guild).change(autorole=role.id)
        await private(ctx, problem or f"New members will get {role.mention}.")

    @admin("autorole-remove", "Remove the automatic role")
    async def autorole_remove(self, ctx):
        had = self.settings(ctx.guild)["autorole"]
        self.settings(ctx.guild).change(autorole=None)
        await private(ctx, "New members won't get a role anymore." if had
                      else "There's no automatic role set.")
