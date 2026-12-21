"""The failure drills from the brief: expired/revoked token, platform error, retry, double post."""
import json
import threading
from datetime import timedelta

from app import crypto, scheduler
from app.db import SessionLocal, utcnow
from app.models import Alert, ChannelAccount, Post, Subscriber
from app.publishers import default_publishers
from tests.conftest import get


def tick():
    return scheduler.tick(default_publishers())


def alerts():
    with SessionLocal() as s:
        return [a.message for a in s.query(Alert).all()]


def test_publishes_on_time_once(mk, platform):
    pid = mk()
    tick()
    p = get(pid)
    assert p.status == "published" and p.platform_post_id == "1"
    assert p.platform_url == "https://t.me/millet_test/1"
    assert len(platform.sent["telegram"]) == 1
    assert "https://autopilot.test/r/" in platform.sent["telegram"][0]["text"]   # tracked link appended
    tick()
    assert len(platform.sent["telegram"]) == 1                                    # ticking again never re-posts


def test_future_post_is_not_published(mk, platform):
    pid = mk(minutes_ago=-10)
    tick()
    assert get(pid).status == "scheduled" and platform.sent["telegram"] == []


def test_platform_500_retries_then_posts_exactly_once(mk, platform):
    platform.queue["telegram"] = ["500", "ok"]
    pid = mk()
    tick()
    p = get(pid)
    assert p.status == "scheduled" and p.attempts == 1 and p.next_attempt_at > utcnow()
    assert platform.sent["telegram"] == []
    tick()                                                      # backoff has not elapsed: must not try again
    assert get(pid).attempts == 1
    with SessionLocal() as s:
        s.get(Post, pid).next_attempt_at = utcnow() - timedelta(seconds=1)
        s.commit()
    tick()
    assert get(pid).status == "published" and len(platform.sent["telegram"]) == 1


def test_persistent_failure_gives_up_and_alerts(mk, platform):
    platform.default["telegram"] = "500"
    pid = mk()
    for _ in range(3):
        tick()
        with SessionLocal() as s:
            s.get(Post, pid).next_attempt_at = None
            s.commit()
    p = get(pid)
    assert p.status == "failed" and p.attempts == 3 and "500" in p.last_error
    assert any(f"Post #{pid}" in m and "failed after 3 attempts" in m for m in alerts())


def test_revoked_token_stops_alerts_holds_queue_and_recovers(mk, platform):
    platform.default["telegram"] = "401"
    a, b = mk(), mk(minutes_ago=2)
    tick()
    assert get(a).status == "needs_reconnect" or get(b).status == "needs_reconnect"
    tick()
    assert platform.sent["telegram"] == []
    with SessionLocal() as s:
        assert s.get(ChannelAccount, "telegram").status == "needs_reconnect"
    assert any("login stopped working" in m for m in alerts())
    n_calls = len([c for c in platform.calls if "sendMessage" in c[1]])
    tick()
    assert len([c for c in platform.calls if "sendMessage" in c[1]]) == n_calls     # no hammering a dead token
    # founder fixes the token and clicks "check connection"
    platform.default["telegram"] = "ok"
    assert default_publishers()["telegram"].check()
    scheduler.mark_channel("telegram", "connected")
    scheduler.release_channel("telegram")
    tick()
    assert get(a).status == "published" and get(b).status == "published"
    assert len(platform.sent["telegram"]) == 2


