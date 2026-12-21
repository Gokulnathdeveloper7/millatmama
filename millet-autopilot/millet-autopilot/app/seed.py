"""Load the company data (CSV/MD) into the database. Safe to run repeatedly."""
import csv
import secrets

from sqlalchemy import select

from . import config
from .db import SessionLocal, init_db
from .models import ChannelAccount, Pillar, Product, Subscriber, Topic

# best_channels in content_pillars.csv -> channels this system can publish to.
# WhatsApp/Telegram share one slot in the brand notes; we publish to Telegram.
# Instagram is deliberately not built (see BUILD_LOG.md), so it maps to nothing.
CHANNEL_MAP = {"linkedin": "linkedin", "email": "email", "telegram": "telegram", "whatsapp": "telegram"}


def _rows(name):
    with open(config.DATA_DIR / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def seed():
    init_db()
    with SessionLocal() as s:
        for r in _rows("content_pillars.csv"):
            ch = sorted({CHANNEL_MAP[c.strip().lower()] for c in r["best_channels"].split(";") if c.strip().lower() in CHANNEL_MAP})
            share = float(r["share_of_posts"].strip().rstrip("%")) / 100
            s.merge(Pillar(name=r["pillar"], description=r["description"], share=share, channels=",".join(ch)))
        for r in _rows("topics.csv"):
            s.merge(Topic(id=r["topic_id"], pillar=r["pillar"], topic=r["topic"]))
        for r in _rows("products.csv"):
            s.merge(Product(sku=r["sku"], name=r["name"], price_inr=int(r["price_inr"]), pack_size=r["pack_size"],
                            key_facts=r["key_facts"], sweetened_with=r["sweetened_with"]))
        for ch in ("telegram", "linkedin", "email"):
            if not s.get(ChannelAccount, ch):
                s.add(ChannelAccount(channel=ch))
        s.commit()


def add_subscriber(email: str, name: str = "") -> bool:
    with SessionLocal() as s:
        if s.scalar(select(Subscriber).where(Subscriber.email == email.lower())):
            return False
        s.add(Subscriber(email=email.lower(), name=name, token=secrets.token_urlsafe(24)))
        s.commit()
        return True


if __name__ == "__main__":
    seed()
    print("seeded")
