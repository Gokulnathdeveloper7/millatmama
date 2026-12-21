"""A fake Telegram + LinkedIn + Resend, so failure behaviour can be tested without real accounts.

Control: state.queue[channel] = ["500", "ok"] gives one answer per write call, then state.default[channel].
Modes: ok | 500 | 401 | 403 | 429 | 422 | hang (records the post, then answers too late)
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.queue = {"telegram": [], "linkedin": [], "email": []}
            self.default = {"telegram": "ok", "linkedin": "ok", "email": "ok"}
            self.sent = {"telegram": [], "linkedin": [], "email": []}
            self.calls = []
            self.hang_seconds = 3

    def next_mode(self, ch):
        with self.lock:
            return self.queue[ch].pop(0) if self.queue[ch] else self.default[ch]


state = State()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _body(self):
        n = int(self.headers.get("content-length", 0) or 0)
        raw = self.rfile.read(n) if n else b""
        ct = self.headers.get("content-type", "")
        if raw and "json" in ct:
            return json.loads(raw)
        return raw.decode()

    def _send(self, code, obj=None, headers=None):
        data = json.dumps(obj if obj is not None else {}).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _fail(self, mode, ch):
        if mode == "500":
            return self._send(500, {"ok": False, "description": "Internal Server Error", "message": "boom"})
        if mode == "401":
            return self._send(401, {"ok": False, "description": "Unauthorized", "name": "invalid_api_key", "message": "bad token"})
        if mode == "403":
            return self._send(403, {"ok": False, "description": "Forbidden: bot is not a member of the channel chat"})
        if mode == "429":
            return self._send(429, {"ok": False, "description": "Too Many Requests"}, {"retry-after": "1"})
        if mode == "422":
            return self._send(422, {"message": "unprocessable", "name": "validation_error", "description": "bad content"})

    def do_GET(self):
        if self.path == "/_state":
            with state.lock:
                return self._send(200, {"sent": state.sent, "calls": len(state.calls)})
        state.calls.append(("GET", self.path))
        if "/getMe" in self.path:
            m = state.default["telegram"]
            return self._fail(m, "telegram") if m in ("401", "403") else self._send(200, {"ok": True, "result": {"username": "fakebot"}})
        if "/getChat" in self.path:
            return self._send(200, {"ok": True, "result": {"title": "Millet Mama Test"}})
        if self.path.startswith("/v2/userinfo"):
            if state.default["linkedin"] == "401":
                return self._fail("401", "linkedin")
            return self._send(200, {"sub": "abc123", "name": "Test Founder"})
        if self.path.startswith("/domains"):
            return self._send(401, {"name": "restricted_api_key", "message": "send only"})
        self._send(404)

    def do_POST(self):
        body = self._body()
        path = self.path
        state.calls.append(("POST", path))
        if "/sendMessage" in path:
            ch = "telegram"
            mode = state.next_mode(ch)
            if mode in ("500", "401", "403", "429", "422"):
                return self._fail(mode, ch)
            with state.lock:
                state.sent[ch].append(body)
                mid = len(state.sent[ch])
            if mode == "hang":
                time.sleep(state.hang_seconds)
            return self._send(200, {"ok": True, "result": {"message_id": mid}})
        if path.startswith("/rest/posts"):
            ch = "linkedin"
            mode = state.next_mode(ch)
            if mode in ("500", "401", "403", "429", "422"):
                return self._fail(mode, ch)
            with state.lock:
                state.sent[ch].append({"headers": dict(self.headers), "json": body})
                n = len(state.sent[ch])
            if mode == "hang":
                time.sleep(state.hang_seconds)
            return self._send(201, {}, {"x-restli-id": f"urn:li:share:{1000 + n}"})
        if path.startswith("/oauth/v2/accessToken"):
            return self._send(200, {"access_token": "fake-access", "expires_in": 5184000})
        if path.startswith("/emails/batch"):
            ch = "email"
            mode = state.next_mode(ch)
            if mode in ("500", "401", "403", "429", "422"):
                return self._fail(mode, ch)
            with state.lock:
                state.sent[ch].append({"key": self.headers.get("idempotency-key"), "n": len(body), "first": body[0] if body else None})
            return self._send(200, {"data": [{"id": f"em{i}"} for i in range(len(body))]})
        if path.startswith("/emails"):
            return self._send(200, {"id": "single"})
        self._send(404)


def start():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