def test_two_workers_never_double_post(mk, platform):
    pid = mk()
    ts = [threading.Thread(target=tick) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert get(pid).status == "published"
    assert len(platform.sent["telegram"]) == 1


def test_no_answer_from_platform_is_not_retried(mk, platform):
    """Request reached Telegram (it recorded the post) but we never saw the reply. Retrying could double post."""
    platform.queue["telegram"] = ["hang"]
    pid = mk()
    tick()
    p = get(pid)
    assert p.status == "needs_attention" and "may have posted" in p.last_error
    assert len(platform.sent["telegram"]) == 1
    tick(); tick()
    assert len(platform.sent["telegram"]) == 1
    assert any("double post" in m for m in alerts())


def test_worker_killed_mid_publish_is_flagged_not_retried(mk, platform):
    pid = mk(status="publishing")
    with SessionLocal() as s:
        s.get(Post, pid).claimed_at = utcnow() - timedelta(minutes=10)
        s.commit()
    tick()
    assert get(pid).status == "needs_attention"
    assert platform.sent["telegram"] == []


def test_post_that_missed_its_window_asks_a_human(mk, platform):
    pid = mk(minutes_ago=60 * 30)
    tick()
    assert get(pid).status == "needs_attention" and platform.sent["telegram"] == []


def test_rate_limit_honours_retry_after(mk, platform):
    platform.queue["telegram"] = ["429"]
    pid = mk()
    tick()
    p = get(pid)
    assert p.status == "scheduled"
    assert timedelta(seconds=0) < p.next_attempt_at - utcnow() <= timedelta(seconds=2)


def test_content_rejected_fails_without_retry(mk, platform):
    platform.queue["telegram"] = ["422"]
    pid = mk()
    tick()
    assert get(pid).status == "failed" and get(pid).attempts == 1


# ---------------------------------------------------------------- LinkedIn
def _connect_linkedin(expires_in_days=30):
    with SessionLocal() as s:
        s.merge(ChannelAccount(channel="linkedin", status="connected", enc_token=crypto.encrypt("tok"),
                               external_id="abc123", display_name="Test Founder", expires_at=utcnow() + timedelta(days=expires_in_days)))
        s.commit()


LI_BODY = ("I used to think marketing was a thing we would do later. " * 14).strip() + " (really) #millets"


def test_linkedin_posts_as_member_with_escaping(mk, platform):
    _connect_linkedin()
    pid = mk("linkedin", body=LI_BODY, pillar="Founder journey")
    tick()
    p = get(pid)
    assert p.status == "published" and p.platform_post_id.startswith("urn:li:share:")
    sent = platform.sent["linkedin"][0]
    assert sent["json"]["author"] == "urn:li:person:abc123"
    assert "\\(really\\)" in sent["json"]["commentary"] and "#millets" in sent["json"]["commentary"]
    assert sent["headers"]["Authorization"] == "Bearer tok" and sent["headers"]["LinkedIn-Version"]


def test_linkedin_expired_token_never_calls_api(mk, platform):
    _connect_linkedin(expires_in_days=-1)
    pid = mk("linkedin", body=LI_BODY)
    tick()
    assert get(pid).status == "needs_reconnect"
    assert platform.sent["linkedin"] == []
    assert any("expired" in m.lower() for m in alerts())


def test_linkedin_revoked_token(mk, platform):
    _connect_linkedin()
    platform.default["linkedin"] = "401"
    pid = mk("linkedin", body=LI_BODY)
    tick()
    assert get(pid).status == "needs_reconnect"


def test_linkedin_expiry_warning_before_it_happens(platform):
    _connect_linkedin(expires_in_days=3)
    tick()
    assert any("expires in" in m for m in alerts())


def test_linkedin_oauth_round_trip(platform):
    from app.publishers import linkedin
    url = linkedin.authorize_url()
    state = url.split("state=")[1].split("&")[0]
    assert "w_member_social" in url
    assert linkedin.complete_oauth("code123", state) == "Test Founder"
    with SessionLocal() as s:
        acc = s.get(ChannelAccount, "linkedin")
        assert acc.status == "connected" and acc.enc_token != "fake-access"       # stored encrypted
        assert crypto.decrypt(acc.enc_token) == "fake-access"
    import pytest
    from app.publishers.base import Fatal
    with pytest.raises(Fatal):
        linkedin.complete_oauth("code123", "forged-state")


# ---------------------------------------------------------------- email
def _subs(n):
    with SessionLocal() as s:
        for i in range(n):
            s.add(Subscriber(email=f"s{i}@example.com", token=f"tok{i}"))
        s.commit()


EMAIL_BODY = "## Our story\nWe baked a lot.\n\n## Product highlight\nRagi Chips Classic Salted.\n\n## Quick tip\nKeep a pack in your bag."


def test_email_chunks_are_idempotent_and_resume(mk, platform):
    _subs(150)
    platform.queue["email"] = ["ok", "500", "ok"]        # chunk 0 ok, chunk 1 fails once, then ok
    pid = mk("email", body=EMAIL_BODY, subject="Hello")
    tick()
    p = get(pid)
    assert p.status == "scheduled" and json.loads(p.progress)["chunks_done"] == 1
    with SessionLocal() as s:
        s.get(Post, pid).next_attempt_at = utcnow() - timedelta(seconds=1)
        s.commit()
    tick()
    assert get(pid).status == "published"
    keys = [x["key"] for x in platform.sent["email"]]
    assert keys == [f"post-{pid}-chunk-0", f"post-{pid}-chunk-1"]          # chunk 0 was NOT resent
    assert sum(x["n"] for x in platform.sent["email"]) == 150


def test_email_has_unsubscribe_and_no_inactive_recipients(mk, platform):
    _subs(3)
    with SessionLocal() as s:
        s.query(Subscriber).filter(Subscriber.email == "s0@example.com").update({"active": False})
        s.commit()
    pid = mk("email", body=EMAIL_BODY, subject="Hello")
    tick()
    first = platform.sent["email"][0]
    assert first["n"] == 2 and "List-Unsubscribe" in first["first"]["headers"] and "Unsubscribe" in first["first"]["html"]
