from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, utcnow

# Post lifecycle:
#   needs_approval -> scheduled -> publishing -> published
#                                      |-> scheduled (retry, with next_attempt_at)
#                                      |-> failed            (gave up / platform rejected it)
#                                      |-> needs_reconnect   (token expired or revoked)
#                                      |-> needs_attention   (outcome unknown, or missed its window)
#   rejected (human said no)
STATUSES = ["needs_approval", "scheduled", "publishing", "published", "failed",
            "needs_reconnect", "needs_attention", "rejected"]


class Topic(Base):
    __tablename__ = "topics"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)   # T01
    pillar: Mapped[str] = mapped_column(String(64))
    topic: Mapped[str] = mapped_column(Text)


class Pillar(Base):
    __tablename__ = "pillars"
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    description: Mapped[str] = mapped_column(Text)
    share: Mapped[float] = mapped_column()
    channels: Mapped[str] = mapped_column(Text)  # comma list of our channel ids


class Product(Base):
    __tablename__ = "products"
    sku: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    price_inr: Mapped[int] = mapped_column(Integer)
    pack_size: Mapped[str] = mapped_column(String(32))
    key_facts: Mapped[str] = mapped_column(Text)
    sweetened_with: Mapped[str] = mapped_column(String(32))


class Post(Base):
    __tablename__ = "posts"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    topic_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    topic_text: Mapped[str] = mapped_column(Text, default="")
    pillar: Mapped[str] = mapped_column(String(64), default="")
    channel: Mapped[str] = mapped_column(String(16), index=True)
    subject: Mapped[str] = mapped_column(String(200), default="")   # email only
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(24), default="needs_approval", index=True)
    approval_mode: Mapped[str] = mapped_column(String(8), default="manual")  # manual | auto
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    platform_post_id: Mapped[str] = mapped_column(String(200), default="")
    platform_url: Mapped[str] = mapped_column(String(400), default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    validation: Mapped[str] = mapped_column(Text, default="{}")      # JSON: errors/warnings
    generated_by: Mapped[str] = mapped_column(String(48), default="")
    progress: Mapped[str] = mapped_column(Text, default="{}")        # JSON, e.g. email chunks already sent
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ChannelAccount(Base):
    __tablename__ = "channel_accounts"
    channel: Mapped[str] = mapped_column(String(16), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), default="not_configured")  # connected|needs_reconnect|not_configured
    enc_token: Mapped[str] = mapped_column(Text, default="")        # encrypted OAuth token (LinkedIn)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    external_id: Mapped[str] = mapped_column(String(128), default="")   # LinkedIn person id
    display_name: Mapped[str] = mapped_column(String(128), default="")
    last_error: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    post_id: Mapped[int | None] = mapped_column(ForeignKey("posts.id"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(32))
    detail: Mapped[str] = mapped_column(Text, default="")


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(8), default="error")
    message: Mapped[str] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(String(128), default="", index=True)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    notified: Mapped[bool] = mapped_column(Boolean, default=False)


class Click(Base):
    __tablename__ = "clicks"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"), index=True)


class Metric(Base):
    """Provider-reported numbers (email delivered/opened/clicked)."""
    __tablename__ = "metrics"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"), index=True)
    name: Mapped[str] = mapped_column(String(32))
    value: Mapped[int] = mapped_column(Integer, default=1)


class Subscriber(Base):
    __tablename__ = "subscribers"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    token: Mapped[str] = mapped_column(String(64), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
