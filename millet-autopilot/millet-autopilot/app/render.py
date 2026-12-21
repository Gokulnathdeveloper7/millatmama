"""Turns a stored post into the exact text/HTML that goes out. Used by preview AND publisher, so they never differ."""
import html
import re
from urllib.parse import urlencode

from . import config


def tracked_link(post_id: int, channel: str) -> str:
    utm = {"utm_source": channel, "utm_medium": "social" if channel != "email" else "email", "utm_campaign": f"post-{post_id}"}
    if config.PUBLIC_BASE_URL:
        return f"{config.PUBLIC_BASE_URL}/r/{post_id}"
    return f"{config.SHOP_URL}?{urlencode(utm)}"


def final_text(post) -> str:
    """Plain text for telegram / linkedin."""
    body = post.body.strip()
    link = tracked_link(post.id, post.channel)
    if "{{link}}" in body:
        return body.replace("{{link}}", link)
    if post.channel == "telegram":
        return f"{body}\n\n{link}"
    return body                      # LinkedIn: no link unless the writer chose to place one


def email_sections(body: str) -> list[tuple[str, str]]:
    parts = re.split(r"(?m)^##\s+", body.strip())
    out = []
    for p in parts:
        if not p.strip():
            continue
        head, _, rest = p.partition("\n")
        out.append((head.strip(), rest.strip()))
    return out


def email_parts(post, unsubscribe_url: str) -> tuple[str, str]:
    """Returns (html, text)."""
    link = tracked_link(post.id, "email")
    secs = email_sections(post.body.replace("{{link}}", link))
    h = ['<div style="font-family:Georgia,serif;max-width:560px;margin:auto;color:#2b2118;line-height:1.55">',
         '<h1 style="font-size:22px;margin:0 0 12px">Millet Mama</h1>']
    t = ["MILLET MAMA", ""]
    for head, text in secs:
        h.append(f'<h2 style="font-size:17px;margin:22px 0 6px">{html.escape(head)}</h2>')
        for para in [x for x in text.split("\n\n") if x.strip()]:
            h.append(f'<p style="margin:0 0 10px">{html.escape(para).replace(chr(10), "<br>")}</p>')
        t += [head.upper(), text, ""]
    h.append(f'<p style="margin:22px 0"><a href="{html.escape(link)}" style="background:#b4531f;color:#fff;padding:10px 18px;border-radius:6px;text-decoration:none">See the range</a></p>')
    h.append(f'<hr style="border:none;border-top:1px solid #ddd;margin:24px 0 10px"><p style="font-size:12px;color:#777">You get this because you signed up at Millet Mama. <a href="{html.escape(unsubscribe_url)}">Unsubscribe</a></p></div>')
    t += [f"See the range: {link}", "", f"Unsubscribe: {unsubscribe_url}"]
    return "".join(h), "\n".join(t)
