import os
import tempfile

import pytest
from cryptography.fernet import Fernet

from tests import fake_platform

_tmp = tempfile.mkdtemp()
_srv, _base = fake_platform.start()

os.environ.update({
    "DATABASE_URL": f"sqlite:///{_tmp}/test.db",
    "TELEGRAM_BOT_TOKEN": "123:TEST", "TELEGRAM_CHAT_ID": "@millet_test", "TELEGRAM_API_BASE": _base,
    "LINKEDIN_CLIENT_ID": "cid", "LINKEDIN_CLIENT_SECRET": "sec", "LINKEDIN_API_BASE": _base, "LINKEDIN_OAUTH_BASE": _base,
    "RESEND_API_KEY": "re_test", "RESEND_API_BASE": _base, "RESEND_WEBHOOK_SECRET": "whsec_" + "dGVzdC1zZWNyZXQtMTIzNDU2Nzg5MA==",
    "TOKEN_ENC_KEY": Fernet.generate_key().decode(),
    "RUN_WORKER_IN_API": "false", "ANTHROPIC_API_KEY": "", "APP_PASSWORD": "",
    "PUBLIC_BASE_URL": "https://autopilot.test", "SHOP_URL": "https://shop.test",
    "RETRY_BACKOFF_SECONDS": "60,300,900", "STUCK_AFTER_SECONDS": "300",
})

import httpx  # noqa: E402

from app import db, models, seed  # noqa: E402
from app.publishers import base  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    db.Base.metadata.drop_all(db.engine)
    seed.seed()
    fake_platform.state.reset()
    # short timeouts so the "no answer" drill takes 1s, not 25s
    monkeypatch.setattr(base, "TIMEOUT", httpx.Timeout(connect=2.0, read=1.0, write=2.0, pool=2.0))
    from app.publishers import linkedin
    linkedin._states.clear()
    yield


@pytest.fixture
def platform():
    return fake_platform.state


@pytest.fixture
def mk():
    """Factory: create a scheduled post."""
    from datetime import timedelta
    from app.db import SessionLocal, utcnow

    def _mk(channel="telegram", body="Snack-time ka scene sorted. Ragi Chips, baked and crunchy.", subject="", minutes_ago=1,
            status="scheduled", pillar="Snack moments"):
        with SessionLocal() as s:
            p = models.Post(channel=channel, body=body, subject=subject, pillar=pillar, topic_text="t", status=status,
                            scheduled_at=utcnow() - timedelta(minutes=minutes_ago), validation="{}")
            s.add(p)
            s.commit()
            return p.id
    return _mk


def get(pid):
    with db.SessionLocal() as s:
        return s.get(models.Post, pid)
