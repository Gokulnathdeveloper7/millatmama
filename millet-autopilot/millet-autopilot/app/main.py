import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import func, select

from . import config, scheduler
from .db import SessionLocal, init_db, utcnow
from .generator import make_post, product_rows
from .models import Alert, ChannelAccount, Click, Event, Metric, Pillar, Post, Subscriber, Topic
from .planner import plan_month
from .publishers import default_publishers
from .publishers import linkedin as li
from .publishers.base import AuthError, PublishError
from .render import email_sections, final_text, tracked_link
from .seed import add_subscriber, seed
from .validator import CHANNELS, validate

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("app")
_worker = None


@asynccontextmanager
async def lifespan(app):
    global _worker
    seed()
    if config.RUN_WORKER_IN_API:
        _worker = scheduler.Worker()
        _worker.start()
    yield
    if _worker:
        _worker.stop()


app = FastAPI(title="Millet Mama marketing autopilot", lifespan=lifespan)


def auth(x_app_password: str = Header(default="")):
    if config.APP_PASSWORD and not hmac.compare_digest(x_app_password, config.APP_PASSWORD):
        raise HTTPException(401, "Password needed")


api = APIRouter(prefix="/api", dependencies=[Depends(auth)])


# ------------------------------------------------------------------ helpers
def iso(dt):
    return dt.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z") if dt else None


def parse_dt(s: str | None):
    if not s:
        return None
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def post_dict(p: Post, detail=False, clicks=None) -> dict:
    d = {
        "id": p.id, "topic_id": p.topic_id, "topic": p.topic_text, "pillar": p.pillar, "channel": p.channel,
        "subject": p.subject, "body": p.body, "status": p.status, "approval_mode": p.approval_mode,
        "scheduled_at": iso(p.scheduled_at), "published_at": iso(p.published_at), "attempts": p.attempts,
        "next_attempt_at": iso(p.next_attempt_at), "last_error": p.last_error, "url": p.platform_url,
        "validation": json.loads(p.validation or "{}"), "generated_by": p.generated_by, "clicks": clicks,
    }
    if detail:
        d["preview"] = final_text(p) if p.channel != "email" else None
        d["sections"] = email_sections(p.body) if p.channel == "email" else None
    return d


def get_post(s, pid) -> Post:
    p = s.get(Post, pid)
    if not p:
        raise HTTPException(404, "No such post")
    return p


def revalidate(s, p: Post):
    res = validate(p.channel, p.body, p.subject, product_rows(s))
    p.validation = json.dumps(res.to_dict())
    return res


# ------------------------------------------------------------------ read
@api.get("/summary")
def summary():
    with SessionLocal() as s:
        counts = dict(s.execute(select(Post.status, func.count()).group_by(Post.status)).all())
        now = utcnow()
        upcoming = s.scalars(select(Post).where(Post.status.in_(["scheduled", "needs_approval"]), Post.scheduled_at >= now,
                                                Post.scheduled_at <= now + timedelta(days=7)).order_by(Post.scheduled_at))
        alerts = s.scalars(select(Alert).where(Alert.acknowledged.is_(False)).order_by(Alert.ts.desc()).limit(20))
        return {
            "counts": counts,
            "this_week": [post_dict(p) for p in upcoming],
            "alerts": [{"id": a.id, "level": a.level, "message": a.message, "ts": iso(a.ts)} for a in alerts],
            "needs_you": counts.get("needs_approval", 0) + counts.get("needs_attention", 0) + counts.get("needs_reconnect", 0) + counts.get("failed", 0),
        }


@api.get("/posts")
def list_posts(start: str | None = None, end: str | None = None, status: str | None = None, channel: str | None = None):
    with SessionLocal() as s:
        q = select(Post).order_by(Post.scheduled_at, Post.id).limit(500)
        if start:
            q = q.where(Post.scheduled_at >= parse_dt(start))
        if end:
            q = q.where(Post.scheduled_at < parse_dt(end))
        if status:
            q = q.where(Post.status.in_(status.split(",")))
        if channel:
            q = q.where(Post.channel == channel)
        return [post_dict(p) for p in s.scalars(q)]


