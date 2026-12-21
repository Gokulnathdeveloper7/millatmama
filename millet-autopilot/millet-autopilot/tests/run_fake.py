"""Run the fake Telegram/LinkedIn/Resend on a fixed port for manual demos: python -m tests.run_fake 9100"""
import sys
import time
from http.server import ThreadingHTTPServer

from tests.fake_platform import H

port = int(sys.argv[1]) if len(sys.argv) > 1 else 9100
print(f"fake platforms on :{port}", flush=True)
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
