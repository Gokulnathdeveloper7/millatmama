"""Common types for publishers.

Error taxonomy decides what the scheduler does next:
  Retryable  - platform says "not done" (429, 5xx, could not connect). Safe to retry with backoff.
  Ambiguous  - request was sent but we never saw the answer. It MAY have posted. Never auto-retry; ask a human.
  AuthError  - token expired/revoked/lacks permission. Stop, alert, wait for reconnect.
  Fatal      - platform rejected the content or config. Retrying will not help.
"""
from dataclasses import dataclass, field

import httpx


class PublishError(Exception):
    retry_after: float | None = None


class Retryable(PublishError):
    def __init__(self, msg, retry_after=None):
        super().__init__(msg)
        self.retry_after = retry_after


class Ambiguous(PublishError):
    pass


class AuthError(PublishError):
    pass


class Fatal(PublishError):
    pass


@dataclass
class PostData:
    id: int
    channel: str
    subject: str
    body: str
    text: str                      # final rendered text (tracking link applied)
    progress: dict = field(default_factory=dict)


@dataclass
class PublishResult:
    platform_post_id: str
    url: str = ""
    detail: str = ""


TIMEOUT = httpx.Timeout(connect=5.0, read=25.0, write=10.0, pool=5.0)


def send(method: str, url: str, *, idempotent: bool = False, **kw) -> httpx.Response:
    """HTTP call that maps transport failures into our taxonomy."""
    try:
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.request(method, url, **kw)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
        raise Retryable(f"could not reach {httpx.URL(url).host}: {type(e).__name__}") from e
    except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.RemoteProtocolError, httpx.ReadError) as e:
        if idempotent:
            raise Retryable(f"no answer from {httpx.URL(url).host}: {type(e).__name__}") from e
        raise Ambiguous(f"request sent to {httpx.URL(url).host} but no answer ({type(e).__name__}); it may have posted") from e
    except httpx.HTTPError as e:
        raise Retryable(f"http error: {type(e).__name__}") from e


def retry_after(resp: httpx.Response, default: float = 30) -> float:
    try:
        return float(resp.headers.get("retry-after", default))
    except ValueError:
        return default
