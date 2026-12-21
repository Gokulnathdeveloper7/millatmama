"""Deterministic brand-rule checker. This is the gate between "AI wrote it" and "it can publish".

errors   -> blocks approval and publishing (hard rules from brand_voice.md)
warnings -> allowed, but a human must look at it (auto-approve is disabled)
"""
import re
from dataclasses import dataclass, field

from . import config

CHANNELS = ("telegram", "linkedin", "email")

BANNED_WORDS = ["guilt-free", "guilt free", "superfood", "super food", "miracle", "detox", "clean eating", "clean-eating"]

# Health / medical claims: never allowed (hard rule).
HEALTH_ERROR = re.compile(
    r"\b(cure[sd]?|curing|prevent(?:s|ed|ing)?|heal(?:s|ed|ing)?|diabet\w*|pcos|pcod|cholesterol|thyroid|"
    r"hypertension|blood\s+pressure|blood\s+sugar|sugar\s+levels?|obes\w*|weight[\s-]?loss|lose\s+weight|"
    r"losing\s+weight|shed\s+kilos|burn(?:s|ing)?\s+fat|fat[\s-]?burn\w*|slimming|belly\s+fat|"
    r"immunity|immune|anti-?inflammat\w*|disease[sd]?|disorder|medical|medicine|therapeutic|remed(?:y|ies)|"
    r"diagnos\w*|symptoms?|ailments?|gut\s+health|helps?\s+(?:to\s+|you\s+)?(?:manage|control|regulate|reduce|lower|boost|fight|burn|lose)|"
    r"doctor[- ]approved|dietitian[- ]approved|clinically)\b",
    re.I,
)
# Wording that is probably fine but needs eyes on it.
HEALTH_WARN = re.compile(
    r"\b(treats?|treating|treatment|healthy|health|diet|dieting|calories?|low[\s-]?cal\w*|gluten[\s-]?free|"
    r"protein|fibre|fiber|energy|energi[sz]\w*|focus|brain|digest\w*|nutrition\w*|nutrient\w*)\b",
    re.I,
)
SUGAR_FREE = re.compile(r"\b(sugar[\s-]?free|zero\s+sugar|no\s+sugar|without\s+sugar|no\s+added\s+sugar)\b", re.I)
WEIGHT_PROMISE = re.compile(r"\b(lose|losing|shed|drop)\s+\d*\s*(kg|kilos?|pounds?|lbs?|weight|inches)\b", re.I)

COMPETITORS = [
    "too yumm", "yoga bar", "slurrp farm", "wholsum", "soulfull", "kellogg", "lays", "lay's", "kurkure", "haldiram",
    "bikano", "britannia", "parle", "sunfeast", "quaker", "saffola", "ritebite", "rite bite", "unibic",
    "healthy master", "true elements", "nestle", "nestlé", "cadbury", "pringles", "bingo", "act ii", "bingo!",
    "amul", "mother's recipe", "mtr", "patanjali", "nutrichoice", "good diet", "diet namkeen", "tata sampann",
    "tata soulfull", "organic india", "24 mantra", "sattviko", "millet amma", "the whole truth", "whole truth",
] + [c.lower() for c in config.EXTRA_COMPETITORS]

CUSTOMER_STORY = re.compile(r"\b(testimonials?|customer\s+reviews?|reviews?\s+from|5[\s-]?stars?|rated\s+\d|our\s+customer\s+\w+\s+(said|says|loves|loved))\b", re.I)
ATTRIBUTED_QUOTE = re.compile(r"[\"“][^\"”]{8,}[\"”]\s*[-—–~]\s*[A-Z][a-z]+")

HINGLISH = re.compile(
    r"\b(ka|ki|ke|hai|hain|nahi|nahin|bhi|toh|yaar|kya|jhakaas|chalo|accha|achha|ekdum|bindaas|wala|wali|karo|"
    r"milega|chahiye|badiya|zyada|thoda|bahut|aur|lekin|mein)\b",
    re.I,
)
HARD_SELL = re.compile(r"\b(buy\s+now|order\s+now|shop\s+now|use\s+code|promo\s+code|limited\s+time|hurry|grab\s+yours|\d+\s*%\s*off|discount)\b", re.I)
OFFER_WORDS = re.compile(r"(₹|\brs\.?\s?\d|\binr\b|\bfree\s+shipping\b|\boff\b|\bcombo\b|\bdiscount\b|\bsale\b|\boffer\b|\bcode\b)", re.I)

ALLOWED_CAPS = {"MM", "SKU", "INR", "GST", "FSSAI", "PM", "AM", "IST", "UPI", "DIY", "FAQ", "PS", "OK", "USA", "UK", "ICDS", "NCR", "BTS"}
EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\U0001F000-\U0001F2FF\u2600-\u27BF\u2B50\u2B06\u2B05\u2B07\u2194-\u21AA\u2300-\u23FF\u2705]")
HASHTAG_RE = re.compile(r"(?<!\w)#\w+")
PRICE_RE = re.compile(r"(?:₹|Rs\.?|INR)\s?(\d[\d,]*)", re.I)
NON_BAKED = re.compile(r"\b(puff\w*|namkeen|roasted|foxtail|breakfast\s+mix|tiffin\s+pack)\b", re.I)


@dataclass
class Result:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {"ok": self.ok, "errors": self.errors, "warnings": self.warnings, "stats": self.stats}


def words(text: str) -> int:
    return len(re.findall(r"\b[\w'’-]+\b", text))


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?\n])\s+", text) if s.strip()]


