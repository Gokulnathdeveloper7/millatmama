"""The worker. One tick = find due posts, claim each atomically, publish, record the outcome.

Safety properties (each one has a test in tests/test_failure_drills.py):
  * a post is claimed with a conditional UPDATE, so two workers can never both publish it
  * status 'publishing' is committed BEFORE the platform call; if the worker dies mid-call the post is
    never auto-retried (it may have gone out), it is flagged for a human instead
  * retries only happen for errors where the platform told us nothing was created
  * expired/revoked token -> stop, alert, hold that channel's posts until reconnect
  * a post that is hours late is not silently published, it asks a human
"""
import json
import logging
import threading
import time
from datetime import timedelta

from sqlalchemy import and_, or_, select, update

from . import config
from .alerts import raise_alert
from .db import SessionLocal, utcnow
from .models import ChannelAccount, Event, Post
from .publishers import default_publishers
from .publishers.base import Ambiguous, AuthError, Fatal, PostData, PublishError, Retryable
from .render import final_text

log = logging.getLogger("scheduler")


def log_event(session, post_id, kind, detail=""):
    session.add(Event(post_id=post_id, kind=kind, detail=detail[:1000]))


def _channel_ok(session, channel: str) -> bool:
    acc = session.get(ChannelAccount, channel)
    return not (acc and acc.status == "needs_reconnect")


def mark_channel(channel: str, status: str, error: str = ""):
    with SessionLocal() as s:
        acc = s.get(ChannelAccount, channel) or ChannelAccount(channel=channel)
        acc.status = status
        acc.last_error = error[:500]
        s.merge(acc)
        s.commit()


def recover_stuck(now):
    """Posts left in 'publishing' by a crashed worker. We cannot know if they went out."""
    cutoff = now - timedelta(seconds=config.STUCK_AFTER_SECONDS)
    with SessionLocal() as s:
        stuck = list(s.scalars(select(Post).where(Post.status == "publishing", Post.claimed_at < cutoff)))
        for p in stuck:
            p.status = "needs_attention"
            p.last_error = "Worker stopped while publishing. It may or may not have gone out. Check the channel, then mark it published or retry."
            log_event(s, p.id, "stuck", p.last_error)
        s.commit()
        ids = [p.id for p in stuck]
    for pid in ids:
        raise_alert(f"Post #{pid} was stuck mid-publish and may have gone out. Check the channel before retrying.", dedupe_key=f"stuck-{pid}")


def _claim(now, limit=10) -> list[int]:
    """Atomically claim due posts. Returns the ids this worker now owns."""
    owned = []
    with SessionLocal() as s:
        due = list(s.scalars(
            select(Post).where(
                Post.status == "scheduled",
                Post.scheduled_at <= now,
                or_(Post.next_attempt_at.is_(None), Post.next_attempt_at <= now),
            ).order_by(Post.scheduled_at).limit(limit * 3)))
        for p in due:
            if len(owned) >= limit:
                break
            if not _channel_ok(s, p.channel):
                continue            # channel is disconnected; leave queued, dashboard shows why
            if now - p.scheduled_at > timedelta(hours=config.MAX_LATE_HOURS):
                p.status = "needs_attention"
                p.last_error = f"Missed its slot by more than {config.MAX_LATE_HOURS}h. Reschedule or publish now."
                log_event(s, p.id, "missed_window", p.last_error)
                continue
            res = s.execute(
                update(Post)
                .where(Post.id == p.id, Post.status == "scheduled")
                .values(status="publishing", claimed_at=now, attempts=Post.attempts + 1))
            if res.rowcount == 1:
                owned.append(p.id)
        s.commit()
    return owned


def _save_progress(post_id):
    def _f(progress: dict):
        with SessionLocal() as s:
            p = s.get(Post, post_id)
            p.progress = json.dumps(progress)
            s.commit()
    return _f


