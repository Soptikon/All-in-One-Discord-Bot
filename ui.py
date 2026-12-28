"""Shared look: panels without a color bar, buttons, private replies and safe mentions."""

import discord

ERROR = "Something went wrong. Please try again."


def panel(*sections, buttons=(), thumbnail=None, image=None, file=None):
    """Texts separated by a line. image and file are names of files attached to the message."""
    box = discord.ui.Container()
    if image:
        box.add_gallery(discord.MediaGalleryItem(f"attachment://{image}", description="Welcome card"))
    for i, section in enumerate(sections):
        if i:
            box.add_separator()
        if i == 0 and thumbnail:
            box.add_section(discord.ui.TextDisplay(section),
                            accessory=discord.ui.Thumbnail(thumbnail))
        else:
            box.add_text(section)
    if file:
        box.add_file(f"attachment://{file}")
    if buttons:
        box.add_row(*buttons)
    # on_interaction in bot.py handles the buttons, so they keep working after a restart.
    return discord.ui.DesignerView(box, timeout=None, store=False)


def button(label, custom_id, style=discord.ButtonStyle.secondary, emoji=None, disabled=False):
    return discord.ui.Button(
        label=label, custom_id=custom_id, style=style, emoji=emoji, disabled=disabled)


def ping(*user_ids, roles=()):
    """Notifies only the listed people and roles. Without arguments nobody."""
    return discord.AllowedMentions(
        everyone=False, replied_user=False,
        users=[discord.Object(i) for i in user_ids], roles=[discord.Object(i) for i in roles])


def clean(text, limit=None):
    """Text from a member on one line and without formatting."""
    text = " ".join(text.split())
    return discord.utils.escape_markdown(text[:limit] if limit else text)


def plural(count, word):
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def on_off(value):
    return "On" if value else "Off"


async def private(target, *sections, buttons=(), file=None):
    """A reply only the person who clicked or used the command can see."""
    interaction = target.interaction if isinstance(target, discord.ApplicationContext) else target
    send = (interaction.followup.send if interaction.response.is_done()
            else interaction.response.send_message)
    extra = {"file": file} if file else {}
    await send(view=panel(*sections, buttons=buttons, file=file.filename if file else None),
               ephemeral=True, allowed_mentions=ping(), **extra)


class TextModal(discord.ui.Modal):
    """A modal with one longer text. Passes the result to on_text(interaction, text)."""

    def __init__(self, title, label, on_text, value=None, max_length=1000):
        super().__init__(title=title, timeout=1800)
        self.on_text = on_text
        self.add_item(discord.ui.InputText(
            label=label, style=discord.InputTextStyle.long, value=value, max_length=max_length))

    async def callback(self, interaction):
        text = (self.children[0].value or "").strip()
        if text:
            await self.on_text(interaction, text)
        else:
            await private(interaction, "Please write something first.")

    async def on_error(self, error, interaction):
        print(f"ERROR modal: {type(error).__name__}: {error}", flush=True)
        await private(interaction, ERROR)