@api.get("/posts/{pid}")
def one_post(pid: int):
    with SessionLocal() as s:
        p = get_post(s, pid)
        d = post_dict(p, detail=True, clicks=s.scalar(select(func.count()).select_from(Click).where(Click.post_id == pid)))
        d["events"] = [{"ts": iso(e.ts), "kind": e.kind, "detail": e.detail}
                       for e in s.scalars(select(Event).where(Event.post_id == pid).order_by(Event.id))]
        d["link"] = tracked_link(p.id, p.channel)
        return d


@api.get("/topics")
def topics():
    with SessionLocal() as s:
        used = {r[0]: r[1] for r in s.execute(select(Post.topic_id, func.count()).group_by(Post.topic_id)).all()}
        return {"topics": [{"id": t.id, "pillar": t.pillar, "topic": t.topic, "used": used.get(t.id, 0)} for t in s.scalars(select(Topic).order_by(Topic.id))],
                "pillars": [{"name": p.name, "share": p.share, "channels": p.channels.split(",")} for p in s.scalars(select(Pillar))]}


# ------------------------------------------------------------------ create / plan
class GenerateIn(BaseModel):
    topic_id: str | None = None
    custom_topic: str | None = None
    pillar: str | None = None
    channels: list[str]
    scheduled_at: str | None = None


@api.post("/generate")
def generate(body: GenerateIn):
    bad = [c for c in body.channels if c not in CHANNELS]
    if bad or not body.channels:
        raise HTTPException(400, f"Pick channels from {CHANNELS}")
    with SessionLocal() as s:
        if body.topic_id:
            t = s.get(Topic, body.topic_id)
            if not t:
                raise HTTPException(404, "Unknown topic")
            topic_text, pillar, tid = t.topic, t.pillar, t.id
        elif body.custom_topic and body.custom_topic.strip():
            topic_text, pillar, tid = body.custom_topic.strip()[:300], body.pillar or "Millet 101", None
            if not s.get(Pillar, pillar):
                raise HTTPException(400, "Unknown pillar")
        else:
            raise HTTPException(400, "Give a topic_id or custom_topic")
        when = parse_dt(body.scheduled_at)
        products = product_rows(s)
        posts = [make_post(s, topic_id=tid, topic_text=topic_text, pillar=pillar, channel=c, scheduled_at=when, products=products)
                 for c in body.channels]
        s.commit()
        return [post_dict(p, detail=True) for p in posts]


class PlanIn(BaseModel):
    year: int
    month: int
    generate: bool = True


@api.post("/plan")
def plan(body: PlanIn):
    if not 1 <= body.month <= 12:
        raise HTTPException(400, "bad month")
    with SessionLocal() as s:
        created = plan_month(s, body.year, body.month, generate=body.generate)
        return {"created": len(created), "auto_approved": sum(1 for p in created if p.approval_mode == "auto" and p.status == "scheduled")}


# ------------------------------------------------------------------ review actions
class EditIn(BaseModel):
    subject: str | None = None
    body: str | None = None
    scheduled_at: str | None = None


@api.patch("/posts/{pid}")
def edit(pid: int, body: EditIn):
    with SessionLocal() as s:
        p = get_post(s, pid)
        if p.status in ("publishing", "published"):
            raise HTTPException(409, "Already published or publishing; cannot edit")
        text_changed = (body.subject is not None and body.subject != p.subject) or (body.body is not None and body.body != p.body)
        if body.subject is not None:
            p.subject = body.subject[:200]
        if body.body is not None:
            p.body = body.body
        if body.scheduled_at:
            p.scheduled_at = parse_dt(body.scheduled_at)
            p.next_attempt_at = None
        res = revalidate(s, p)
        if text_changed and p.status in ("scheduled", "failed", "needs_attention", "needs_reconnect"):
            p.status, p.approval_mode = "needs_approval", "manual"     # an edited post is a new post: a human must re-approve
        s.add(Event(post_id=pid, kind="edited", detail="text" if text_changed else "time"))
        s.commit()
        return post_dict(p, detail=True)


