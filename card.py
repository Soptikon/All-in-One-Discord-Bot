"""Welcome card: dark background, avatar, name and member number. The glow takes the avatar's color."""

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ASSETS = Path(__file__).resolve().parent / "assets"
SIZE = (1200, 400)
AVATAR = 208


def font(style, size):
    return ImageFont.truetype(ASSETS / f"Inter_18pt-{style}.ttf", size)


def readable(text):
    """False when the font lacks a character and would draw an empty box."""
    face = font("Bold", 40)
    missing = bytes(face.getmask("\U0010FFFF"))
    return bool(text.strip()) and all(
        c == " " or bytes(face.getmask(c)) not in (missing, b"") for c in text)


def welcome_card(avatar, name, username, count):
    """PNG as bytes. Falls back to the username when the name can't be drawn."""
    picture = Image.open(io.BytesIO(avatar)).convert("RGBA")
    base = Image.new("RGBA", picture.size, "#111315")
    base.alpha_composite(picture)
    picture = ImageOps.fit(base.convert("RGB"), (AVATAR, AVATAR), Image.Resampling.LANCZOS)

    card = Image.new("RGB", SIZE, "#111315")
    glow = ImageOps.invert(Image.radial_gradient("L")).resize((1100, 900))
    card.paste(Image.new("RGB", glow.size, picture.resize((1, 1)).getpixel((0, 0))),
               (650, -520), glow.point(lambda v: int(max(0, v - 75) * 0.45)))

    mask = Image.new("L", (AVATAR * 4, AVATAR * 4))
    ImageDraw.Draw(mask).ellipse((0, 0, AVATAR * 4 - 1, AVATAR * 4 - 1), fill=255)
    card.paste(picture, (96, 96), mask.resize((AVATAR, AVATAR), Image.Resampling.LANCZOS))

    name = name if readable(name) else username
    size = 76
    while size > 36 and font("Bold", size).getlength(name) > 760:
        size -= 4
    face = font("Bold", size)
    while face.getlength(name) > 760:
        name = name[:-2].rstrip("…") + "…"
    draw = ImageDraw.Draw(card)
    draw.text((360, 132), "Welcome", "#A8ABB0", font("Regular", 36), anchor="ls")
    draw.text((360, 218), name, "#F4F4F6", face, anchor="ls")
    draw.text((360, 280), f"Member #{count:,}", "#A8ABB0", font("Regular", 36), anchor="ls")

    output = io.BytesIO()
    card.save(output, "PNG")
    return output.getvalue()
