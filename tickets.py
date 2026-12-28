"""Tickets in private threads: topic panel, claiming, closing, reopening and transcripts.

Status: open <-> closed. A closed thread is locked and archived, nothing gets deleted.
"""

import asyncio
import io
import time
from collections import defaultdict

import discord
from discord import Option

import transcript
from common import admin, channel_problem, duration_text, given, public
from ui import TextModal, button, clean, panel, ping, plural, private

DEFAULTS = {
    "staff_role": None, "log_channel": None, "categories": ["Support"], "limit": 1,
    "message": "thanks for reaching out. The team will reply here soon.",
    "panel": None,  # [channel ID, message ID] of the latest panel
}


def open_panel(categories):
    single = len(categories) == 1
    text = ("Press the button and we'll open a private thread just for you." if single
            else "Pick a topic and we'll open a private thread just for you.")
    return panel(f"### Need Help?\n{text}", buttons=[
        button("Open a ticket" if single else name, f"tickets:open:{name}",
               discord.ButtonStyle.success if single else discord.ButtonStyle.secondary)
        for name in categories])


def ticket_panel(t, message):
    info = f"**Topic** {clean(t['category'])}\n**Message** {discord.utils.escape_markdown(t['subject'])}"
    if t["claimed_by"]:
        info += f"\n**Claimed by** <@{t['claimed_by']}>"
    buttons = [] if t["claimed_by"] else [button("Claim", "tickets:claim", discord.ButtonStyle.success)]
    buttons.append(button("Close ticket", "tickets:close", emoji="🔒"))
    return panel(f"### Ticket #{t['number']}\n<@{t['user_id']}>, {message}", info,
                 buttons=buttons if t["status"] == "open" else ())


