"""Server security: links, spam, mentions, bad words, raids, unknown bots and channel lockdown.

The team (Manage Messages), the owner and /whitelist exceptions aren't checked.
Warning and spam counters are kept only in memory, a restart resets them.
"""

import asyncio
import json
import re
import time
import unicodedata
from collections import defaultdict, deque
from datetime import timedelta
from urllib.parse import urlsplit

import discord
from discord import Option, OptionChoice

from common import admin, channel_problem, given, guild_missing
from ui import clean, on_off, panel, ping, plural, private

DEFAULTS = {
    "enabled": False, "punishment": "timeout", "timeout_minutes": 10, "strikes": 3,
    "log_channel": None,
    "antilink": "off",
    "antispam": True, "spam_messages": 6, "spam_seconds": 5,
    "antimention": True, "mention_limit": 5,
    "badwords": True, "words": [],
    "antiraid": True, "raid_joins": 8, "raid_seconds": 10,
    "antibot": True,
    # GIFs from Discord's picker and message links are technically links too.
    "links": ["discord.com", "discordapp.com", "discordapp.net", "tenor.com", "giphy.com", "klipy.com"],
    "users": [], "channels": [],
}
RAID_MODE = 600
STRIKE_WINDOW = 3600
LINK_NAMES = {"off": "Off", "invites": "Invites only", "all": "All links"}
PUNISHMENTS = {"delete": "Delete only", "timeout": "Timeout", "kick": "Kick"}

URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>)\]]+", re.I)
INVITE_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord(?:app)?\.com/invite|dsc\.gg)/[\w-]+", re.I)
# What a lockdown denies to @everyone. Ticket threads in locked channels go silent too.
LOCKED = ("send_messages", "send_messages_in_threads", "create_public_threads")


def split_link(link):
    """'https://www.Example.com/a?b' -> ('example.com', 'example.com/a')."""
    try:
        parts = urlsplit(link if "://" in link else f"https://{link}")
        host = (parts.hostname or "").lower().removeprefix("www.").rstrip(".")
    except ValueError:
        return "", ""
    return host, (host + parts.path).rstrip("/")


def link_allowed(link, allowed, invite=False):
    """An exception without a path covers the whole domain, with a path only that path. Invites need a path."""
    host, full = split_link(link)
    for entry in allowed:
        if "/" in entry:
            if full == entry or full.startswith(entry + "/"):
                return True
        elif not invite and (host == entry or host.endswith("." + entry)):
            return True
    return False


def bad_link(text, mode, allowed):
    if mode == "off":
        return False
    if any(not link_allowed(i, allowed, invite=True) for i in INVITE_RE.findall(text)):
        return True
    return mode == "all" and any(
        not link_allowed(u, allowed) for u in URL_RE.findall(INVITE_RE.sub("", text)))


