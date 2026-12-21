from .. import config
from .base import AuthError, Fatal, PostData, PublishResult, Retryable, retry_after, send


class TelegramPublisher:
    channel = "telegram"

    def configured(self) -> bool:
        return bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)

    def _url(self, method: str) -> str:
        return f"{config.TELEGRAM_API_BASE}/bot{config.TELEGRAM_BOT_TOKEN}/{method}"

    def _raise_for(self, r, what: str):
        try:
            desc = r.json().get("description", r.text[:200])
        except Exception:
            desc = r.text[:200]
        code = r.status_code
        if code in (401, 403):
            raise AuthError(f"Telegram {what}: {code} {desc}")      # bad/revoked token, or bot removed from channel
        if code == 429:
            raise Retryable(f"Telegram rate limit: {desc}", retry_after(r))
        if code >= 500:
            raise Retryable(f"Telegram {code}: {desc}")
        raise Fatal(f"Telegram {what}: {code} {desc}")

    def check(self) -> str:
        if not self.configured():
            raise Fatal("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set")
        r = send("GET", self._url("getMe"), idempotent=True)
        if r.status_code != 200:
            self._raise_for(r, "getMe")
        name = r.json()["result"].get("username", "bot")
        r = send("GET", self._url("getChat"), params={"chat_id": config.TELEGRAM_CHAT_ID}, idempotent=True)
        if r.status_code != 200:
            self._raise_for(r, "getChat (is the bot an admin of the channel?)")
        return f"@{name} -> {r.json()['result'].get('title') or config.TELEGRAM_CHAT_ID}"

    def publish(self, post: PostData, save_progress=None) -> PublishResult:
        if not self.configured():
            raise Fatal("Telegram is not configured")
        if len(post.text) > 4096:
            raise Fatal("Message longer than Telegram's 4096 characters")
        r = send("POST", self._url("sendMessage"), json={"chat_id": config.TELEGRAM_CHAT_ID, "text": post.text})
        if r.status_code != 200:
            self._raise_for(r, "sendMessage")
        res = r.json()["result"]
        mid = str(res["message_id"])
        chat = config.TELEGRAM_CHAT_ID
        if chat.startswith("@"):
            url = f"https://t.me/{chat[1:]}/{mid}"
        elif chat.startswith("-100"):
            url = f"https://t.me/c/{chat[4:]}/{mid}"
        else:
            url = ""
        return PublishResult(mid, url)