def _publish_one(post_id: int, publishers: dict, now):
    with SessionLocal() as s:
        p = s.get(Post, post_id)
        data = PostData(id=p.id, channel=p.channel, subject=p.subject, body=p.body, text=final_text(p),
                        progress=json.loads(p.progress or "{}"))
        attempts = p.attempts
    pub = publishers.get(data.channel)
    try:
        if pub is None or not pub.configured():
            raise Fatal(f"{data.channel} is not configured")
        result = pub.publish(data, save_progress=_save_progress(post_id))
    except AuthError as e:
        _finish(post_id, "needs_reconnect", str(e), kind="auth_error")
        mark_channel(data.channel, "needs_reconnect", str(e))
        raise_alert(f"{data.channel.title()} login stopped working: {e}. Posts for this channel are on hold until you reconnect.",
                    dedupe_key=f"auth-{data.channel}")
    except Retryable as e:
        if attempts < config.MAX_ATTEMPTS:
            delay = e.retry_after or config.RETRY_BACKOFF_SECONDS[min(attempts - 1, len(config.RETRY_BACKOFF_SECONDS) - 1)]
            _finish(post_id, "scheduled", str(e), kind="retry", next_attempt_at=utcnow() + timedelta(seconds=delay))
        else:
            _finish(post_id, "failed", f"Gave up after {attempts} attempts: {e}", kind="failed")
            raise_alert(f"Post #{post_id} on {data.channel} failed after {attempts} attempts: {e}", dedupe_key=f"fail-{post_id}")
    except Ambiguous as e:
        _finish(post_id, "needs_attention", str(e), kind="ambiguous")
        raise_alert(f"Post #{post_id} on {data.channel}: {e}. Check the channel before retrying, to avoid a double post.", dedupe_key=f"amb-{post_id}")
    except Fatal as e:
        _finish(post_id, "failed", str(e), kind="failed")
        raise_alert(f"Post #{post_id} on {data.channel} was rejected: {e}", dedupe_key=f"fail-{post_id}")
    except Exception as e:  # a bug of ours: be safe, do not retry blindly
        log.exception("unexpected error publishing %s", post_id)
        _finish(post_id, "needs_attention", f"Unexpected error: {type(e).__name__}: {e}", kind="error")
        raise_alert(f"Post #{post_id}: unexpected error {type(e).__name__}. It was NOT retried.", dedupe_key=f"err-{post_id}")
    else:
        with SessionLocal() as s:
            p = s.get(Post, post_id)
            p.status = "published"
            p.published_at = utcnow()
            p.platform_post_id = result.platform_post_id
            p.platform_url = result.url
            p.last_error = ""
            log_event(s, post_id, "published", result.url or result.platform_post_id)
            s.commit()


def _finish(post_id, status, error, kind, next_attempt_at=None):
    with SessionLocal() as s:
        p = s.get(Post, post_id)
        p.status = status
        p.last_error = error[:1000]
        p.next_attempt_at = next_attempt_at
        log_event(s, post_id, kind, error)
        s.commit()


def tick(publishers: dict | None = None, now=None) -> dict:
    publishers = publishers if publishers is not None else default_publishers()
    now = now or utcnow()
    recover_stuck(now)
    ids = _claim(now)
    for pid in ids:
        try:
            _publish_one(pid, publishers, now)
        except Exception:
            log.exception("tick: post %s", pid)
    check_token_expiry()
    return {"claimed": ids}


def check_token_expiry():
    from .publishers.linkedin import days_until_expiry
    d = days_until_expiry()
    if d is not None and d < 0:
        mark_channel("linkedin", "needs_reconnect", "token expired")
    if d is not None and d <= config.LINKEDIN_WARN_DAYS:
        msg = (f"LinkedIn connection expires in {d} days. Click Connect LinkedIn to renew it."
               if d >= 0 else "LinkedIn connection has expired. Click Connect LinkedIn.")
        raise_alert(msg, level="warn", dedupe_key="linkedin-expiry")


def requeue(post_id: int, *, reset_attempts=True):
    with SessionLocal() as s:
        p = s.get(Post, post_id)
        p.status = "scheduled"
        p.next_attempt_at = None
        p.scheduled_at = min(p.scheduled_at or utcnow(), utcnow())
        if reset_attempts:
            p.attempts = 0
        log_event(s, post_id, "requeued", "")
        s.commit()


def release_channel(channel: str):
    """After a successful reconnect: put held posts back in the queue."""
    with SessionLocal() as s:
        held = list(s.scalars(select(Post).where(Post.channel == channel, Post.status == "needs_reconnect")))
        for p in held:
            p.status = "scheduled"
            p.attempts = 0
            p.next_attempt_at = None
            p.last_error = ""
            log_event(s, p.id, "released", "channel reconnected")
        s.commit()
        n = len(held)
    from sqlalchemy import update as _u
    with SessionLocal() as s:
        from .models import Alert
        s.execute(_u(Alert).where(Alert.dedupe_key.in_([f"auth-{channel}", f"{channel}-expiry"])).values(acknowledged=True))
        s.commit()
    return n


class Worker(threading.Thread):
    daemon = True

    def __init__(self):
        super().__init__(name="autopilot-worker")
        self._halt = threading.Event()

    def run(self):
        log.info("worker started, tick every %ss", config.TICK_SECONDS)
        while not self._halt.is_set():
            try:
                tick()
            except Exception:
                log.exception("tick crashed")
            self._halt.wait(config.TICK_SECONDS)

    def stop(self):
        self._halt.set()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    from .db import init_db
    init_db()
    while True:
        try:
            tick()
        except Exception:
            log.exception("tick crashed")
        time.sleep(config.TICK_SECONDS)
