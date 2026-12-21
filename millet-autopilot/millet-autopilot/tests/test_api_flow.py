"""What the grader does: add a topic, generate for two channels, approve, schedule 10 minutes out, let the worker publish."""
import base64
import hashlib
import hmac
import json
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import scheduler
from app.db import SessionLocal, utcnow
from app.main import app
from app.models import Metric, Post, Subscriber
from app.publishers import default_publishers
from tests.conftest import get


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_grader_scenario(client, platform):
    when = (utcnow() + timedelta(minutes=10)).isoformat() + "Z"
    r = client.post("/api/generate", json={"custom_topic": "Why we pick ragi for our chips", "pillar": "Millet 101",
                                            "channels": ["telegram", "email"], "scheduled_at": when})
    assert r.status_code == 200, r.text
    posts = r.json()
    assert {p["channel"] for p in posts} == {"telegram", "email"}
    assert all(p["validation"]["ok"] for p in posts)
    email = next(p for p in posts if p["channel"] == "email")
    assert email["status"] == "needs_approval" and len(email["subject"]) < 50     # email always gets a human
    with SessionLocal() as s:
        s.add(Subscriber(email="a@example.com", token="t1"))
        s.commit()
    for p in posts:
        if p["status"] == "needs_approval":
            ok = client.post(f"/api/posts/{p['id']}/approve", json={})
            assert ok.status_code == 200, ok.text
    assert all(get(p["id"]).status == "scheduled" for p in posts)
    scheduler.tick(default_publishers())
    assert platform.sent["telegram"] == [] and platform.sent["email"] == []        # not due yet
    with SessionLocal() as s:                                                      # fast-forward 10 minutes
        for p in s.query(Post):
            p.scheduled_at = utcnow() - timedelta(seconds=5)
        s.commit()
    scheduler.tick(default_publishers())
    assert all(get(p["id"]).status == "published" for p in posts)
    assert len(platform.sent["telegram"]) == 1 and len(platform.sent["email"]) == 1


def test_cannot_approve_content_that_breaks_brand_rules(client):
    p = client.post("/api/generate", json={"custom_topic": "x", "channels": ["telegram"]}).json()[0]
    r = client.patch(f"/api/posts/{p['id']}", json={"body": "Our guilt-free millet chips help with diabetes."})
    assert r.json()["validation"]["ok"] is False
    r = client.post(f"/api/posts/{p['id']}/approve", json={})
    assert r.status_code == 422
    assert get(p["id"]).status == "needs_approval"


def test_editing_a_scheduled_post_requires_reapproval(client):
    p = client.post("/api/generate", json={"custom_topic": "Ragi chips at your desk", "pillar": "Snack moments", "channels": ["telegram"]}).json()[0]
    assert client.post(f"/api/posts/{p['id']}/approve", json={}).status_code == 200
    r = client.patch(f"/api/posts/{p['id']}", json={"body": "Crunchy ragi chips for the 4pm slump. Snack-time ka scene sorted."})
    assert r.json()["status"] == "needs_approval"


def test_plan_month_respects_goals_and_launch_window(client):
    r = client.post("/api/plan", json={"year": 2027, "month": 1, "generate": True})
    assert r.status_code == 200 and r.json()["created"] > 10
    posts = client.get("/api/posts").json()
    by_ch = {}
    for p in posts:
        by_ch.setdefault(p["channel"], []).append(p)
    assert len(by_ch["linkedin"]) >= 12 and len(by_ch["telegram"]) >= 4 and len(by_ch["email"]) == 2
    launch = [p for p in posts if p["topic_id"] == "T24"]
    assert len(launch) == 1 and launch[0]["scheduled_at"] < "2027-01-16"
    assert launch[0]["status"] == "needs_approval"                                  # offers always get a human
    assert all(p["status"] != "scheduled" or p["channel"] == "telegram" for p in posts)
    assert client.post("/api/plan", json={"year": 2027, "month": 1}).json()["created"] == 0      # idempotent
    tg = sorted(p["scheduled_at"] for p in by_ch["telegram"])
    assert len(set(t[:10] for t in tg)) == len(tg)


def test_click_tracking_and_results(client, mk):
    pid = mk(status="published")
    r = client.get(f"/r/{pid}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("https://shop.test?utm_source=telegram")
    client.get(f"/r/{pid}", follow_redirects=False)
    res = client.get("/api/results").json()
    assert res["top"][0]["id"] == pid and res["top"][0]["clicks"] == 2


def _sign(secret, body, ts=None):
    ts = str(ts or int(time.time()))
    key = base64.b64decode(secret.split("_", 1)[1])
    sig = base64.b64encode(hmac.new(key, f"msg_1.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    return {"svix-id": "msg_1", "svix-timestamp": ts, "svix-signature": f"v1,{sig}"}


def test_resend_webhook_requires_valid_signature_and_records_opens(client, mk):
    from app import config
    pid = mk("email", status="published")
    body = json.dumps({"type": "email.opened", "data": {"tags": {"post_id": str(pid)}, "to": ["a@example.com"]}}).encode()
    assert client.post("/webhooks/resend", content=body, headers={"svix-id": "x", "svix-timestamp": "1", "svix-signature": "v1,bad"}).status_code == 401
    assert client.post("/webhooks/resend", content=body, headers=_sign(config.RESEND_WEBHOOK_SECRET, body)).status_code == 200
    with SessionLocal() as s:
        assert [m.name for m in s.query(Metric)] == ["opened"]


def test_unsubscribe_link_works(client):
    with SessionLocal() as s:
        s.add(Subscriber(email="b@example.com", token="unsubtok"))
        s.commit()
    assert client.get("/u/unsubtok").status_code == 200
    with SessionLocal() as s:
        assert s.query(Subscriber).filter_by(token="unsubtok").one().active is False


def test_app_password_protects_api(client, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "APP_PASSWORD", "s3cret")
    assert client.get("/api/summary").status_code == 401
    assert client.get("/api/summary", headers={"x-app-password": "s3cret"}).status_code == 200
    assert client.get("/healthz").status_code == 200
