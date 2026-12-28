"""Ticket transcript as a single HTML file that opens in a browser."""

import html
import re

CSS = """body{background:#111315;color:#e6e7e9;font:15px/1.5 Inter,'Segoe UI',sans-serif;margin:0;padding:40px 20px}
main{max-width:760px;margin:auto}h1{font-size:22px;margin:0 0 4px}.info{color:#a8abb0;margin:0 0 28px}
article{padding:12px 0;border-top:1px solid #26282d}b{font-weight:600}time{color:#a8abb0;font-size:13px;margin-left:8px}
p{margin:2px 0 0;white-space:pre-wrap;overflow-wrap:anywhere}a{color:#7bb0f5}"""


def component_text(components):
    """Texts from bot panels, which aren't in the regular message content."""
    for c in components:
        if c.get("content"):
            yield c["content"]
        yield from component_text(c.get("components", []))


def plain(text):
    """Without Markdown marks at the start of lines and without asterisks."""
    return re.sub(r"^(?:#{1,3}|-#) ", "", text, flags=re.M).replace("**", "")


async def build(thread, title, info):
    rows = []
    async for m in thread.history(limit=5000, oldest_first=True):
        texts = [m.content, *component_text([c.to_dict() for c in m.components])]
        text = html.escape(plain("\n".join(filter(None, texts))))
        files = "".join(f'<p><a href="{html.escape(a.url)}">{html.escape(a.filename)}</a></p>'
                        for a in m.attachments)
        if text or files:
            rows.append(f"<article><b>{html.escape(m.author.display_name)}</b>"
                        f"<time>{m.created_at:%Y-%m-%d %H:%M} UTC</time><p>{text}</p>{files}</article>")
    return (f'<!DOCTYPE html><html lang="en"><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width"><title>{html.escape(title)}</title>'
            f"<style>{CSS}</style><main><h1>{html.escape(title)}</h1>"
            f'<p class="info">{html.escape(info)}</p>{"".join(rows)}</main></html>').encode()
