"""Newsletter via Resend. Resend supports Idempotency-Key, so every call here is safe to retry."""
from sqlalchemy import select

from .. import config
from ..db import SessionLocal
from ..models import Subscriber
from ..render import email_parts
from .base import AuthError, Fatal, PostData, PublishResult, Retryable, retry_after, send

CHUNK = 100   # Resend batch limit


class EmailPublisher:
    channel = "email"

    def configured(self) -> bool:
        return bool(config.RESEND_API_KEY)

    def _headers(self, key: str | None = None) -> dict:
        h = {"Authorization": f"Bearer {config.RESEND_API_KEY}", "Content-Type": "application/json"}
        if key:
            h["Idempotency-Key"] = key
        return h

    def _raise_for(self, r, what: str):
        try:
            j = r.json()
            name, msg = j.get("name", ""), j.get("message", r.text[:200])
        except Exception:
            name, msg = "", r.text[:200]
        c = r.status_code
        if c == 401 or (c == 403 and name in ("invalid_api_key", "restricted_api_key")):
            raise AuthError(f"Resend {what}: {c} {name} {msg}")
        if c == 429 or c >= 500 or c == 409 and name == "concurrent_idempotent_requests":
            raise Retryable(f"Resend {what}: {c} {name} {msg}", retry_after(r) if c == 429 else None)
        raise Fatal(f"Resend {what}: {c} {name} {msg}")

    def check(self) -> str:
        if not self.configured():
            raise Fatal("RESEND_API_KEY not set")
        r = send("GET", f"{config.RESEND_API_BASE}/domains", idempotent=True, headers=self._headers())
        if r.status_code == 200:
            return "Resend"
        try:
            if r.json().get("name") == "restricted_api_key":   # send-only key: valid, just can't list domains
                return "Resend (send-only key)"
        except Exception:
            pass
        self._raise_for(r, "domains")

    def publish(self, post: PostData, save_progress=None) -> PublishResult:
        if not self.configured():
            raise Fatal("Email is not configured")
        with SessionLocal() as s:
            subs = list(s.scalars(select(Subscriber).where(Subscriber.active.is_(True)).order_by(Subscriber.id)))
        if not subs:
            raise Fatal("No active subscribers")
        done = int(post.progress.get("chunks_done", 0))
        ids = list(post.progress.get("ids", []))
        total_chunks = (len(subs) + CHUNK - 1) // CHUNK
        for n in range(done, total_chunks):
            chunk = subs[n * CHUNK:(n + 1) * CHUNK]
            msgs = []
            for sub in chunk:
                unsub = f"{config.PUBLIC_BASE_URL or 'http://localhost:8000'}/u/{sub.token}"
                html_body, text_body = email_parts(_Shim(post), unsub)
                msgs.append({"from": config.EMAIL_FROM, "to": [sub.email], "subject": post.subject,
                             "html": html_body, "text": text_body,
                             "tags": [{"name": "post_id", "value": str(post.id)}],
                             "headers": {"List-Unsubscribe": f"<{unsub}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}})
            r = send("POST", f"{config.RESEND_API_BASE}/emails/batch", idempotent=True,
                     headers=self._headers(f"post-{post.id}-chunk-{n}"), json=msgs)
            if r.status_code != 200:
                self._raise_for(r, "batch send")
            ids += [d.get("id", "") for d in r.json().get("data", [])]
            if save_progress:
                save_progress({"chunks_done": n + 1, "ids": ids[-50:]})
        return PublishResult(ids[0] if ids else "", detail=f"sent to {len(subs)} subscribers")


class _Shim:
    """email_parts() wants an object with id/body."""
    def __init__(self, p: PostData):
        self.id, self.body, self.channel = p.id, p.body, "email"
