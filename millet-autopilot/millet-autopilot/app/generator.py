"""Content generation: Claude writes, the validator checks, failures are fed back, a human or the policy approves.

If ANTHROPIC_API_KEY is not set, a plain template writer is used so the system still runs end to end.
Template drafts are labelled and never auto-approved.
"""
import json
import logging
import re
from datetime import datetime

from sqlalchemy import select

from . import config
from .db import utcnow
from .models import Event, Post, Product
from .validator import needs_human, validate

log = logging.getLogger("generator")

CHANNEL_SPECS = {
    "telegram": (
        "Telegram channel post. 40-90 words. Short, friendly, offer-led when the pillar is Offers and launches, "
        "otherwise a small useful moment. A little Hinglish is welcome (e.g. 'snack-time ka scene sorted'). "
        "Max 2 emojis. Max 3 hashtags (0 is fine). Do NOT write any URL: a tracked shop link is added automatically. "
        'Return JSON {"subject": "", "body": "..."}.'
    ),
    "linkedin": (
        "LinkedIn post in the FOUNDER's voice (Priya, ex-dietitian turned entrepreneur), first person. "
        "150-220 words. A lesson or a story, plain English only (no Hinglish), no hard selling, no discounts, no prices. "
        "Short paragraphs, one idea. 0-3 hashtags at the end. No URL. "
        'Return JSON {"subject": "", "body": "..."}.'
    ),
    "email": (
        "Fortnightly email newsletter, plain English only (no Hinglish). Subject line UNDER 45 characters. "
        "Body has exactly three sections with these markdown headings: '## Our story' (one main story, 80-120 words), "
        "'## Product highlight' (one product, facts only from the product table, 40-70 words), "
        "'## Recipe of the week' OR '## Quick tip' (one tiny recipe or tip, 50-90 words). Max 2 emojis total. No URLs. "
        'Return JSON {"subject": "...", "body": "## Our story\\n...\\n\\n## Product highlight\\n...\\n\\n## Quick tip\\n..."}.'
    ),
}

SYSTEM = """You write marketing content for Millet Mama, a small Indian snack startup. Follow the brand guide exactly.

=== BRAND GUIDE ===
{brand}

=== PRODUCT FACTS (the ONLY facts you may state about products) ===
{products}

=== EXTRA RULES ===
- Never invent facts, numbers, prices, dates, customers, reviews or awards. If a fact is not above, leave it out.
- Prices only if they match the table exactly. Ragi Choco Cookies launch on 15 January and contain cane sugar.
- "Baked" only for Ragi Chips. Puffs are "puffed not fried", namkeen is "roasted".
- Absolutely no health or medical talk: no disease, condition, weight, sugar-level, immunity, digestion or energy claims, no "healthy" claims.
- Never say sugar-free. Never name other brands. Never mention customer names or reviews.
- One idea per post. Short sentences. Warm, a little cheeky, never lecturing.
Reply with ONLY the JSON object, nothing else."""


def _brand_text() -> str:
    return (config.DATA_DIR / "brand_voice.md").read_text(encoding="utf-8")


def product_rows(session) -> list[dict]:
    return [dict(sku=p.sku, name=p.name, price_inr=p.price_inr, pack_size=p.pack_size,
                 key_facts=p.key_facts, sweetened_with=p.sweetened_with) for p in session.scalars(select(Product))]


def _product_table(products) -> str:
    return "\n".join(f"- {p['name']} | Rs {p['price_inr']} | {p['pack_size']} | {p['key_facts']} | sweetener: {p['sweetened_with']}" for p in products)


def _parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("model did not return JSON")
    d = json.loads(m.group(0))
    return {"subject": str(d.get("subject", "")).strip(), "body": str(d.get("body", "")).strip()}


def _llm(topic: str, pillar: str, channel: str, products, feedback: str = "") -> dict:
    import anthropic
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, max_retries=2, timeout=60)
    user = f"Pillar: {pillar}\nTopic: {topic}\nChannel: {channel}\n\nChannel spec: {CHANNEL_SPECS[channel]}"
    if feedback:
        user += f"\n\nYour previous draft broke these rules, fix them all:\n{feedback}"
    msg = client.messages.create(
        model=config.ANTHROPIC_MODEL, max_tokens=1500,
        system=SYSTEM.format(brand=_brand_text(), products=_product_table(products)),
        messages=[{"role": "user", "content": user}])
    return _parse_json("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"))


# ---------------------------------------------------------------------------- offline fallback
def _pick_product(topic: str, pillar: str, products):
    t = topic.lower()
    keys = [("choco", "Ragi Choco"), ("cookie", "Bajra Jaggery"), ("gift", "Sankranti"), ("puff", "Masala Jowar"),
            ("tiffin", "Kids Tiffin"), ("kids", "Kids Tiffin"), ("breakfast", "Foxtail"), ("namkeen", "Namkeen"),
            ("chip", "Ragi Chips"), ("office", "Namkeen"), ("movie", "Masala Jowar"), ("chai", "Namkeen")]
    for k, name in keys:
        if k in t:
            for p in products:
                if name.lower() in p["name"].lower():
                    return p
    return next((p for p in products if "Ragi Chips" in p["name"]), products[0])


