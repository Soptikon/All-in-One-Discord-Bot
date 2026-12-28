"""Admin commands, bot permission checks and time helpers."""

import re

import discord

UNITS = {"m": 60, "h": 3600, "d": 86400, "w": 604800}
# The bot never gives out roles with these permissions, or people could gain control of the server.
DANGEROUS = ("administrator", "manage_guild", "manage_roles", "manage_channels", "manage_webhooks",
             "ban_members", "kick_members", "moderate_members", "manage_messages",
             "mention_everyone")


def public(name, description):
    """A command for everyone. The bot has nothing to do in direct messages."""
    return discord.slash_command(
        name=name, description=description, contexts={discord.InteractionContextType.guild})


def admin(name, description):
    """A command only people with Manage Server can see. More roles can be allowed in Integrations."""
    return discord.slash_command(
        name=name, description=description, contexts={discord.InteractionContextType.guild},
        default_member_permissions=discord.Permissions(manage_guild=True))


def given(**values):
    """Only the command options that were filled in."""
    return {k: v for k, v in values.items() if v is not None}


def names_of_missing(mine, permissions):
    return ", ".join(p.replace("_", " ").title() for p in permissions if not getattr(mine, p))


def guild_missing(guild, *permissions):
    """Names of the permissions the bot is missing on the server."""
    return names_of_missing(guild.me.guild_permissions, permissions)


def channel_problem(channel, *permissions):
    """Why the bot can't use the channel, otherwise None."""
    missing = names_of_missing(channel.permissions_for(channel.guild.me),
                               ("view_channel", "send_messages", *permissions))
    return f"I can't use {channel.mention} yet. I'm missing: {missing}." if missing else None


def role_problem(role):
    """Why the bot can't give out the role, otherwise None."""
    if guild_missing(role.guild, "manage_roles"):
        return "I need the **Manage Roles** permission first."
    if role.is_default() or role.managed:
        return f"{role.mention} can't be given to members."
    if any(getattr(role.permissions, p) for p in DANGEROUS):
        return f"{role.mention} has moderator permissions, so I won't give it out automatically."
    if role >= role.guild.me.top_role:
        return f"{role.mention} is above my role. Move my role higher in Server Settings, then try again."
    return None


def parse_duration(text):
    """'1d 12h' -> seconds. None when it can't be understood."""
    text = text.lower().replace(" ", "")
    if not re.fullmatch(r"(\d{1,5}[mhdw])+", text):
        return None
    return sum(int(n) * UNITS[u] for n, u in re.findall(r"(\d+)([mhdw])", text))


def duration_text(seconds):
    """The two largest units: '1 day 2 hours'."""
    parts = []
    for name, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        count, seconds = divmod(int(seconds), size)
        if count:
            parts.append(f"{count} {name}{'' if count == 1 else 's'}")
    return " ".join(parts[:2]) or "less than a minute"
