"""Someone must find out when something goes wrong. Alerts go to the dashboard AND the founder's phone/inbox."""
import logging

from sqlalchemy import select

from . import config
from .db import SessionLocal, utcnow
from .models import Alert
from .publishers.base import PublishError, send

log = logging.getLogger("alerts")


def raise_alert(message: str, level: str = "error", dedupe_key: str = "") -> int | None:
    """Stores the alert and pushes it out once. Same dedupe_key while unacknowledged = no spam."""
    with SessionLocal() as s:
        if dedupe_key:
            existing = s.scalar(select(Alert).where(Alert.dedupe_key == dedupe_key, Alert.acknowledged.is_(False)))
            if existing:
                return existing.id
        a = Alert(level=level, message=message, dedupe_key=dedupe_key)
        s.add(a)
        s.commit()
        aid = a.id
    _notify(aid, message, level)
    return aid


def _notify(aid: int, message: str, level: str):
    sent = False
    text = f"Millet Mama autopilot [{level.upper()}]\n{message}"
    if config.TELEGRAM_BOT_TOKEN and config.ALERT_TELEGRAM_CHAT_ID:
        try:
            r = send("POST", f"{config.TELEGRAM_API_BASE}/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                     json={"chat_id": config.ALERT_TELEGRAM_CHAT_ID, "text": text})
            sent = sent or r.status_code == 200
        except PublishError as e:
            log.warning("alert via telegram failed: %s", e)
    if config.RESEND_API_KEY and config.ALERT_EMAIL:
        try:
            r = send("POST", f"{config.RESEND_API_BASE}/emails", idempotent=True,
                     headers={"Authorization": f"Bearer {config.RESEND_API_KEY}", "Idempotency-Key": f"alert-{aid}"},
                     json={"from": config.EMAIL_FROM, "to": [config.ALERT_EMAIL], "subject": f"[{level}] Millet Mama autopilot", "text": text})
            sent = sent or r.status_code == 200
        except PublishError as e:
            log.warning("alert via email failed: %s", e)
    if sent:
        with SessionLocal() as s:
            a = s.get(Alert, aid)
            if a:
                a.notified = True
                s.commit()
    log.error("ALERT %s: %s", level, message)