def validate(channel: str, body: str, subject: str = "", products: list[dict] | None = None) -> Result:
    r = Result()
    text = f"{subject}\n{body}".strip()
    low = text.lower()
    n_words = words(body)
    r.stats = {"words": n_words, "chars": len(body)}

    if not body.strip():
        r.errors.append("Body is empty.")
        return r

    # ---- hard rules from brand_voice.md ------------------------------------
    for w in BANNED_WORDS:
        if w in low:
            r.errors.append(f'Banned word: "{w}".')
    for m in HEALTH_ERROR.finditer(text):
        r.errors.append(f'Health/medical wording is not allowed: "{m.group(0)}".')
    if WEIGHT_PROMISE.search(text):
        r.errors.append("Never promise weight loss.")
    if SUGAR_FREE.search(text):
        r.errors.append('Never say "sugar-free" (several products contain jaggery or cane sugar).')
    for c in COMPETITORS:
        if re.search(rf"(?<!\w){re.escape(c)}(?!\w)", low):
            r.errors.append(f'Competitor named: "{c}".')
    if ATTRIBUTED_QUOTE.search(text):
        r.errors.append("Quote attributed to a person: customer names/reviews need written permission.")
    if CUSTOMER_STORY.search(text):
        r.warnings.append("Mentions reviews/testimonials. Confirm written permission exists.")

    # ---- style rules --------------------------------------------------------
    emojis = len(EMOJI_RE.findall(text))
    if emojis > 2:
        r.errors.append(f"{emojis} emojis (max 2).")
    tags = HASHTAG_RE.findall(text)
    if len(tags) > 5:
        r.errors.append(f"{len(tags)} hashtags (max 5).")
    shouting = [w for w in re.findall(r"\b[A-Z]{4,}\b", text) if w not in ALLOWED_CAPS]
    if shouting:
        r.errors.append(f"ALL CAPS shouting: {', '.join(sorted(set(shouting))[:4])}.")
    r.stats.update(emojis=emojis, hashtags=len(tags))

    # ---- fact checks against products.csv ----------------------------------
    if products:
        known = {int(p["price_inr"]) for p in products}
        for m in PRICE_RE.finditer(text):
            val = int(m.group(1).replace(",", ""))
            if val not in known:
                r.errors.append(f"Price Rs {val} is not in products.csv.")
    for s in sentences(text):
        sl = s.lower()
        if "baked" in sl and NON_BAKED.search(s):
            r.errors.append('"Baked" used for a product that is not baked (only Ragi Chips are baked).')
        if "choco" in sl and re.search(r"no\s+(refined\s+)?sugar", sl):
            r.errors.append("Ragi Choco Cookies contain cane sugar. Do not say no sugar / no refined sugar.")
        if "jaggery" in sl and re.search(r"\bno\s+sweeteners?\b", sl):
            r.errors.append("Jaggery is a sweetener. Do not claim no sweetener.")

    if HEALTH_WARN.search(text):
        found = sorted({m.group(0).lower() for m in HEALTH_WARN.finditer(text)})
        r.warnings.append(f"Health-adjacent wording, check it: {', '.join(found[:5])}.")

    # ---- channel rules -------------------------------------------------------
    if channel not in CHANNELS:
        r.errors.append(f"Unknown channel {channel}.")
    elif channel == "telegram":
        if len(body) > 4000:
            r.errors.append("Telegram message over 4000 characters.")
        if n_words > 120:
            r.errors.append(f"Telegram posts must be short ({n_words} words, max 120).")
        if len(tags) > 3:
            r.warnings.append("Telegram posts rarely need more than 3 hashtags.")
    elif channel == "linkedin":
        if not 120 <= n_words <= 250:
            r.errors.append(f"LinkedIn posts must be 120-250 words (got {n_words}).")
        if HINGLISH.search(text):
            r.errors.append("No Hinglish on LinkedIn.")
        if HARD_SELL.search(text):
            r.errors.append("No hard selling on LinkedIn.")
        if PRICE_RE.search(text):
            r.warnings.append("Price mentioned on LinkedIn. Keep it founder-story, not sales.")
        if not re.search(r"\b(I|I'm|I've|I'd|my|me|we|we're|we've|our)\b", body):
            r.warnings.append("LinkedIn posts should be first person (founder's voice).")
        if len(body) > 2900:
            r.errors.append("LinkedIn limit is 3000 characters.")
    elif channel == "email":
        if not subject.strip():
            r.errors.append("Email needs a subject line.")
        elif len(subject) >= 50:
            r.errors.append(f"Subject must be under 50 characters (got {len(subject)}).")
        if HINGLISH.search(text):
            r.errors.append("No Hinglish in email.")
        if not re.search(r"product\s+highlight", low):
            r.errors.append("Newsletter needs a product highlight section.")
        if not re.search(r"(recipe|tip)", low):
            r.errors.append("Newsletter needs a recipe or tip section.")
        if n_words > 450:
            r.warnings.append("Newsletter is long for a quick read.")
    return r


def needs_human(channel: str, pillar: str, body: str, res: Result) -> bool:
    """Auto-approve policy: only the lowest-risk content may skip a human."""
    if not config.AUTO_APPROVE or not res.ok or res.warnings:
        return True
    if channel != "telegram":          # founder-voice and newsletters always get a human
        return True
    if pillar not in ("Millet 101", "Snack moments"):
        return True                    # offers, launches, founder, behind-the-scenes
    if OFFER_WORDS.search(body):       # anything with prices or offers
        return True
    return False