class ApproveIn(BaseModel):
    scheduled_at: str | None = None


@api.post("/posts/{pid}/approve")
def approve(pid: int, body: ApproveIn):
    with SessionLocal() as s:
        p = get_post(s, pid)
        if p.status not in ("needs_approval", "rejected"):
            raise HTTPException(409, f"Cannot approve a post that is {p.status}")
        res = revalidate(s, p)
        if not res.ok:
            raise HTTPException(422, {"message": "Fix these brand-rule problems first", "errors": res.errors})
        when = parse_dt(body.scheduled_at) or p.scheduled_at or utcnow()
        p.scheduled_at = when
        p.status, p.approval_mode, p.attempts, p.next_attempt_at, p.last_error = "scheduled", "manual", 0, None, ""
        s.add(Event(post_id=pid, kind="approved", detail=f"for {iso(when)}"))
        warn = list(res.warnings)
        if p.channel == "telegram":
            near = s.scalar(select(func.count()).select_from(Post).where(
                Post.channel == "telegram", Post.id != pid, Post.status.in_(["scheduled", "published", "publishing"]),
                Post.scheduled_at > when - timedelta(days=7), Post.scheduled_at < when + timedelta(days=7)))
            if near:
                warn.append("Brand guide says Telegram at most once a week; another Telegram post is within 7 days.")
        s.commit()
        return {"post": post_dict(p, detail=True), "warnings": warn}


@api.post("/posts/{pid}/reject")
def reject(pid: int):
    with SessionLocal() as s:
        p = get_post(s, pid)
        if p.status in ("publishing", "published"):
            raise HTTPException(409, "Already published")
        p.status = "rejected"
        s.add(Event(post_id=pid, kind="rejected"))
        s.commit()
        return post_dict(p)


@api.post("/posts/{pid}/retry")
def retry(pid: int):
    with SessionLocal() as s:
        p = get_post(s, pid)
        if p.status not in ("failed", "needs_attention", "needs_reconnect"):
            raise HTTPException(409, f"Nothing to retry: post is {p.status}")
        if not validate(p.channel, p.body, p.subject, product_rows(s)).ok:
            raise HTTPException(422, "Post breaks brand rules; edit it first")
    scheduler.requeue(pid)
    return {"ok": True}


@api.post("/posts/{pid}/mark-published")
def mark_published(pid: int, url: str = ""):
    with SessionLocal() as s:
        p = get_post(s, pid)
        if p.status not in ("needs_attention", "failed"):
            raise HTTPException(409, "Only posts that need attention can be marked published")
        p.status, p.published_at, p.platform_url, p.last_error = "published", utcnow(), url[:400], ""
        s.add(Event(post_id=pid, kind="marked_published", detail="by a human"))
        s.commit()
        return post_dict(p)


# ------------------------------------------------------------------ channels, alerts
def channel_info(s, ch: str, pubs: dict) -> dict:
    acc = s.get(ChannelAccount, ch)
    configured = pubs[ch].configured()
    exp = acc.expires_at if acc else None
    status = acc.status if acc else "not_configured"
    if configured and status == "not_configured":
        status = "connected"
    if not configured:
        status = "not_configured" if status != "needs_reconnect" else status
    return {"channel": ch, "configured": configured, "status": status, "name": acc.display_name if acc else "",
            "expires_in_days": (exp - utcnow()).days if exp else None, "last_error": acc.last_error if acc else ""}


