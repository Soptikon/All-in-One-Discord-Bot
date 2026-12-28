"""XP for messages, levels, leaderboard and level roles."""

import random
import time

import discord
from discord import Option

from common import admin, channel_problem, given, public, role_problem
from ui import button, clean, on_off, panel, ping, plural, private

DEFAULTS = {
    "enabled": False, "channel": None, "announce": True,
    "xp_min": 15, "xp_max": 25, "cooldown": 60,
    "ignored": [], "rewards": {}, "stack": True,
}
MAX_LEVEL = 500
PAGE = 10


def total_xp(level):
    """Total XP needed for the given level."""
    return sum(5 * n * n + 50 * n + 100 for n in range(level))


def progress(xp):
    """(level, XP in this level, XP needed for the next one)."""
    level = 0
    while xp >= (need := 5 * level * level + 50 * level + 100):
        xp -= need
        level += 1
    return level, xp, need


def rank_panel(name, avatar, xp, rank):
    level, into, need = progress(xp)
    filled = into * 10 // need
    return panel(
        f"### {clean(name)}\n**Level** {level}\n**Rank** {f'#{rank}' if rank else 'None yet'}\n"
        f"**XP** {into:,} of {need:,}\n{'▰' * filled}{'▱' * (10 - filled)}", thumbnail=avatar)


