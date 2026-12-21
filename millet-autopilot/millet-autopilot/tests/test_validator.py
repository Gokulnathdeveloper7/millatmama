import pytest

from app.validator import needs_human, validate

PRODUCTS = [{"price_inr": p} for p in (99, 89, 179, 249, 199, 149, 599)]


def errs(channel, body, subject=""):
    return validate(channel, body, subject, PRODUCTS).errors


def has(errors, needle):
    return any(needle.lower() in e.lower() for e in errors)


GOOD_TG = "Monsoon chai needs something crunchy. Masala Jowar Puffs are puffed not fried and mild on the spice. Snack-time ka scene sorted 🌧️"


def test_good_telegram_post_passes():
    r = validate("telegram", GOOD_TG, "", PRODUCTS)
    assert r.ok, r.errors


@pytest.mark.parametrize("text,needle", [
    ("Our chips are a guilt-free treat", "guilt-free"),
    ("A true superfood snack", "superfood"),
    ("Millets help with diabetes", "diabet"),
    ("Great for weight loss", "weight"),
    ("Helps lower cholesterol", "cholesterol"),
    ("Cure your PCOS cravings", "pcos"),
    ("Boosts your immunity", "immun"),
    ("Our jaggery cookies are sugar-free", "sugar-free"),
    ("Tastes better than Too Yumm", "competitor"),
    ("Try this detox mix", "detox"),
    ("Clean eating made easy", "clean eating"),
    ("Order the chips for Rs 55 today", "price"),
    ("Our baked Masala Jowar Puffs", "baked"),
    ("Ragi Choco Cookies with no refined sugar", "cane sugar"),
    ('"Loved it!" - Anita from Pune', "customer"),
    ("Snack time 🌾🍪🥣", "emojis"),
    ("one #a #b #c #d #e #f hashtags", "hashtags"),
    ("THIS IS AMAZING crunch", "caps"),
])
def test_hard_rules_block(text, needle):
    assert has(errs("telegram", text), needle), errs("telegram", text)


def test_linkedin_limits():
    short = "I wrote a short note about our kitchen."
    assert has(errs("linkedin", short), "120-250")
    long_ok = "I learned something small this week about how we pack orders. " * 14
    assert not has(errs("linkedin", long_ok), "120-250")
    assert has(errs("linkedin", long_ok + " Order now and use code MILLET"), "hard sell")
    assert has(errs("linkedin", long_ok + " snack-time ka scene hai"), "hinglish")


def test_email_rules():
    body = "## Our story\nHi.\n\n## Product highlight\nRagi Chips.\n\n## Quick tip\nKeep a pack handy."
    assert validate("email", body, "A short subject", PRODUCTS).ok
    assert has(errs("email", body, "x" * 50), "under 50")
    assert has(errs("email", body, ""), "subject")
    assert has(errs("email", "## Our story\nHi.", "Subj"), "product highlight")


def test_health_adjacent_wording_forces_a_human():
    r = validate("telegram", "Five grams of protein per pack of Ragi Chips. Crunchy.", "", PRODUCTS)
    assert r.ok and r.warnings
    assert needs_human("telegram", "Snack moments", "x", r)


def test_auto_approve_policy():
    ok = validate("telegram", GOOD_TG, "", PRODUCTS)
    assert not needs_human("telegram", "Snack moments", GOOD_TG, ok)          # lowest-risk: can go on its own
    assert needs_human("telegram", "Offers and launches", GOOD_TG, ok)
    assert needs_human("linkedin", "Snack moments", GOOD_TG, ok)
    assert needs_human("email", "Millet 101", GOOD_TG, ok)
    assert needs_human("telegram", "Snack moments", "Puffs are Rs 89 this week", ok)      # prices always need a human


def test_all_30_topics_all_channels_pass_with_offline_writer():
    from app.db import SessionLocal
    from app.generator import generate, product_rows
    from app.models import Topic
    with SessionLocal() as s:
        products, topics = product_rows(s), list(s.query(Topic))
    assert len(topics) == 30
    bad = []
    for t in topics:
        for ch in ("telegram", "linkedin", "email"):
            d, v, _ = generate(t.topic, t.pillar, ch, products)
            if not v["ok"]:
                bad.append((t.id, ch, v["errors"]))
    assert not bad, bad