def _template(topic: str, pillar: str, channel: str, products) -> dict:
    t = topic.strip().rstrip("?.!")
    p = _pick_product(topic, pillar, products)
    if channel == "telegram":
        if pillar == "Offers and launches":
            body = f"{t}.\n\nShort and simple: {p['name']} ({p['pack_size']}) is Rs {p['price_inr']}. {p['key_facts'].split(';')[0]}.\n\nTap the link and grab yours."
        else:
            body = f"{t}.\n\nSnack-time ka scene sorted: keep {p['name']} close. {p['key_facts'].split(';')[0]}, crunchy and easy to share.\n\nTell us your favourite snack moment."
        return {"subject": "", "body": body}
    if channel == "linkedin":
        body = (f"{t}.\n\nI have been meaning to write this down for a while, so here it is, plainly.\n\n"
                "When I started Millet Mama I assumed the hard part would be the recipe. It was not. "
                "The hard part was everything around it: deciding quickly, saying no, and writing things down so a team of six could act without waiting for me.\n\n"
                "Three things I keep coming back to:\n\n1. Small decisions made on time beat perfect decisions made late.\n"
                "2. A lesson that is not written down gets paid for twice.\n3. Honest numbers help more than confident stories.\n\n"
                "We still get plenty wrong. The batch we throw away teaches us more than the batch that sells out.\n\n"
                "If you are building something small and food-shaped, I would love to hear what you wish someone had told you in your first year.\n\n#startupindia #foodstartup #millets")
        return {"subject": "", "body": body}
    subject = (t if len(t) < 44 else "A small note from the kitchen")[:46]
    body = (f"## Our story\n{t}. It is one of those questions we get all the time, so we are answering it properly this fortnight. "
            "We keep the answers simple, because snacks should be easy to understand and even easier to finish.\n\n"
            f"## Product highlight\n{p['name']}, {p['pack_size']}, Rs {p['price_inr']}. {p['key_facts']}.\n\n"
            "## Quick tip\nKeep one pack in your bag and one in your desk drawer. The best snack is the one you have within reach at four in the afternoon.")
    return {"subject": subject, "body": body}


# ---------------------------------------------------------------------------- public API
def generate(topic: str, pillar: str, channel: str, products: list[dict], max_rounds: int = 3) -> tuple[dict, dict, str]:
    """Returns (draft, validation_dict, generated_by)."""
    if not config.ANTHROPIC_API_KEY:
        d = _template(topic, pillar, channel, products)
        return d, validate(channel, d["body"], d["subject"], products).to_dict(), "template (no ANTHROPIC_API_KEY)"
    feedback, draft, res = "", {"subject": "", "body": ""}, None
    for rnd in range(max_rounds):
        try:
            draft = _llm(topic, pillar, channel, products, feedback)
        except Exception as e:
            log.warning("LLM call failed (%s); falling back to template", e)
            d = _template(topic, pillar, channel, products)
            return d, validate(channel, d["body"], d["subject"], products).to_dict(), f"template (LLM error: {type(e).__name__})"
        res = validate(channel, draft["body"], draft["subject"], products)
        if res.ok:
            return draft, res.to_dict(), f"{config.ANTHROPIC_MODEL} (round {rnd + 1})"
        feedback = "\n".join(f"- {e}" for e in res.errors)
    return draft, res.to_dict(), f"{config.ANTHROPIC_MODEL} (still failing rules after {max_rounds} rounds)"


def make_post(session, *, topic_id: str | None, topic_text: str, pillar: str, channel: str,
              scheduled_at: datetime | None, products: list[dict]) -> Post:
    draft, val, by = generate(topic_text, pillar, channel, products)
    res_ok = val["ok"]
    human = True
    if res_ok:
        class _R:  # tiny shim so needs_human() can read the dict
            ok, warnings = val["ok"], val["warnings"]
        human = needs_human(channel, pillar, draft["body"], _R) or by.startswith("template")
    post = Post(topic_id=topic_id, topic_text=topic_text, pillar=pillar, channel=channel,
                subject=draft["subject"], body=draft["body"], validation=json.dumps(val), generated_by=by,
                scheduled_at=scheduled_at, created_at=utcnow())
    if res_ok and not human and scheduled_at:
        post.status, post.approval_mode = "scheduled", "auto"
    else:
        post.status, post.approval_mode = "needs_approval", "manual"
    session.add(post)
    session.flush()
    session.add(Event(post_id=post.id, kind="generated",
                      detail=f"{by}; {'auto-approved' if post.approval_mode == 'auto' else 'needs approval'}; "
                             f"errors={len(val['errors'])} warnings={len(val['warnings'])}"))
    return post