def simplify(text):
    """Lowercase without diacritics, so an accent can't bypass the filter."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def has_bad_word(text, words):
    if not words:
        return False
    pattern = "|".join(re.escape(simplify(w)) for w in words)
    return re.search(rf"(?<!\w)(?:{pattern})(?!\w)", simplify(text)) is not None


def message_text(message):
    """Message text including forwarded messages, otherwise a link would get through with Forward."""
    parts = [message.content or ""]
    parts += [s.message.content or "" for s in message.snapshots or []]
    return "\n".join(parts)


def log_panel(title, **fields):
    lines = [f"**{name.replace('_', ' ').capitalize()}** {value}" for name, value in fields.items()]
    return panel(f"### {title}\n" + "\n".join(lines))


def status_text(s):
    protections = "\n".join(f"**{name}** {value}" for name, value in describe(s).items())
    logs = f"<#{s['log_channel']}>" if s["log_channel"] else "Not set"
    return (
        f"### Security\n**Status** {on_off(s['enabled'])}\n**Logs** {logs}\n"
        f"**Punishment** {punishment_text(s)}", protections,
        f"-# Whitelisted: {plural(len(s['links']), 'link')}, {plural(len(s['users']), 'member')}, "
        f"{plural(len(s['channels']), 'channel')}.")


def punishment_text(s):
    if s["punishment"] == "delete":
        return "Delete the message only"
    action = (f"Timeout for {plural(s['timeout_minutes'], 'minute')}"
              if s["punishment"] == "timeout" else "Kick")
    return f"{action} after {plural(s['strikes'], 'warning')}, right away for spam and mass mentions"


def describe(s):
    def show(key, detail):
        return f"On · {detail}" if s[key] else "Off"
    return {
        "Anti-link": LINK_NAMES[s["antilink"]],
        "Anti-spam": show("antispam", f"{s['spam_messages']} messages in {plural(s['spam_seconds'], 'second')}"),
        "Anti-mention": show("antimention", f"up to {plural(s['mention_limit'], 'mention')} per message"),
        "Bad words": show("badwords", plural(len(s["words"]), "word")),
        "Anti-raid": show("antiraid", f"{s['raid_joins']} joins in {plural(s['raid_seconds'], 'second')}"),
        "Anti-bot": show("antibot", "only the owner and whitelisted members can add bots"),
    }


class Security(discord.Cog):
    def __init__(self, bot, db):
        self.bot, self.db = bot, db
        # The key is (server, member), for raids and lockdown only the server.
        self.recent = defaultdict(deque)   # recent messages: (time, channel, ID)
        self.warned = defaultdict(list)    # warning times
        self.noticed = {}                  # when the bot last posted a notice in the channel
        self.joins = defaultdict(deque)
        self.raid_until = defaultdict(float)
        self.removed = set()               # members kicked by the bot get no goodbye message
        self.locks = defaultdict(asyncio.Lock)

    def settings(self, guild):
        return self.db.settings(guild.id, "security", DEFAULTS)

    def forget(self):
        """Frees memory of people with nothing active anymore."""
        now = time.monotonic()
        for key in [k for k, v in self.recent.items() if not v or now - v[-1][0] > 60]:
            del self.recent[key]
        for key in [k for k, v in self.warned.items() if not v or now - v[-1] > STRIKE_WINDOW]:
            del self.warned[key]
        self.noticed = {k: t for k, t in self.noticed.items() if now - t < 60}

    async def log(self, guild, view):
        channel = guild.get_channel(self.settings(guild)["log_channel"] or 0)
        if channel:
            try:
                await channel.send(view=view, allowed_mentions=ping())
            except discord.HTTPException as e:
                print(f"ERROR security log: HTTP {e.status}: {e.text}", flush=True)

    def trusted(self, member, channel):
        ids = {channel.id, getattr(channel, "parent_id", None)}
        s = self.settings(channel.guild)
        return (member.id == channel.guild.owner_id or member.id in s["users"]
                or bool(ids & set(s["channels"]))
                or isinstance(member, discord.Member) and member.guild_permissions.manage_messages)

    async def check(self, message, edited=False):
        """True when the message broke the rules and the bot removed it."""
        s = self.settings(message.guild)
        if not s["enabled"] or self.trusted(message.author, message.channel):
            return False
        text = message_text(message)
        spam = [] if edited else self.spam(message)
        if spam:
            await self.punish(message, spam, "Spam", "please slow down", severe=True)
        elif s["antimention"] and self.mentions(message) > s["mention_limit"]:
            await self.punish(message, [message], "Mass mention", "that's too many mentions", severe=True)
        elif bad_link(text, s["antilink"], s["links"]):
            await self.punish(message, [message], "Link", "links aren't allowed here"
                              if s["antilink"] == "all" else "invites aren't allowed here")
        elif s["badwords"] and has_bad_word(text, s["words"]):
            await self.punish(message, [message], "Bad word", "that word isn't allowed here")
        else:
            return False
        return True

    def spam(self, message):
        """Messages to remove when a member sent too many in a short time."""
        s = self.settings(message.guild)
        if not s["antispam"]:
            return []
        key, now = (message.guild.id, message.author.id), time.monotonic()
        recent = self.recent[key]
        recent.append((now, message.channel, message.id))
        while now - recent[0][0] > s["spam_seconds"]:
            recent.popleft()
        if len(recent) < s["spam_messages"]:
            return []
        del self.recent[key]
        return [channel.get_partial_message(message_id) for _, channel, message_id in recent]

    @staticmethod
    def mentions(message):
        return len(set(message.raw_mentions)) + len(set(message.raw_role_mentions))

    async def punish(self, message, messages, reason, notice, severe=False):
        s, member, now = self.settings(message.guild), message.author, time.monotonic()
        key = message.guild.id, member.id
        await self.delete(messages)
        warnings = [t for t in self.warned[key] if now - t < STRIKE_WINDOW] + [now]
        self.warned[key] = warnings
        if s["punishment"] != "delete" and (severe or len(warnings) >= s["strikes"]):
            del self.warned[key]
            action = await self.apply(member, reason)
        elif s["punishment"] == "delete":
            action = "Message deleted"
        else:
            action = f"Warning {len(warnings)} of {s['strikes']}"
        # One notice per 10 seconds, so the bot doesn't spam during spam.
        if now - self.noticed.get(key, -10) >= 10:
            self.noticed[key] = now
            try:
                await message.channel.send(
                    view=panel(f"{member.mention}, {notice}. {action}."),
                    allowed_mentions=ping(member.id), delete_after=10)
            except discord.HTTPException:  # the channel can't be written to, the log below is enough
                pass
        content = clean(message_text(message), 300)
        await self.log(message.guild, log_panel(
            "Message Removed" if len(messages) == 1 else f"{len(messages)} Messages Removed",
            member=f"{member.mention} ({member.id})", channel=message.channel.mention,
            reason=reason, action=action, message=f"||{content}||" if content else "No text"))

    async def delete(self, messages):
        channels = defaultdict(list)
        for m in messages:
            channels[m.channel].append(m)
        for channel, group in channels.items():
            try:
                if len(group) == 1:
                    await group[0].delete()
                else:
                    await channel.delete_messages(group, reason="Security: spam")
            except discord.NotFound:
                pass
            except discord.HTTPException as e:
                print(f"ERROR deleting messages: HTTP {e.status}: {e.text}", flush=True)

    async def apply(self, member, reason):
        """Applies the punishment and returns its description."""
        if not isinstance(member, discord.Member):  # has left the server in the meantime
            return "Message deleted"
        s = self.settings(member.guild)
        try:
            if s["punishment"] == "kick":
                await self.kick(member, f"Security: {reason}")
                return "Kicked"
            await member.timeout_for(
                timedelta(minutes=s["timeout_minutes"]), reason=f"Security: {reason}")
            return f"Timed out for {plural(s['timeout_minutes'], 'minute')}"
        except discord.HTTPException:  # has a higher role than the bot, or a permission is missing
            return "Message deleted"

    async def kick(self, member, reason):
        self.removed.add((member.guild.id, member.id))
        try:
            await member.kick(reason=reason)
        except discord.HTTPException:
            self.removed.discard((member.guild.id, member.id))
            raise

    async def on_join(self, member):
        """True when no welcome should follow."""
        s = self.settings(member.guild)
        if member.bot:
            if s["enabled"] and s["antibot"]:
                await self.check_bot(member)
            return True
        if not s["enabled"] or not s["antiraid"] or member.id in s["users"]:
            return False
        now, guild_id = time.monotonic(), member.guild.id
        joins = self.joins[guild_id]
        joins.append(now)
        while now - joins[0] > s["raid_seconds"]:
            joins.popleft()
        if now >= self.raid_until[guild_id] and len(joins) >= s["raid_joins"]:
            self.raid_until[guild_id] = now + RAID_MODE
            print(f"Raid on {guild_id}: protection turned on", flush=True)
            await self.log(member.guild, panel(
                f"### Raid Detected\n{len(joins)} members joined within "
                f"{plural(s['raid_seconds'], 'second')}. New members will be kicked for the next "
                "10 minutes.\n-# Check who joined just before this message. "
                "To stop it early, turn anti-raid off with /antiraid."))
        if now >= self.raid_until[guild_id]:
            return False
        try:
            await self.kick(member, "Security: raid")
        except discord.HTTPException as e:
            print(f"ERROR raid kick: HTTP {e.status}: {e.text}", flush=True)
        return True

    async def check_bot(self, member):
        adder = None
        try:
            for _ in range(3):  # the audit log entry is sometimes late
                async for entry in member.guild.audit_logs(
                        limit=5, action=discord.AuditLogAction.bot_add):
                    if entry.target and entry.target.id == member.id:
                        adder = entry.user
                if adder:
                    break
                await asyncio.sleep(1)
        except discord.HTTPException as e:
            print(f"ERROR audit log: HTTP {e.status}: {e.text}", flush=True)
        if adder and (adder.id == member.guild.owner_id or adder.id in self.settings(member.guild)["users"]):
            return
        action = "Not kicked, because I couldn't find out who added it"
        if adder:
            try:
                await self.kick(member, "Security: unauthorized bot")
                action = "Kicked"
            except discord.HTTPException:
                action = "I couldn't kick it. Please check my role and permissions"
        await self.log(member.guild, log_panel(
            "Bot Added", bot=f"{member.mention} ({member.id})",
            added_by=adder.mention if adder else "Unknown", action=action))

    async def lock_channel(self, channel):
        """Saves the original permissions, then blocks writing. The bot goes first so it doesn't lock itself out."""
        guild, mine = channel.guild, channel.permissions_for(channel.guild.me)
        steps = [("bot", guild.me, {"send_messages": True}),
                 ("everyone", guild.default_role, {p: False for p in LOCKED if getattr(mine, p)})]
        previous = {name: {p: getattr(channel.overwrites_for(target), p) for p in bits}
                    for name, target, bits in steps}
        self.db.run("INSERT OR IGNORE INTO lockdown VALUES (?, ?, ?)",
                    channel.id, guild.id, json.dumps(previous))
        try:
            for _, target, bits in steps:
                await self.set_bits(channel, target, bits, "Lockdown")
        except discord.HTTPException:
            await self.unlock_channel(channel)
            raise

    async def unlock_channel(self, channel):
        row = self.db.one("SELECT previous FROM lockdown WHERE channel_id = ?", channel.id)
        previous, guild = json.loads(row["previous"]), channel.guild
        await self.set_bits(channel, guild.default_role, previous["everyone"], "Lockdown ended")
        await self.set_bits(channel, guild.me, previous["bot"], "Lockdown ended")
        self.db.run("DELETE FROM lockdown WHERE channel_id = ?", channel.id)

    @staticmethod
    async def set_bits(channel, target, bits, reason):
        overwrite = channel.overwrites_for(target)
        if all(getattr(overwrite, p) is value for p, value in bits.items()):
            return
        overwrite.update(**bits)
        await channel.set_permissions(
            target, overwrite=None if overwrite.is_empty() else overwrite, reason=reason)

    @admin("lockdown", "Lock down server channels")
    async def lockdown(self, ctx):
        await ctx.defer(ephemeral=True)
        async with self.locks[ctx.guild.id]:
            locked, failed = 0, []
            for channel in ctx.guild.channels:
                everyone = channel.permissions_for(ctx.guild.default_role)
                if (isinstance(channel, discord.CategoryChannel)
                        or not everyone.view_channel or not everyone.send_messages):
                    continue
                try:
                    await self.lock_channel(channel)
                    locked += 1
                except discord.HTTPException:
                    failed.append(channel.mention)
        if not locked and not failed:
            await private(ctx, "There's nothing to lock. Members can't write in any channel.")
            return
        text = f"### Lockdown\nMembers can't write in {plural(locked, 'channel')}."
        if failed:
            text += f"\n**Not locked** {', '.join(failed[:20])}. Check my permissions there."
        await private(ctx, text, "-# End it with /unlockdown. Roles that are allowed to write "
                                 "in a channel can still write there.")
        await self.log(ctx.guild, log_panel("Lockdown Started", by=ctx.author.mention, channels=locked))

    @admin("unlockdown", "End server lockdown")
    async def unlockdown(self, ctx):
        await ctx.defer(ephemeral=True)
        async with self.locks[ctx.guild.id]:
            unlocked, failed = 0, []
            for row in self.db.all("SELECT channel_id FROM lockdown WHERE guild_id = ?", ctx.guild.id):
                channel = ctx.guild.get_channel(row["channel_id"])
                if channel is None:  # someone deleted the channel in the meantime
                    self.db.run("DELETE FROM lockdown WHERE channel_id = ?", row["channel_id"])
                    continue
                try:
                    await self.unlock_channel(channel)
                    unlocked += 1
                except discord.HTTPException:
                    failed.append(channel.mention)
        if not unlocked and not failed:
            await private(ctx, "There's no lockdown to end.")
            return
        text = f"### Lockdown Ended\n{plural(unlocked, 'channel')} unlocked."
        if failed:
            text += f"\n**Still locked** {', '.join(failed[:20])}. Check my permissions, then try again."
        await private(ctx, text)
        await self.log(ctx.guild, log_panel("Lockdown Ended", by=ctx.author.mention, channels=unlocked))

    async def configure(self, ctx, name, **values):
        """Saves the given options and shows the result. Without options it only shows the current state."""
        changes = given(**values)
        if changes:
            self.settings(ctx.guild).change(**changes)
        text = f"**{name}** {describe(self.settings(ctx.guild))[name]}"
        if not self.settings(ctx.guild)["enabled"]:
            text += "\n-# Security is off. Turn it on with /security-toggle."
        await private(ctx, text)

    @admin("security-setup", "Configure security settings")
    async def security_setup(
            self, ctx,
            punishment: Option(str, "What happens after too many warnings", default=None, choices=[
                OptionChoice(name, value) for value, name in PUNISHMENTS.items()]),
            timeout_minutes: Option(int, "Length of a timeout", min_value=1, max_value=40320, default=None),
            warnings: Option(int, "Warnings before the punishment", min_value=1, max_value=10, default=None)):
        self.settings(ctx.guild).change(enabled=True, **given(
            punishment=punishment, timeout_minutes=timeout_minutes, strikes=warnings))
        await private(ctx, *status_text(self.settings(ctx.guild)), *self.missing(ctx.guild))

    @staticmethod
    def missing(guild):
        """A note when the bot lacks a permission that security needs."""
        names = guild_missing(guild, "manage_messages", "moderate_members", "kick_members",
                              "manage_roles", "view_audit_log")
        return [f"**Missing permissions** {names}\nSome protections won't work without them."] if names else []

    @admin("security-status", "View security configuration")
    async def security_status(self, ctx):
        await private(ctx, *status_text(self.settings(ctx.guild)), *self.missing(ctx.guild))

    @admin("security-toggle", "Enable or disable security")
    async def security_toggle(self, ctx, enabled: Option(bool, "Protect the server")):
        self.settings(ctx.guild).change(enabled=enabled)
        await private(ctx, f"**Security** {on_off(enabled)}")

    @admin("security-logs", "Configure security logs")
    async def security_logs(self, ctx, channel: Option(
            discord.TextChannel, "Leave empty to turn logs off", default=None)):
        problem = channel_problem(channel) if channel else None
        if not problem:
            self.settings(ctx.guild).change(log_channel=channel.id if channel else None)
        await private(ctx, problem or f"**Security logs** {channel.mention if channel else 'Off'}")

    @admin("antilink", "Configure anti-link protection")
    async def antilink(self, ctx, mode: Option(str, "Which links to remove", default=None, choices=[
            OptionChoice(name, value) for value, name in LINK_NAMES.items()])):
        await self.configure(ctx, "Anti-link", antilink=mode)

    @admin("antispam", "Configure anti-spam protection")
    async def antispam(
            self, ctx, enabled: Option(bool, "Turn it on or off", default=None),
            messages: Option(int, "How many messages", min_value=3, max_value=30, default=None),
            seconds: Option(int, "Within how many seconds", min_value=2, max_value=60, default=None)):
        await self.configure(ctx, "Anti-spam", antispam=enabled,
                             spam_messages=messages, spam_seconds=seconds)

    @admin("antiraid", "Enable or configure anti-raid")
    async def antiraid(
            self, ctx, enabled: Option(bool, "Turn it on or off", default=None),
            joins: Option(int, "How many members", min_value=3, max_value=100, default=None),
            seconds: Option(int, "Join within how many seconds", min_value=2, max_value=300, default=None)):
        if enabled is False:
            self.raid_until[ctx.guild.id] = 0
            self.joins[ctx.guild.id].clear()
        await self.configure(ctx, "Anti-raid", antiraid=enabled,
                             raid_joins=joins, raid_seconds=seconds)

    @admin("antibot", "Prevent unauthorized bot additions")
    async def antibot(self, ctx, enabled: Option(bool, "Turn it on or off", default=None)):
        await self.configure(ctx, "Anti-bot", antibot=enabled)

    @admin("antimention", "Configure mass-mention protection")
    async def antimention(
            self, ctx, enabled: Option(bool, "Turn it on or off", default=None),
            limit: Option(int, "Most mentions in one message", min_value=1, max_value=50, default=None)):
        await self.configure(ctx, "Anti-mention", antimention=enabled, mention_limit=limit)

    @admin("badwords", "Configure bad-word filtering")
    async def badwords(self, ctx, enabled: Option(bool, "Turn it on or off", default=None)):
        if enabled is not None:
            self.settings(ctx.guild).change(badwords=enabled)
        words = ", ".join(clean(w) for w in self.settings(ctx.guild)["words"])[:3000]
        await private(ctx, f"### Bad Words\n**Status** {on_off(self.settings(ctx.guild)['badwords'])}\n**Words** "
                      + (f"||{words}||" if words else "None yet. Add one with /badwords-add."))

    @admin("badwords-add", "Add a filtered word")
    async def badwords_add(self, ctx, word: Option(str, "Word or phrase", max_length=50)):
        word, words = " ".join(word.split()).casefold(), self.settings(ctx.guild)["words"]
        if not word or word in words:
            await private(ctx, "That word is already filtered." if word else "Please type a word.")
            return
        if len(words) >= 200:
            await private(ctx, "The list is full (200 words). Remove one first.")
            return
        self.settings(ctx.guild).change(words=[*words, word])
        await private(ctx, f"||{clean(word)}|| is now filtered.")

    async def suggest_words(self, ctx):
        typed = ctx.value.casefold()
        return [w for w in self.settings(ctx.interaction.guild)["words"] if typed in w][:25]

    @admin("badwords-remove", "Remove a filtered word")
    async def badwords_remove(self, ctx, word: Option(
            str, "Word or phrase", max_length=50, autocomplete=suggest_words)):
        word = " ".join(word.split()).casefold()
        if word not in self.settings(ctx.guild)["words"]:
            await private(ctx, "That word isn't on the list.")
            return
        self.settings(ctx.guild).change(words=[w for w in self.settings(ctx.guild)["words"] if w != word])
        await private(ctx, f"||{clean(word)}|| isn't filtered anymore.")

    @admin("whitelist", "Whitelist trusted links or users")
    async def whitelist(
            self, ctx,
            link: Option(str, "Domain or link, like youtube.com", max_length=100, default=None),
            member: Option(discord.Member, "Member to trust", default=None),
            channel: Option(discord.TextChannel, "Channel without security checks", default=None),
            remove: Option(bool, "Remove from the whitelist instead", default=False)):
        s, changes = self.settings(ctx.guild), {}
        if link:
            entry = split_link(link.strip())[1]
            if "." not in entry:
                await private(ctx, "That doesn't look like a link. Try something like **youtube.com**.")
                return
            changes["links"] = entry
        if member:
            changes["users"] = member.id
        if channel:
            changes["channels"] = channel.id
        for key, value in changes.items():
            rest = [v for v in s[key] if v != value]
            s.change(**{key: rest if remove else [*rest, value]})

        def show(key, form):
            return ", ".join(form.format(v) for v in s[key][:40]) or "None"
        await private(ctx, f"### Whitelist\n**Links** {show('links', '`{}`')}\n"
                           f"**Members** {show('users', '<@{}>')}\n"
                           f"**Channels** {show('channels', '<#{}>')}")