@api.get("/channels")
def channels():
    pubs = default_publishers()
    with SessionLocal() as s:
        out = [channel_info(s, c, pubs) for c in CHANNELS]
        out.append({"channel": "_subscribers", "count": s.scalar(select(func.count()).select_from(Subscriber).where(Subscriber.active.is_(True)))})
        return out


@api.get("/channels/linkedin/connect-url")
def linkedin_connect_url():
    if not (config.LINKEDIN_CLIENT_ID and config.LINKEDIN_CLIENT_SECRET):
        raise HTTPException(400, "Set LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET first")
    return {"url": li.authorize_url()}


@api.post("/channels/{ch}/check")
def check_channel(ch: str):
    pubs = default_publishers()
    if ch not in pubs:
        raise HTTPException(404)
    try:
        name = pubs[ch].check()
    except AuthError as e:
        scheduler.mark_channel(ch, "needs_reconnect", str(e))
        return JSONResponse({"ok": False, "error": str(e)}, status_code=200)
    except PublishError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=200)
    with SessionLocal() as s:
        acc = s.get(ChannelAccount, ch) or ChannelAccount(channel=ch)
        acc.status, acc.last_error = "connected", ""
        acc.display_name = acc.display_name or name
        s.merge(acc)
        s.commit()
    released = scheduler.release_channel(ch)
    return {"ok": True, "name": name, "released_posts": released}


@api.get("/alerts")
def alerts():
    with SessionLocal() as s:
        return [{"id": a.id, "level": a.level, "message": a.message, "ts": iso(a.ts), "acknowledged": a.acknowledged, "notified": a.notified}
                for a in s.scalars(select(Alert).order_by(Alert.ts.desc()).limit(50))]


@api.post("/alerts/{aid}/ack")
def ack(aid: int):
    with SessionLocal() as s:
        a = s.get(Alert, aid)
        if a:
            a.acknowledged = True
            s.commit()
    return {"ok": True}


class SubIn(BaseModel):
    email: str
    name: str = ""


@api.post("/subscribers")
def subscribe(body: SubIn):
    if "@" not in body.email:
        raise HTTPException(400, "bad email")
    return {"added": add_subscriber(body.email.strip(), body.name)}


@api.get("/results")
def results(days: int = 30):
    since = utcnow() - timedelta(days=days)
    with SessionLocal() as s:
        clicks = dict(s.execute(select(Click.post_id, func.count()).group_by(Click.post_id)).all())
        mets: dict[int, dict] = {}
        for pid, name, v in s.execute(select(Metric.post_id, Metric.name, func.sum(Metric.value)).group_by(Metric.post_id, Metric.name)).all():
            mets.setdefault(pid, {})[name] = int(v)
        rows = []
        for p in s.scalars(select(Post).where(Post.status.in_(["published", "failed", "needs_attention", "needs_reconnect"]),
                                              Post.scheduled_at >= since).order_by(Post.scheduled_at.desc())):
            d = post_dict(p, clicks=clicks.get(p.id, 0))
            d["metrics"] = mets.get(p.id, {})
            d["score"] = clicks.get(p.id, 0) * 3 + d["metrics"].get("opened", 0) + d["metrics"].get("clicked", 0) * 3
            rows.append(d)
        pub = [r for r in rows if r["status"] == "published"]
        by_pillar: dict[str, dict] = {}
        for r in pub:
            b = by_pillar.setdefault(r["pillar"], {"posts": 0, "clicks": 0})
            b["posts"] += 1
            b["clicks"] += r["clicks"] or 0
        return {"rows": rows, "top": sorted(pub, key=lambda r: -r["score"])[:5], "by_pillar": by_pillar,
                "note": "Clicks are counted by our own tracking link. LinkedIn and Telegram do not expose reach to this app's API access; email opens/clicks come from Resend webhooks."}


