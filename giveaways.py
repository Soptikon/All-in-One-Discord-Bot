"""Giveaways: button entry, pausing and a draw that survives a restart.

Status: active <-> paused, then ended or cancelled. A loop watches the end time in the database.
"""

import asyncio
import json
import random
import time
from collections import defaultdict

import discord
from discord import Option, OptionChoice

from common import admin, channel_problem, duration_text, given, parse_duration
from ui import button, clean, panel, ping, plural, private

MAX_TIME = 60 * 86400
BAD_TIME = "I don't understand that time. Try **30m**, **12h** or **1d 12h**, up to 60 days."
GONE = "I can't find that giveaway. Pick one from the list."


def mentions(user_ids):
    return ", ".join(f"<@{i}>" for i in user_ids)


def giveaway_panel(g, entries):
    status = g["status"]
    lines = [f"### Giveaway\n**Prize** {clean(g['prize'])}"]
    if status in ("active", "paused"):
        lines.append(f"**Winners** {g['winners']}")
    lines.append(f"**Entries** {entries}")
    if g["role_id"]:
        lines.append(f"**Required role** <@&{g['role_id']}>")
    if status == "active":
        lines.append(f"**Ends** <t:{g['ends_at']}:R>")
    elif status == "paused":
        lines.append(f"**Paused** {duration_text(g['remaining'])} left")
    elif status == "cancelled":
        lines.append("This giveaway was cancelled.")
    else:
        winners = json.loads(g["winner_ids"])
        lines.append(f"**{'Winner' if len(winners) == 1 else 'Winners'}** {mentions(winners)}"
                     if winners else "Nobody could win, because there were no valid entries.")
    buttons = [button("Join", f"giveaways:join:{g['id']}", discord.ButtonStyle.success,
                      disabled=status == "paused")] if status in ("active", "paused") else ()
    return panel("\n".join(lines), f"-# Hosted by <@{g['host_id']}>", buttons=buttons)


def jump_url(g):
    return f"https://discord.com/channels/{g['guild_id']}/{g['channel_id']}/{g['message_id']}"


def winners_panel(g, winners, title="Giveaway Ended"):
    text = (f"Congratulations {mentions(winners)}, you won **{clean(g['prize'])}**!"
            if winners else f"There were no valid entries for **{clean(g['prize'])}**.")
    return panel(f"### {title}\n{text}\n-# [See the giveaway]({jump_url(g)})")


