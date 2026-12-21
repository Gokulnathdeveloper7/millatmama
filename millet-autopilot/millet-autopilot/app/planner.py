"""Fills a month with posts. Slots are fixed by the company goals; pillar mix follows content_pillars.csv shares."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from . import config
from .db import utcnow
from .generator import make_post, product_rows
from .models import Pillar, Post, Topic

IST = ZoneInfo("Asia/Kolkata")

# weekday: 0=Mon. (channel, weekday, hour_IST)
LINKEDIN_SLOTS = [(0, 10), (2, 10), (4, 10)]     # 3 a week
TELEGRAM_SLOTS = [(3, 18)]                       # at most once a week (brand rule)
EMAIL_WEEKDAY, EMAIL_HOUR = 1, 10                # every 2nd Tuesday


def _utc(d: date, hour: int) -> datetime:
    return datetime.combine(d, time(hour, 0), IST).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


def slots_for_month(year: int, month: int) -> list[tuple[str, datetime]]:
    d = date(year, month, 1)
    out = []
    tuesdays = 0
    while d.month == month:
        for wd, hr in LINKEDIN_SLOTS:
            if d.weekday() == wd:
                out.append(("linkedin", _utc(d, hr)))
        for wd, hr in TELEGRAM_SLOTS:
            if d.weekday() == wd:
                out.append(("telegram", _utc(d, hr)))
        if d.weekday() == EMAIL_WEEKDAY:
            tuesdays += 1
            if tuesdays % 2 == 1:
                out.append(("email", _utc(d, EMAIL_HOUR)))
        d += timedelta(days=1)
    return sorted(out, key=lambda x: x[1])


def topic_windows() -> dict[str, tuple[date, date]]:
    launch = date.fromisoformat(config.LAUNCH_DATE)
    return {
        "T24": (launch - timedelta(days=7), launch),          # launch announcement
        "T28": (launch - timedelta(days=9), launch - timedelta(days=2)),   # Makar Sankranti gift box (~14 Jan)
    }


def plan_month(session, year: int, month: int, generate: bool = True, now: datetime | None = None) -> list[Post]:
    now = now or utcnow()
    pillars = {p.name: p for p in session.scalars(select(Pillar))}
    topics = list(session.scalars(select(Topic).order_by(Topic.id)))
    used_ids = {p.topic_id for p in session.scalars(select(Post).where(Post.status != "rejected")) if p.topic_id}
    taken_slots = {(p.channel, p.scheduled_at) for p in session.scalars(select(Post).where(Post.status != "rejected")) if p.scheduled_at}
    products = product_rows(session)
    windows = topic_windows()
    counts = {n: 0 for n in pillars}
    created = []
    for channel, when in slots_for_month(year, month):
        if when <= now or (channel, when) in taken_slots:
            continue
        pool = [t for t in topics if channels_ok(pillars.get(t.pillar), channel) and t.id not in used_ids
                and _in_window(t.id, when.date(), windows)]
        if not pool:      # everything used once: allow re-use of the least recently planned topics
            pool = [t for t in topics if channels_ok(pillars.get(t.pillar), channel) and _in_window(t.id, when.date(), windows)]
        if not pool:
            continue
        # time-boxed topics win their window, otherwise pick the pillar furthest below its target share
        boxed = [t for t in pool if t.id in windows]
        if boxed:
            chosen = boxed[0]
        else:
            total = sum(counts.values()) + 1
            elig = sorted({t.pillar for t in pool}, key=lambda n: counts[n] - pillars[n].share * total)
            chosen = next(t for t in pool if t.pillar == elig[0])
        counts[chosen.pillar] += 1
        used_ids.add(chosen.id)
        post = make_post(session, topic_id=chosen.id, topic_text=chosen.topic, pillar=chosen.pillar,
                         channel=channel, scheduled_at=when, products=products) if generate else \
            Post(topic_id=chosen.id, topic_text=chosen.topic, pillar=chosen.pillar, channel=channel,
                 scheduled_at=when, status="needs_approval")
        if not generate:
            session.add(post)
        created.append(post)
    session.commit()
    return created


def channels_ok(pillar: Pillar | None, channel: str) -> bool:
    return bool(pillar) and channel in pillar.channels.split(",")


def _in_window(topic_id: str, d: date, windows) -> bool:
    w = windows.get(topic_id)
    return True if not w else w[0] <= d <= w[1]