def leaderboard_panel(standings, page, user_id):
    pages = max(1, (len(standings) + PAGE - 1) // PAGE)
    page = min(max(page, 0), pages - 1)
    start = page * PAGE
    lines = [f"**{i}.** <@{uid}> · Level {progress(xp)[0]} · {xp:,} XP"
             for i, (uid, xp) in enumerate(standings[start:start + PAGE], start + 1)]
    mine = next((i for i, (uid, _) in enumerate(standings, 1) if uid == user_id), None)
    footer = f"-# Page {page + 1} of {pages}" + (f" · You're #{mine}" if mine else "")
    buttons = [button("Previous", f"levels:page:{page - 1}", disabled=page == 0),
               button("Next", f"levels:page:{page + 1}", disabled=page == pages - 1)]
    return panel("### Leaderboard\n" + ("\n".join(lines) or "Nobody has any XP yet."), footer,
                 buttons=buttons if pages > 1 else ())


class Levels(discord.Cog):
    def __init__(self, bot, db):
        self.bot, self.db = bot, db
        self.last_xp = {}  # (server, member) -> when they last got XP

    def settings(self, guild):
        return self.db.settings(guild.id, "levels", DEFAULTS)

    def forget(self):
        """Frees memory of people whose cooldown ended long ago."""
        now = time.monotonic()
        self.last_xp = {k: t for k, t in self.last_xp.items() if now - t < 3600}

    def xp(self, member):
        row = self.db.one("SELECT xp FROM levels WHERE guild_id = ? AND user_id = ?",
                          member.guild.id, member.id)
        return row["xp"] if row else 0

    def set_xp(self, member, xp):
        self.db.run("INSERT OR REPLACE INTO levels VALUES (?, ?, ?)", member.guild.id, member.id, xp)

    def standings(self, guild):
        """[(ID, XP)] of people on the server, best first."""
        rows = self.db.all("SELECT user_id, xp FROM levels WHERE guild_id = ? AND xp > 0 "
                           "ORDER BY xp DESC, user_id", guild.id)
        return [(r["user_id"], r["xp"]) for r in rows if guild.get_member(r["user_id"])]

    async def on_message(self, message):
        s, channel, member = self.settings(message.guild), message.channel, message.author
        if not s["enabled"] or channel.type == discord.ChannelType.private_thread:
            return
        if {channel.id, getattr(channel, "parent_id", None)} & set(s["ignored"]):
            return
        now, key = time.monotonic(), (member.guild.id, member.id)
        if now - self.last_xp.get(key, -s["cooldown"]) < s["cooldown"]:
            return
        self.last_xp[key] = now
        before = self.xp(member)
        after = before + random.randint(s["xp_min"], s["xp_max"])
        self.set_xp(member, after)
        level = progress(after)[0]
        if level > progress(before)[0]:
            await self.level_up(member, level, channel)

    async def level_up(self, member, level, channel):
        await self.sync_roles(member, level)
        if not self.settings(member.guild)["announce"]:
            return
        channel = member.guild.get_channel(self.settings(member.guild)["channel"] or 0) or channel
        text = f"### Level Up\n{member.mention} reached **level {level}**."
        reward = self.settings(member.guild)["rewards"].get(str(level))
        if reward:
            text += f"\n**New role** <@&{reward}>"
        try:
            await channel.send(view=panel(text), allowed_mentions=ping())
        except discord.HTTPException as e:
            print(f"ERROR level announcement: HTTP {e.status}: {e.text}", flush=True)

    async def sync_roles(self, member, level):
        """Syncs level roles: adds the earned ones, removes the others."""
        if not isinstance(member, discord.Member):  # the person has left the server
            return
        rewards = sorted((int(lvl), role) for lvl, role in self.settings(member.guild)["rewards"].items())
        earned = [role for lvl, role in rewards if lvl <= level]
        if not self.settings(member.guild)["stack"]:
            earned = earned[-1:]
        has = {r.id for r in member.roles}
        add = [discord.Object(r) for r in dict.fromkeys(earned) if r not in has]
        remove = [discord.Object(r) for r in {r for _, r in rewards} - set(earned) if r in has]
        try:
            if add:
                await member.add_roles(*add, reason="Level reward")
            if remove:
                await member.remove_roles(*remove, reason="Level reward")
        except discord.HTTPException as e:
            print(f"ERROR level role: HTTP {e.status}: {e.text}", flush=True)

    async def sync_everyone(self, guild):
        for user_id, xp in self.standings(guild):
            await self.sync_roles(guild.get_member(user_id), progress(xp)[0])

    @public("rank", "View your level and XP")
    async def rank(self, ctx, member: Option(discord.Member, "Whose rank to show", default=None)):
        member = member or ctx.author
        if member.bot:
            await private(ctx, "Bots don't collect XP.")
            return
        ids = [uid for uid, _ in self.standings(ctx.guild)]
        place = ids.index(member.id) + 1 if member.id in ids else None
        await ctx.respond(view=rank_panel(
            member.display_name, member.display_avatar.url, self.xp(member), place),
            allowed_mentions=ping())

    @public("leaderboard", "View the server's top members")
    async def leaderboard(self, ctx):
        await ctx.respond(view=leaderboard_panel(self.standings(ctx.guild), 0, ctx.author.id),
                          ephemeral=True, allowed_mentions=ping())

    async def on_button(self, interaction, action, page):
        await interaction.response.edit_message(
            view=leaderboard_panel(self.standings(interaction.guild), int(page), interaction.user.id),
            allowed_mentions=ping())

    def overview(self, guild):
        s = self.settings(guild)
        where = f"<#{s['channel']}>" if s["channel"] else "The channel where the member is chatting"
        return (f"### Levels\n**Status** {on_off(s['enabled'])}\n"
                f"**Announcements** {where if s['announce'] else 'Off'}\n"
                f"**XP per message** {s['xp_min']} to {s['xp_max']}, once per {s['cooldown']} seconds\n"
                f"**Ignored channels** {', '.join(f'<#{c}>' for c in s['ignored']) or 'None'}")

    def rewards_text(self, guild):
        rewards = sorted(self.settings(guild)["rewards"].items(), key=lambda r: int(r[0]))
        lines = [f"**Level {level}** <@&{role}>" for level, role in rewards]
        return ("### Level Rewards\n" + ("\n".join(lines) or "None yet. Add one with /level-reward-add.")
                + "\n-# Members keep "
                + ("all earned roles." if self.settings(guild)["stack"] else "only the highest role."))

    @admin("level-setup", "Configure the leveling system")
    async def level_setup(
            self, ctx,
            channel: Option(
                discord.TextChannel, "Where to announce new levels, empty = same channel", default=None),
            announce: Option(bool, "Announce new levels", default=True)):
        problem = channel_problem(channel) if channel else None
        if not problem:
            self.settings(ctx.guild).change(
                enabled=True, announce=announce, channel=channel.id if channel else None)
        await private(ctx, problem or self.overview(ctx.guild))

    @admin("level-toggle", "Enable or disable leveling")
    async def level_toggle(self, ctx, enabled: Option(bool, "Give XP for messages")):
        self.settings(ctx.guild).change(enabled=enabled)
        await private(ctx, f"**Leveling** {on_off(enabled)}"
                      + ("" if enabled else "\n-# Everyone keeps their XP."))

    @admin("level-rewards", "Configure level-up rewards")
    async def level_rewards(self, ctx, keep_all: Option(
            bool, "Keep all earned roles, or only the highest one", default=None)):
        await ctx.defer(ephemeral=True)
        if keep_all is not None and keep_all != self.settings(ctx.guild)["stack"]:
            self.settings(ctx.guild).change(stack=keep_all)
            await self.sync_everyone(ctx.guild)
        await private(ctx, self.rewards_text(ctx.guild))

    @admin("level-reward-add", "Add a level reward")
    async def level_reward_add(
            self, ctx, level: Option(int, "Level to reach", min_value=1, max_value=MAX_LEVEL),
            role: Option(discord.Role, "Role to give")):
        rewards = self.settings(ctx.guild)["rewards"]
        problem = role_problem(role)
        if not problem and str(level) not in rewards and len(rewards) >= 25:
            problem = "You can have up to 25 rewards. Remove one first."
        if problem:
            await private(ctx, problem)
            return
        await ctx.defer(ephemeral=True)
        self.settings(ctx.guild).change(rewards={**rewards, str(level): role.id})
        await self.sync_everyone(ctx.guild)
        await private(ctx, self.rewards_text(ctx.guild))

    @admin("level-reward-remove", "Remove a level reward")
    async def level_reward_remove(
            self, ctx, level: Option(int, "Level of the reward", min_value=1, max_value=MAX_LEVEL)):
        rewards = dict(self.settings(ctx.guild)["rewards"])
        if rewards.pop(str(level), None) is None:
            await private(ctx, f"There's no reward for level {level}.")
            return
        self.settings(ctx.guild).change(rewards=rewards)
        await private(ctx, self.rewards_text(ctx.guild), "-# Members who already have the role keep it.")

    @admin("level-xp", "Configure XP rewards")
    async def level_xp(
            self, ctx,
            minimum: Option(int, "Lowest XP per message", min_value=1, max_value=1000, default=None),
            maximum: Option(int, "Highest XP per message", min_value=1, max_value=1000, default=None),
            cooldown: Option(
                int, "Seconds between rewarded messages", min_value=0, max_value=3600, default=None)):
        new = {**self.settings(ctx.guild), **given(xp_min=minimum, xp_max=maximum, cooldown=cooldown)}
        if new["xp_min"] > new["xp_max"]:
            await private(ctx, f"The minimum ({new['xp_min']}) can't be higher than "
                               f"the maximum ({new['xp_max']}).")
            return
        self.settings(ctx.guild).change(**{k: new[k] for k in ("xp_min", "xp_max", "cooldown")})
        await private(ctx, self.overview(ctx.guild))

    @admin("level-reset", "Reset a member's level")
    async def level_reset(self, ctx, member: Option(discord.Member, "Whose level to reset")):
        await self.change_level(ctx, member, 0)

    @admin("level-set", "Set a member's level")
    async def level_set(
            self, ctx, member: Option(discord.Member, "Whose level to set"),
            level: Option(int, "New level", min_value=0, max_value=MAX_LEVEL)):
        await self.change_level(ctx, member, level)

    async def change_level(self, ctx, member, level):
        if member.bot:
            await private(ctx, "Bots don't collect XP.")
            return
        await ctx.defer(ephemeral=True)
        old = self.xp(member)
        self.set_xp(member, total_xp(level))
        await self.sync_roles(member, level)
        print(f"Level {member.id} on {ctx.guild.id}: {old} -> {total_xp(level)} XP, "
              f"changed by {ctx.author.id}", flush=True)
        await private(ctx, f"{member.mention} is now **level {level}**.\n"
                           f"-# Before: level {progress(old)[0]}, {old:,} XP.")

    @admin("level-ignore", "Ignore a channel for XP")
    async def level_ignore(self, ctx, channel: Option(
            discord.TextChannel, "Channel to ignore, or to count again")):
        ignored = list(self.settings(ctx.guild)["ignored"])
        if channel.id in ignored:
            ignored.remove(channel.id)
            text = f"Messages in {channel.mention} give XP again."
        else:
            ignored.append(channel.id)
            text = (f"Messages in {channel.mention} don't give XP anymore.\n"
                    f"-# {plural(len(ignored), 'ignored channel')}. Run this again to undo it.")
        self.settings(ctx.guild).change(ignored=ignored)
        await private(ctx, text)