@app.post("/api/tick")
def tick_endpoint(x_cron_secret: str = Header(default="")):
    """For an external pinger (cron-job.org etc.) on hosts that sleep."""
    if not config.CRON_SECRET or not hmac.compare_digest(x_cron_secret, config.CRON_SECRET):
        raise HTTPException(401)
    return scheduler.tick()


app.include_router(api)


# ------------------------------------------------------------------ open routes (tracking, oauth, webhooks)
@app.get("/r/{pid}")
def click(pid: int):
    with SessionLocal() as s:
        p = s.get(Post, pid)
        if p:
            s.add(Click(post_id=pid))
            s.commit()
    utm = urlencode({"utm_source": p.channel if p else "x", "utm_medium": "social", "utm_campaign": f"post-{pid}"})
    return RedirectResponse(f"{config.SHOP_URL}?{utm}", status_code=302)


@app.get("/u/{token}", response_class=HTMLResponse)
def unsubscribe(token: str):
    with SessionLocal() as s:
        sub = s.scalar(select(Subscriber).where(Subscriber.token == token))
        if sub:
            sub.active = False
            s.commit()
    return "<body style='font-family:sans-serif;max-width:480px;margin:60px auto'><h2>You are unsubscribed.</h2><p>No more newsletters from Millet Mama.</p></body>"


@app.get("/auth/linkedin/callback", response_class=HTMLResponse)
def linkedin_callback(code: str = "", state: str = "", error: str = "", error_description: str = ""):
    if error or not code:
        return HTMLResponse(f"<p>LinkedIn did not connect: {error} {error_description}</p><p><a href='/'>Back</a></p>", status_code=400)
    try:
        name = li.complete_oauth(code, state)
    except PublishError as e:
        return HTMLResponse(f"<p>Could not connect LinkedIn: {e}</p><p><a href='/'>Back</a></p>", status_code=400)
    n = scheduler.release_channel("linkedin")
    return RedirectResponse(f"/?connected=linkedin&released={n}")


def _verify_svix(secret: str, h, raw: bytes) -> bool:
    try:
        key = base64.b64decode(secret.split("_", 1)[1])
        mid, ts, sigs = h["svix-id"], h["svix-timestamp"], h["svix-signature"]
        if abs(time.time() - int(ts)) > 300:
            return False
        expected = base64.b64encode(hmac.new(key, f"{mid}.{ts}.".encode() + raw, hashlib.sha256).digest()).decode()
        return any(hmac.compare_digest(expected, x.split(",", 1)[1]) for x in sigs.split() if x.startswith("v1,"))
    except Exception:
        return False


@app.post("/webhooks/resend")
async def resend_webhook(request: Request):
    raw = await request.body()
    if not config.RESEND_WEBHOOK_SECRET or not _verify_svix(config.RESEND_WEBHOOK_SECRET, request.headers, raw):
        raise HTTPException(401, "bad signature")
    ev = json.loads(raw)
    kind = ev.get("type", "").removeprefix("email.")
    data = ev.get("data", {})
    tags = data.get("tags", {})
    if isinstance(tags, list):
        tags = {t.get("name"): t.get("value") for t in tags}
    pid = tags.get("post_id")
    with SessionLocal() as s:
        if pid and str(pid).isdigit() and s.get(Post, int(pid)):
            s.add(Metric(post_id=int(pid), name=kind))
        if kind in ("bounced", "complained"):
            for addr in data.get("to", []):
                sub = s.scalar(select(Subscriber).where(Subscriber.email == str(addr).lower()))
                if sub:
                    sub.active = False
        s.commit()
    return {"ok": True}


@app.get("/healthz")
def healthz():
    return {"ok": True, "worker": bool(_worker and _worker.is_alive())}


@app.get("/")
def index():
    return FileResponse(Path(__file__).resolve().parent.parent / "static" / "index.html")


app.mount("/static", StaticFiles(directory=Path(__file__).resolve().parent.parent / "static"), name="static")