class Giveaways(discord.Cog):
    def __init__(self, bot, db):
        self.bot, self.db = bot, db
        self.locks = defaultdict(asyncio.Lock)

    def get(self, giveaway_id, *statuses):
        """Giveaway by ID, only if it has one of the given statuses."""
        g = self.db.one("SELECT * FROM giveaways WHERE id = ? AND message_id IS NOT NULL", giveaway_id)
        return g if g and (not statuses or g["status"] in statuses) else None

    def find(self, guild, number, *statuses):
        """Like get, but by the number the team sees on its server."""
        row = self.db.one("SELECT id FROM giveaways WHERE guild_id = ? AND number = ?",
                          guild.id, int(number)) if number.isdecimal() else None
        return self.get(row["id"], *statuses) if row else None

    def guild(self, g):
        return self.bot.get_guild(g["guild_id"])

    def entries(self, giveaway_id):
        return [r["user_id"] for r in self.db.all(
            "SELECT user_id FROM entries WHERE giveaway_id = ?", giveaway_id)]

    def change(self, giveaway_id, **values):
        columns = ", ".join(f"{k} = ?" for k in values)
        self.db.run(f"UPDATE giveaways SET {columns} WHERE id = ?", *values.values(), giveaway_id)

    def view(self, g):
        return giveaway_panel(g, len(self.entries(g["id"])))

    def draw(self, g, count, excluded=()):
        """Draws only from people who are still on the server and have the required role."""
        valid, guild = [], self.guild(g)
        for user_id in self.entries(g["id"]):
            member = guild.get_member(user_id)
            if member and user_id not in excluded and self.allowed(g, member):
                valid.append(user_id)
        return random.SystemRandom().sample(valid, min(count, len(valid)))

    @staticmethod
    def allowed(g, member):
        return not g["role_id"] or any(r.id == g["role_id"] for r in member.roles)

    def message(self, g):
        channel = self.guild(g).get_channel(g["channel_id"])
        return channel.get_partial_message(g["message_id"]) if channel else None

    async def refresh(self, giveaway_id):
        """Updates the panel from the database. A deleted message is fine."""
        g = self.get(giveaway_id)
        message = self.message(g)
        if message:
            try:
                await message.edit(view=self.view(g), allowed_mentions=ping())
            except discord.HTTPException as e:
                print(f"ERROR giveaway panel {giveaway_id}: HTTP {e.status}: {e.text}", flush=True)

    async def announce(self, g, winners, title):
        channel = self.guild(g).get_channel(g["channel_id"])
        if channel:
            await channel.send(
                view=winners_panel(g, winners, title), allowed_mentions=ping(*winners))

    async def finish(self, giveaway_id):
        """Draws the winners, saves them and only then announces them. A second call does nothing."""
        async with self.locks[giveaway_id]:
            g = self.get(giveaway_id, "active", "paused")
            if not g:
                return False
            winners = json.dumps(self.draw(g, g["winners"]))
            self.change(giveaway_id, status="ended", winner_ids=winners, drawn_ids=winners,
                        ends_at=int(time.time()))
            print(f"Giveaway {giveaway_id} ended", flush=True)
            await self.publish(giveaway_id)
            return True

    async def publish(self, giveaway_id):
        g = self.get(giveaway_id)
        await self.refresh(giveaway_id)
        try:
            await self.announce(g, json.loads(g["winner_ids"]), "Giveaway Ended")
        except discord.HTTPException as e:
            print(f"ERROR giveaway announcement {giveaway_id}: HTTP {e.status}: {e.text}", flush=True)
            if e.status >= 500:  # Discord outage, the loop will try again
                return
        self.change(giveaway_id, announced=1)

    def online(self, g):
        """During a server outage the draw would find nobody. It is tried again next time."""
        guild = self.guild(g)
        return guild is not None and not guild.unavailable

    async def tick(self):
        for row in self.db.all("SELECT id, guild_id FROM giveaways WHERE status = 'active' "
                               "AND message_id IS NOT NULL AND ends_at <= ?", int(time.time())):
            if self.online(row):
                await self.finish(row["id"])
        # Winners saved right before a crash that were never announced.
        for row in self.db.all("SELECT id, guild_id FROM giveaways "
                               "WHERE status = 'ended' AND announced = 0"):
            if not self.online(row):
                continue
            async with self.locks[row["id"]]:
                if not self.get(row["id"])["announced"]:
                    await self.publish(row["id"])

    async def loop(self):
        while True:
            try:
                await self.tick()
            except Exception as e:
                print(f"ERROR giveaway loop: {type(e).__name__}: {e}", flush=True)
            await asyncio.sleep(5)

    async def on_button(self, interaction, action, giveaway_id):
        giveaway_id = int(giveaway_id)
        async with self.locks[giveaway_id]:
            g, user = self.get(giveaway_id, "active"), interaction.user
            if not g or g["guild_id"] != interaction.guild_id or g["ends_at"] <= time.time():
                await private(interaction, "This giveaway isn't running right now.")
                return
            joined = user.id in self.entries(g["id"])
            if action == "leave":
                self.db.run("DELETE FROM entries WHERE giveaway_id = ? AND user_id = ?", g["id"], user.id)
                await interaction.response.edit_message(view=panel("You left the giveaway."))
                await self.refresh(g["id"])
            elif joined:
                await private(interaction, "You're already in. Good luck!",
                              buttons=[button("Leave giveaway", f"giveaways:leave:{g['id']}")])
            elif not self.allowed(g, user):
                await private(interaction, f"You need <@&{g['role_id']}> to join this giveaway.")
            else:
                self.db.run("INSERT OR IGNORE INTO entries VALUES (?, ?)", g["id"], user.id)
                await interaction.response.edit_message(view=self.view(g), allowed_mentions=ping())
                await private(interaction, "You're in. Good luck!",
                              buttons=[button("Leave giveaway", f"giveaways:leave:{g['id']}")])

    def choices(self, ctx, *statuses):
        rows = self.db.all(
            f"SELECT number, prize FROM giveaways WHERE guild_id = ? AND message_id IS NOT NULL AND status IN "
            f"({', '.join('?' * len(statuses))}) ORDER BY id DESC", ctx.interaction.guild_id, *statuses)
        typed = ctx.value.casefold()
        return [OptionChoice(f"#{r['number']} {r['prize'][:80]}", str(r["number"])) for r in rows
                if typed in f"#{r['number']} {r['prize']}".casefold()][:25]

    async def running(self, ctx):
        return self.choices(ctx, "active", "paused")

    async def active(self, ctx):
        return self.choices(ctx, "active")

    async def paused(self, ctx):
        return self.choices(ctx, "paused")

    async def ended(self, ctx):
        return self.choices(ctx, "ended")

    @admin("gstart", "Start a giveaway")
    async def gstart(
            self, ctx, prize: Option(str, "What can people win", max_length=200),
            duration: Option(str, "How long, like 30m, 12h or 1d 12h", max_length=20),
            winners: Option(int, "Number of winners", min_value=1, max_value=20, default=1),
            channel: Option(discord.TextChannel, "Empty = this channel", default=None),
            required_role: Option(discord.Role, "Only members with this role can join", default=None)):
        seconds, channel = parse_duration(duration), channel or ctx.channel
        problem = (BAD_TIME if not seconds or seconds > MAX_TIME else channel_problem(channel))
        if problem:
            await private(ctx, problem)
            return
        await ctx.defer(ephemeral=True)
        giveaway_id = self.db.run(
            "INSERT INTO giveaways (guild_id, number, channel_id, host_id, prize, winners, role_id, ends_at) "
            "SELECT ?1, COALESCE(MAX(number), 0) + 1, ?2, ?3, ?4, ?5, ?6, ?7 "
            "FROM giveaways WHERE guild_id = ?1", ctx.guild.id, channel.id, ctx.author.id, prize, winners,
            required_role.id if required_role else None, int(time.time()) + seconds).lastrowid
        g = self.db.one("SELECT * FROM giveaways WHERE id = ?", giveaway_id)
        try:
            message = await channel.send(view=giveaway_panel(g, 0), allowed_mentions=ping())
        except discord.HTTPException:
            self.db.run("DELETE FROM giveaways WHERE id = ?", giveaway_id)
            raise
        self.change(giveaway_id, message_id=message.id)
        print(f"New giveaway: {giveaway_id}", flush=True)
        await private(ctx, f"Giveaway #{g['number']} is live: {message.jump_url}")

    @admin("gend", "End a giveaway")
    async def gend(self, ctx, giveaway: Option(str, "Which giveaway", autocomplete=running)):
        await ctx.defer(ephemeral=True)
        g = self.find(ctx.guild, giveaway, "active", "paused")
        done = await self.finish(g["id"]) if g else False
        await private(ctx, f"Giveaway #{g['number']} ended." if done else GONE)

    @admin("greroll", "Select a new giveaway winner")
    async def greroll(
            self, ctx, giveaway: Option(str, "Which giveaway", autocomplete=ended),
            replace: Option(discord.Member, "Winner to replace, empty = all of them", default=None)):
        await ctx.defer(ephemeral=True)
        g = self.find(ctx.guild, giveaway, "ended")
        if not g:
            await private(ctx, GONE)
            return
        async with self.locks[g["id"]]:
            g = self.get(g["id"])
            winners, drawn = json.loads(g["winner_ids"]), json.loads(g["drawn_ids"])
            if replace and replace.id not in winners:
                await private(ctx, f"{replace.mention} isn't a winner of this giveaway.")
                return
            # Anyone who has already won isn't drawn again.
            new = self.draw(g, 1 if replace else g["winners"], drawn)
            if not new:
                await private(ctx, "There's nobody else to pick from.")
                return
            kept = [w for w in winners if w != replace.id] if replace else []
            self.change(g["id"], winner_ids=json.dumps(kept + new), drawn_ids=json.dumps(drawn + new))
            await self.refresh(g["id"])
            await self.announce(g, new, "New Winner" if len(new) == 1 else "New Winners")
        await private(ctx, f"New {'winner' if len(new) == 1 else 'winners'}: {mentions(new)}")

    @admin("gcancel", "Cancel a giveaway")
    async def gcancel(self, ctx, giveaway: Option(str, "Which giveaway", autocomplete=running)):
        await self.update(ctx, giveaway, ("active", "paused"),
                          lambda g: {"status": "cancelled"}, "Giveaway #{} was cancelled. Nobody won.")

    @admin("gpause", "Pause a giveaway")
    async def gpause(self, ctx, giveaway: Option(str, "Which giveaway", autocomplete=active)):
        await self.update(
            ctx, giveaway, ("active",),
            lambda g: {"status": "paused", "remaining": max(60, g["ends_at"] - int(time.time()))},
            "Giveaway #{} is paused. Continue with /gresume.")

    @admin("gresume", "Resume a giveaway")
    async def gresume(self, ctx, giveaway: Option(str, "Which giveaway", autocomplete=paused)):
        await self.update(
            ctx, giveaway, ("paused",),
            lambda g: {"status": "active", "ends_at": int(time.time()) + g["remaining"], "remaining": None},
            "Giveaway #{} is running again.")

    @admin("gedit", "Edit an active giveaway")
    async def gedit(
            self, ctx, giveaway: Option(str, "Which giveaway", autocomplete=running),
            prize: Option(str, "New prize", max_length=200, default=None),
            winners: Option(int, "New number of winners", min_value=1, max_value=20, default=None),
            duration: Option(str, "New time left from now, like 12h", max_length=20, default=None)):
        seconds = parse_duration(duration) if duration else None
        if duration and (not seconds or seconds > MAX_TIME):
            await private(ctx, BAD_TIME)
            return
        changes = given(prize=prize, winners=winners)
        if not changes and not seconds:
            await private(ctx, "Pick at least one thing to change.")
            return

        def values(g):
            if not seconds:
                return changes
            return {**changes, **({"remaining": seconds} if g["status"] == "paused"
                                  else {"ends_at": int(time.time()) + seconds})}
        await self.update(ctx, giveaway, ("active", "paused"), values, "Giveaway #{} was updated.")

    async def update(self, ctx, giveaway, statuses, values, done):
        """Shared steps: find, change under the lock, update the panel, confirm."""
        await ctx.defer(ephemeral=True)
        g = self.find(ctx.guild, giveaway)
        if not g:
            await private(ctx, GONE)
            return
        async with self.locks[g["id"]]:
            g = self.get(g["id"], *statuses)
            if not g:
                await private(ctx, GONE)
                return
            self.change(g["id"], **values(g))
            await self.refresh(g["id"])
        await private(ctx, done.format(g["number"]))

    @admin("glist", "View active giveaways")
    async def glist(self, ctx):
        rows = self.db.all("SELECT * FROM giveaways WHERE guild_id = ? AND status IN ('active', 'paused') "
                           "AND message_id IS NOT NULL ORDER BY ends_at LIMIT 15", ctx.guild.id)
        lines = []
        for g in rows:
            when = f"ends <t:{g['ends_at']}:R>" if g["status"] == "active" else "paused"
            lines.append(f"**#{g['number']}** [{clean(g['prize'], 60)}]({jump_url(g)}) · {when}")
        await private(ctx, "### Active Giveaways\n" + ("\n".join(lines) or "None right now."))

    @admin("gstats", "View giveaway statistics")
    async def gstats(self, ctx):
        counts = {r["status"]: r["n"] for r in self.db.all(
            "SELECT status, COUNT(*) AS n FROM giveaways "
            "WHERE guild_id = ? AND message_id IS NOT NULL GROUP BY status", ctx.guild.id)}
        total = self.db.one("SELECT COUNT(*) AS n, COUNT(DISTINCT user_id) AS people FROM entries "
                            "WHERE giveaway_id IN (SELECT id FROM giveaways WHERE guild_id = ?)", ctx.guild.id)
        won = sum(len(json.loads(r["winner_ids"])) for r in self.db.all(
            "SELECT winner_ids FROM giveaways WHERE guild_id = ? AND status = 'ended'", ctx.guild.id))
        await private(ctx, (
            f"### Giveaway Statistics\n**Running** {counts.get('active', 0) + counts.get('paused', 0)}\n"
            f"**Ended** {counts.get('ended', 0)}\n**Cancelled** {counts.get('cancelled', 0)}\n"
            f"**Entries** {total['n']:,} from {plural(total['people'], 'member')}\n**Winners** {won:,}"))
