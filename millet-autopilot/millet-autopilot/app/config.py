"""All configuration comes from environment variables. No secret is ever hard-coded."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data"))
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'autopilot.db'}")

# --- app access -------------------------------------------------------------
APP_PASSWORD = os.getenv("APP_PASSWORD", "")          # empty = open (local dev only)
CRON_SECRET = os.getenv("CRON_SECRET", "")            # protects /api/tick for external pingers
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")  # e.g. https://millet.example.com
SHOP_URL = os.getenv("SHOP_URL", "https://milletmama.example.com")
TOKEN_ENC_KEY = os.getenv("TOKEN_ENC_KEY", "")        # Fernet key, encrypts tokens stored in DB

# --- worker -----------------------------------------------------------------
RUN_WORKER_IN_API = os.getenv("RUN_WORKER_IN_API", "true").lower() == "true"
TICK_SECONDS = int(os.getenv("TICK_SECONDS", "20"))
MAX_ATTEMPTS = int(os.getenv("MAX_ATTEMPTS", "3"))
RETRY_BACKOFF_SECONDS = [int(x) for x in os.getenv("RETRY_BACKOFF_SECONDS", "60,300,900").split(",")]
STUCK_AFTER_SECONDS = int(os.getenv("STUCK_AFTER_SECONDS", "300"))
MAX_LATE_HOURS = int(os.getenv("MAX_LATE_HOURS", "12"))  # older than this = needs a human, not a silent late post
AUTO_APPROVE = os.getenv("AUTO_APPROVE", "true").lower() == "true"

# --- channels ---------------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")          # e.g. @millet_mama_test
TELEGRAM_API_BASE = os.getenv("TELEGRAM_API_BASE", "https://api.telegram.org")
ALERT_TELEGRAM_CHAT_ID = os.getenv("ALERT_TELEGRAM_CHAT_ID", "")  # founder's private chat with the bot

LINKEDIN_CLIENT_ID = os.getenv("LINKEDIN_CLIENT_ID", "")
LINKEDIN_CLIENT_SECRET = os.getenv("LINKEDIN_CLIENT_SECRET", "")
LINKEDIN_REDIRECT_URI = os.getenv("LINKEDIN_REDIRECT_URI", "http://localhost:8000/auth/linkedin/callback")
LINKEDIN_API_BASE = os.getenv("LINKEDIN_API_BASE", "https://api.linkedin.com")
LINKEDIN_OAUTH_BASE = os.getenv("LINKEDIN_OAUTH_BASE", "https://www.linkedin.com")
# 202511 was sunset on 16 Nov 2026. Check the LinkedIn docs for the newest active version.
LINKEDIN_API_VERSION = os.getenv("LINKEDIN_API_VERSION", "202610")
LINKEDIN_WARN_DAYS = int(os.getenv("LINKEDIN_WARN_DAYS", "7"))

RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
RESEND_API_BASE = os.getenv("RESEND_API_BASE", "https://api.resend.com")
EMAIL_FROM = os.getenv("EMAIL_FROM", "Millet Mama <onboarding@resend.dev>")
RESEND_WEBHOOK_SECRET = os.getenv("RESEND_WEBHOOK_SECRET", "")
ALERT_EMAIL = os.getenv("ALERT_EMAIL", "")

# --- AI ---------------------------------------------------------------------
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5")

# --- business rules ---------------------------------------------------------
LAUNCH_DATE = os.getenv("LAUNCH_DATE", "2027-01-15")   # Ragi Choco Cookies
EXTRA_COMPETITORS = [c.strip() for c in os.getenv("EXTRA_COMPETITORS", "").split(",") if c.strip()]