class Tickets(discord.Cog):
    def __init__(self, bot, db):
        self.bot, self.db = bot, db
        self.locks = defaultdict(asyncio.Lock)
        # The bot crashed between saving and creating the thread: such a record would count toward the limit.
        db.run("DELETE FROM tickets WHERE thread_id IS NULL")

    def settings(self, guild):
        return self.db.settings(guild.id, "tickets", DEFAULTS)

    def get(self, ticket_id):
        return self.db.one("SELECT * FROM tickets WHERE id = ?", ticket_id)

    def change(self, ticket_id, **values):
        columns = ", ".join(f"{k} = ?" for k in values)
        self.db.run(f"UPDATE tickets SET {columns} WHERE id = ?", *values.values(), ticket_id)

    def is_staff(self, member):
        return (member.id == member.guild.owner_id or member.guild_permissions.manage_guild
                or any(r.id == self.settings(member.guild)["staff_role"] for r in member.roles))

    async def staff_only(self, target, member):
        if self.is_staff(member):
            return True
        await private(target, "Only the team can do this.")
        return False

    async def current(self, target, channel_id, status="open"):
        """The ticket of this thread, otherwise explains why it isn't possible."""
        t = self.db.one("SELECT * FROM tickets WHERE thread_id = ?", channel_id)
        if not t:
            await private(target, "Use this inside a ticket.")
        elif t["status"] != status:
            await private(target, f"This ticket is already {t['status']}.")
        else:
            return t
        return None

    async def thread(self, guild, thread_id):
        try:
            return (guild.get_channel_or_thread(thread_id)
                    or await self.bot.fetch_channel(thread_id))
        except discord.NotFound:
            return None

    async def refresh(self, thread, ticket_id):
        t = self.get(ticket_id)
        try:
            await thread.get_partial_message(t["message_id"]).edit(
                view=ticket_panel(t, self.settings(thread.guild)["message"]), allowed_mentions=ping())
        except discord.HTTPException as e:  # a deleted panel doesn't stop the ticket
            print(f"ERROR ticket panel {ticket_id}: HTTP {e.status}: {e.text}", flush=True)

    def on_thread_delete(self, thread_id):
        self.db.run("UPDATE tickets SET status = 'closed', closed_at = ? "
                    "WHERE thread_id = ? AND status = 'open'", int(time.time()), thread_id)

    async def make_transcript(self, thread, t):
        opened = time.strftime("%Y-%m-%d", time.gmtime(t["created_at"]))
        data = await transcript.build(thread, f"Ticket #{t['number']}", f"{t['category']} · {opened}")
        return discord.File(io.BytesIO(data), f"ticket-{t['number']}.html")

    async def cannot_open(self, user, category):
        """Why the member can't open a ticket, otherwise None."""
        if category not in self.settings(user.guild)["categories"]:
            return "This topic isn't available anymore. Please use the newest panel."
        if self.db.one("SELECT 1 FROM ticket_blacklist WHERE guild_id = ? AND user_id = ?",
                       user.guild.id, user.id):
            return "You can't open tickets on this server."
        threads = []
        for t in self.db.all("SELECT * FROM tickets WHERE guild_id = ? AND user_id = ? "
                             "AND status = 'open'", user.guild.id, user.id):
            if await self.thread(user.guild, t["thread_id"]):
                threads.append(f"<#{t['thread_id']}>")
            else:  # someone deleted the thread while the bot was offline
                self.on_thread_delete(t["thread_id"])
        if len(threads) >= self.settings(user.guild)["limit"]:
            return (f"You already have {plural(len(threads), 'open ticket')}. "
                    f"Pick up where you left off: {', '.join(threads)}")
        return None

    async def ask(self, interaction, category):
        problem = await self.cannot_open(interaction.user, category)
        if problem:
            await private(interaction, problem)
            return

        async def create(modal, text):
            await self.create(modal, category, text)
        await interaction.response.send_modal(TextModal("New ticket", "How can we help?", create))

    async def create(self, interaction, category, subject):
        user, s = interaction.user, self.settings(interaction.guild)
        await interaction.response.defer(ephemeral=True)
        async with self.locks[user.id]:
            # Checked again under the lock: the person may have had the modal open twice.
            problem = await self.cannot_open(user, category)
            if problem:
                await private(interaction, problem)
                return
            ticket_id = self.db.run(
                "INSERT INTO tickets (guild_id, number, user_id, category, subject, created_at) "
                "SELECT ?1, COALESCE(MAX(number), 0) + 1, ?2, ?3, ?4, ?5 "
                "FROM tickets WHERE guild_id = ?1", user.guild.id, user.id, category, subject, int(time.time())).lastrowid
            try:
                thread = await interaction.channel.create_thread(
                    name=f"ticket-{self.get(ticket_id)['number']}-{user.name}"[:100],
                    type=discord.ChannelType.private_thread, invitable=False,
                    auto_archive_duration=10080, reason="Ticket")
            except discord.HTTPException:
                self.db.run("DELETE FROM tickets WHERE id = ?", ticket_id)
                raise
            self.change(ticket_id, thread_id=thread.id)
            await thread.add_user(user)
            message = await thread.send(view=ticket_panel(self.get(ticket_id), s["message"]),
                                        allowed_mentions=ping(user.id))
            self.change(ticket_id, message_id=message.id)
            if s["staff_role"]:  # mentioning the role adds the team to the private thread
                await thread.send(view=panel(f"<@&{s['staff_role']}>, there's a new ticket."),
                                  allowed_mentions=ping(roles=[s["staff_role"]]))
        print(f"New ticket: {ticket_id}", flush=True)
        await private(interaction, f"Your private ticket is ready: {thread.mention}")

    async def claim(self, target, member, channel):
        async with self.locks[channel.id]:
            t = await self.current(target, channel.id)
            if not t or not await self.staff_only(target, member):
                return
            if t["claimed_by"]:
                await private(target, "You already claimed this ticket." if t["claimed_by"] == member.id
                              else f"This ticket is already claimed by <@{t['claimed_by']}>.")
                return
            self.change(t["id"], claimed_by=member.id)
            await private(target, "The ticket is yours.")
            await self.refresh(channel, t["id"])
            await channel.send(view=panel(f"{member.mention} will help you with this ticket."),
                               allowed_mentions=ping())

    async def close(self, target, member, channel):
        async with self.locks[channel.id]:
            t = await self.current(target, channel.id)
            if not t:
                return
            if member.id != t["user_id"] and not self.is_staff(member):
                await private(target, "Only the team or the person who opened the ticket can close it.")
                return
            self.change(t["id"], status="closed", closed_at=int(time.time()))
            await private(target, "Closing the ticket.")
            await self.refresh(channel, t["id"])
            await self.log_close(channel, t, member)
            await channel.send(
                view=panel(f"### Ticket Closed\nClosed by {member.mention}. This thread is now locked."),
                allowed_mentions=ping())
            await channel.edit(archived=True, locked=True, reason="Ticket closed")
            print(f"Ticket closed: {t['id']}", flush=True)

    async def log_close(self, thread, t, member):
        channel = member.guild.get_channel(self.settings(member.guild)["log_channel"] or 0)
        if not channel:
            return
        try:
            file = await self.make_transcript(thread, t)
            claimed = f"<@{t['claimed_by']}>" if t["claimed_by"] else "Nobody"
            await channel.send(view=panel(
                f"### Ticket #{t['number']} Closed\n**Opened by** <@{t['user_id']}>\n**Topic** {clean(t['category'])}\n"
                f"**Claimed by** {claimed}\n**Closed by** {member.mention}\n"
                f"**Open for** {duration_text(time.time() - t['created_at'])}\n**Thread** <#{t['thread_id']}>",
                file=file.filename), file=file, allowed_mentions=ping())
        except discord.HTTPException as e:  # a broken log must not prevent closing
            print(f"ERROR ticket log {t['id']}: HTTP {e.status}: {e.text}", flush=True)

    async def on_button(self, interaction, action, *args):
        if action == "open":
            await self.ask(interaction, args[0])
        elif action == "claim":
            await self.claim(interaction, interaction.user, interaction.channel)
        elif action == "close":
            await self.close(interaction, interaction.user, interaction.channel)

    @public("ticketclose", "Close the current ticket")
    async def ticketclose(self, ctx):
        await self.close(ctx, ctx.author, ctx.channel)

    @public("ticketclaim", "Claim a ticket")
    async def ticketclaim(self, ctx):
        await self.claim(ctx, ctx.author, ctx.channel)

    @public("ticketreopen", "Reopen a closed ticket")
    async def ticketreopen(self, ctx, number: Option(
            int, "Ticket number, empty = this ticket", min_value=1, default=None)):
        if not await self.staff_only(ctx, ctx.author):
            return
        if number:
            t = self.db.one("SELECT * FROM tickets WHERE guild_id = ? AND number = ?",
                            ctx.guild.id, number)
        else:
            t = await self.current(ctx, ctx.channel_id, "closed")
        if not t:
            if number:
                await private(ctx, f"There's no ticket #{number}.")
            return
        await ctx.defer(ephemeral=True)
        async with self.locks[t["thread_id"]]:
            if self.get(t["id"])["status"] == "open":
                await private(ctx, "This ticket is already open.")
                return
            thread = await self.thread(ctx.guild, t["thread_id"])
            if not thread:
                await private(ctx, "The thread of this ticket was deleted, so it can't be reopened.")
                return
            await thread.edit(archived=False, locked=False, reason="Ticket reopened")
            self.change(t["id"], status="open", closed_at=None)
            await self.refresh(thread, t["id"])
            await thread.send(view=panel(f"### Ticket Reopened\n<@{t['user_id']}>, you can write here again."),
                              allowed_mentions=ping(t["user_id"]))
        await private(ctx, f"Ticket #{t['number']} is open again: {thread.mention}")

    @public("ticketadd", "Add a member to a ticket")
    async def ticketadd(self, ctx, member: Option(discord.Member, "Who to add")):
        if await self.staff_only(ctx, ctx.author) and await self.current(ctx, ctx.channel_id):
            await ctx.channel.add_user(member)
            await private(ctx, f"{member.mention} can now see this ticket.")

    @public("ticketremove", "Remove a member from a ticket")
    async def ticketremove(self, ctx, member: Option(discord.Member, "Who to remove")):
        if not await self.staff_only(ctx, ctx.author):
            return
        t = await self.current(ctx, ctx.channel_id)
        if not t:
            return
        if member.id == t["user_id"]:
            await private(ctx, "This is their ticket. You can close it with /ticketclose.")
            return
        await ctx.channel.remove_user(member)
        await private(ctx, f"{member.mention} was removed from this ticket.")

    @public("ticketrename", "Rename a ticket")
    async def ticketrename(self, ctx, name: Option(str, "New name", max_length=80)):
        if not await self.staff_only(ctx, ctx.author):
            return
        t = await self.current(ctx, ctx.channel_id)
        if not t:
            return
        await ctx.defer(ephemeral=True)
        try:
            # Discord allows only a few renames per 10 minutes, the library would otherwise wait silently.
            await asyncio.wait_for(ctx.channel.edit(name=f"ticket-{t['number']}-{name}"), 10)
        except asyncio.TimeoutError:
            await private(ctx, "Discord limits how often a thread can be renamed. Try again in 10 minutes.")
            return
        await private(ctx, "The ticket was renamed.")

    @public("tickettranscript", "Generate a ticket transcript")
    async def tickettranscript(self, ctx):
        if not await self.staff_only(ctx, ctx.author):
            return
        t = self.db.one("SELECT * FROM tickets WHERE thread_id = ?", ctx.channel_id)
        if not t:
            await private(ctx, "Use this inside a ticket.")
            return
        await ctx.defer(ephemeral=True)
        await private(ctx, f"### Transcript of Ticket #{t['number']}\nDownload the file and open it in your browser.",
                      file=await self.make_transcript(ctx.channel, t))

    @public("ticketstats", "View ticket statistics")
    async def ticketstats(self, ctx):
        if not await self.staff_only(ctx, ctx.author):
            return
        s = self.db.one("SELECT COUNT(*) AS total, SUM(status = 'open') AS open, "
                        "AVG(closed_at - created_at) AS average FROM tickets WHERE guild_id = ?", ctx.guild.id)
        top = self.db.all("SELECT claimed_by, COUNT(*) AS n FROM tickets "
                          "WHERE guild_id = ? AND claimed_by IS NOT NULL "
                          "GROUP BY claimed_by ORDER BY n DESC LIMIT 5", ctx.guild.id)
        lines = "\n".join(f"<@{r['claimed_by']}> · {plural(r['n'], 'ticket')}" for r in top)
        average = duration_text(s["average"]) if s["average"] is not None else "None closed yet"
        await private(ctx, f"### Ticket Statistics\n**Total** {s['total']}\n**Open** {s['open'] or 0}\n"
                           f"**Average time to close** {average}",
                      f"**Most claimed**\n{lines or 'None yet'}")

    @public("ticketblacklist", "Blacklist a member from tickets")
    async def ticketblacklist(
            self, ctx, member: Option(discord.Member, "Who can't open tickets"),
            reason: Option(str, "Only the team sees it", max_length=200, default=None)):
        if not await self.staff_only(ctx, ctx.author):
            return
        if isinstance(member, discord.Member) and self.is_staff(member):
            await private(ctx, "You can't blacklist a member of the team.")
            return
        self.db.run("INSERT OR REPLACE INTO ticket_blacklist VALUES (?, ?, ?, ?)",
                    ctx.guild.id, member.id, reason, ctx.author.id)
        await private(ctx, f"{member.mention} can't open tickets anymore."
                      + (f"\n**Reason** {clean(reason)}" if reason else ""))

    @public("ticketunblacklist", "Remove a ticket blacklist")
    async def ticketunblacklist(self, ctx, member: Option(discord.Member, "Who can open tickets again")):
        if not await self.staff_only(ctx, ctx.author):
            return
        removed = self.db.run("DELETE FROM ticket_blacklist WHERE guild_id = ? AND user_id = ?",
                              ctx.guild.id, member.id).rowcount
        await private(ctx, f"{member.mention} can open tickets again." if removed
                      else f"{member.mention} isn't blacklisted.")

    @admin("ticketpanel", "Create the ticket panel")
    async def send_panel(self, ctx, channel: Option(
            discord.TextChannel, "Empty = this channel", default=None)):
        channel = channel or ctx.channel
        problem = channel_problem(channel, "create_private_threads", "send_messages_in_threads",
                                  "manage_threads")
        if problem:
            await private(ctx, problem)
            return
        await ctx.defer(ephemeral=True)
        message = await channel.send(view=open_panel(self.settings(ctx.guild)["categories"]), allowed_mentions=ping())
        self.settings(ctx.guild).change(panel=[channel.id, message.id])
        note = ("" if self.settings(ctx.guild)["staff_role"]
                else "\n-# Nobody gets notified yet. Pick your team role with /ticketsetup.")
        await private(ctx, f"The ticket panel is in {channel.mention}.{note}")

    @admin("ticketsetup", "Configure ticket settings")
    async def ticketsetup(
            self, ctx, staff_role: Option(discord.Role, "Role that answers tickets", default=None),
            message: Option(str, "Text after the member's name in a new ticket", max_length=300, default=None)):
        s = self.settings(ctx.guild)
        s.change(**given(staff_role=staff_role.id if staff_role else None, message=message))
        role = ctx.guild.get_role(s["staff_role"] or 0)
        note = []
        if role and not role.mentionable and not ctx.guild.me.guild_permissions.mention_everyone:
            note = [f"-# I can't notify {role.mention} yet. Turn on **Allow anyone to @mention this role** "
                    "in the role settings."]
        await private(ctx, (
            f"### Tickets\n**Team** {role.mention if role else 'Not set'}\n"
            f"**Topics** {', '.join(map(clean, s['categories']))}\n"
            f"**Limit** {plural(s['limit'], 'open ticket')} per member\n"
            f"**Logs** {'<#%d>' % s['log_channel'] if s['log_channel'] else 'Off'}\n"
            f"**Message** @member, {s['message']}"), *note)

    @admin("ticketlogs", "Configure ticket logs")
    async def ticketlogs(self, ctx, channel: Option(
            discord.TextChannel, "Leave empty to turn logs off", default=None)):
        problem = channel_problem(channel, "attach_files") if channel else None
        if not problem:
            self.settings(ctx.guild).change(log_channel=channel.id if channel else None)
        await private(ctx, problem or (
            f"Closed tickets will be logged in {channel.mention}, with a transcript.\n"
            "-# Make sure only your team can see that channel." if channel else "**Ticket logs** Off"))

    @admin("ticketcategory", "Set ticket categories")
    async def ticketcategory(self, ctx, topics: Option(
            str, "Up to 5, separated by commas: Support, Order", max_length=150)):
        names = list(dict.fromkeys(" ".join(n.replace(":", " ").split()) for n in topics.split(",")))
        names = [n for n in names if n]
        if not 1 <= len(names) <= 5 or any(len(n) > 25 for n in names):
            await private(ctx, "Please enter 1 to 5 topics, each up to 25 characters.")
            return
        await ctx.defer(ephemeral=True)
        self.settings(ctx.guild).change(categories=names)
        text = f"**Topics** {', '.join(map(clean, names))}"
        channel_id, message_id = self.settings(ctx.guild)["panel"] or (0, 0)
        channel = ctx.guild.get_channel(channel_id)
        if channel:
            try:
                await channel.get_partial_message(message_id).edit(
                    view=open_panel(names), allowed_mentions=ping())
                text += f"\nThe panel in {channel.mention} is updated."
            except discord.NotFound:
                text += "\nThe old panel was deleted. Send a new one with /ticketpanel."
        await private(ctx, text)

    @admin("ticketlimit", "Set the maximum open tickets")
    async def ticketlimit(self, ctx, amount: Option(
            int, "Open tickets per member", min_value=1, max_value=10)):
        self.settings(ctx.guild).change(limit=amount)
        await private(ctx, f"Each member can have up to {plural(amount, 'open ticket')}.")
