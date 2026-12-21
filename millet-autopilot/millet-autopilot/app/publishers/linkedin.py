"""LinkedIn: 'Share on LinkedIn' product, scope w_member_social, posts as the member who connected.

Tokens last 60 days and programmatic refresh is for approved partners only, so the app tracks expiry,
warns before it happens, and the founder re-connects with one click (see /auth/linkedin/start).
"""
import re
import secrets
from datetime import timedelta
from urllib.parse import urlencode

from .. import config, crypto
from ..db import SessionLocal, utcnow
from ..models import ChannelAccount
from .base import AuthError, Fatal, PostData, PublishResult, Retryable, retry_after, send

SCOPES = "openid profile w_member_social"
_states: dict[str, float] = {}

# LinkedIn "little text" format: these characters must be escaped or the post is silently truncated.
_RESERVED = re.compile(r"([\\|{}@\[\]()<>*_~])")


def escape_commentary(text: str) -> str:
    return _RESERVED.sub(r"\\\1", text)           # '#' is left alone so #hashtags work


def authorize_url() -> str:
    state = secrets.token_urlsafe(16)
    _states[state] = utcnow().timestamp()
    q = urlencode({"response_type": "code", "client_id": config.LINKEDIN_CLIENT_ID,
                   "redirect_uri": config.LINKEDIN_REDIRECT_URI, "state": state, "scope": SCOPES})
    return f"{config.LINKEDIN_OAUTH_BASE}/oauth/v2/authorization?{q}"


def complete_oauth(code: str, state: str) -> str:
    ts = _states.pop(state, None)
    if ts is None or utcnow().timestamp() - ts > 600:
        raise Fatal("OAuth state is invalid or expired. Start the connection again.")
    r = send("POST", f"{config.LINKEDIN_OAUTH_BASE}/oauth/v2/accessToken", idempotent=True,
             data={"grant_type": "authorization_code", "code": code, "redirect_uri": config.LINKEDIN_REDIRECT_URI,
                   "client_id": config.LINKEDIN_CLIENT_ID, "client_secret": config.LINKEDIN_CLIENT_SECRET})
    if r.status_code != 200:
        raise Fatal(f"LinkedIn token exchange failed: {r.status_code} {r.text[:200]}")
    tok = r.json()
    access = tok["access_token"]
    ui = send("GET", f"{config.LINKEDIN_API_BASE}/v2/userinfo", idempotent=True, headers={"Authorization": f"Bearer {access}"})
    if ui.status_code != 200:
        raise Fatal(f"LinkedIn userinfo failed: {ui.status_code}")
    info = ui.json()
    with SessionLocal() as s:
        acc = s.get(ChannelAccount, "linkedin") or ChannelAccount(channel="linkedin")
        acc.enc_token = crypto.encrypt(access)
        acc.expires_at = utcnow() + timedelta(seconds=int(tok.get("expires_in", 5184000)))
        acc.external_id = info["sub"]
        acc.display_name = info.get("name", "")
        acc.status = "connected"
        acc.last_error = ""
        s.merge(acc)
        s.commit()
    return acc.display_name


class LinkedInPublisher:
    channel = "linkedin"

    def configured(self) -> bool:
        with SessionLocal() as s:
            acc = s.get(ChannelAccount, "linkedin")
            return bool(acc and acc.enc_token)

    def _account(self):
        with SessionLocal() as s:
            acc = s.get(ChannelAccount, "linkedin")
        if not acc or not acc.enc_token:
            raise AuthError("LinkedIn is not connected. Click Connect LinkedIn.")
        if acc.expires_at and acc.expires_at <= utcnow():
            raise AuthError("LinkedIn access token has expired. Reconnect LinkedIn.")
        try:
            return crypto.decrypt(acc.enc_token), acc.external_id
        except ValueError as e:
            raise AuthError(str(e))

    def _headers(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}", "LinkedIn-Version": config.LINKEDIN_API_VERSION,
                "X-Restli-Protocol-Version": "2.0.0", "Content-Type": "application/json"}

    def _raise_for(self, r, what: str):
        body = r.text[:300]
        code = r.status_code
        if code == 401:
            raise AuthError(f"LinkedIn {what}: 401 token invalid, expired or revoked")
        if code == 403:
            raise AuthError(f"LinkedIn {what}: 403 access denied (check the 'Share on LinkedIn' product and w_member_social scope)")
        if code == 426 or "NONEXISTENT_VERSION" in body:
            raise Fatal(f"LinkedIn API version {config.LINKEDIN_API_VERSION} is not active. Set LINKEDIN_API_VERSION to a current one.")
        if code in (409, 429) or code >= 500:
            raise Retryable(f"LinkedIn {what}: {code} {body}", retry_after(r) if code == 429 else None)
        raise Fatal(f"LinkedIn {what}: {code} {body}")

    def check(self) -> str:
        token, _ = self._account()
        r = send("GET", f"{config.LINKEDIN_API_BASE}/v2/userinfo", idempotent=True, headers={"Authorization": f"Bearer {token}"})
        if r.status_code != 200:
            self._raise_for(r, "userinfo")
        return r.json().get("name", "member")

    def publish(self, post: PostData, save_progress=None) -> PublishResult:
        token, person = self._account()
        payload = {
            "author": f"urn:li:person:{person}",
            "commentary": escape_commentary(post.text),
            "visibility": "PUBLIC",
            "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }
        r = send("POST", f"{config.LINKEDIN_API_BASE}/rest/posts", headers=self._headers(token), json=payload)
        if r.status_code not in (200, 201):
            self._raise_for(r, "create post")
        urn = r.headers.get("x-restli-id", "")
        return PublishResult(urn, f"https://www.linkedin.com/feed/update/{urn}/" if urn else "")


def days_until_expiry() -> int | None:
    with SessionLocal() as s:
        acc = s.get(ChannelAccount, "linkedin")
    if not acc or not acc.expires_at:
        return None
    return (acc.expires_at - utcnow()).days
