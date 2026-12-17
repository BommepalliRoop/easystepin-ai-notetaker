"""A separate copy of the app for testing: its own Postgres, made-up data, stand-in services, no outside calls.

  8200  as it is: sign in yourself          8201  already signed in as the admin (Aman, alpha.test)
                                            8202  already signed in as a member (Priya, alpha.test)
Always open it as 127.0.0.1, never localhost: cookies are per host, and the app on localhost:8000 uses the same cookie.
"""
import base64
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QA = Path.home() / ".cache/easystepin-qa"  # not in the project: Postgres can't start from a path with a space
DATA, MAIL = QA / "data", QA / "mail"
PORT = 8200
if "--fresh" in sys.argv:
    shutil.rmtree(DATA, ignore_errors=True)
    shutil.rmtree(MAIL, ignore_errors=True)
DATA.mkdir(parents=True, exist_ok=True), MAIL.mkdir(exist_ok=True)
sys.path.insert(0, str(ROOT / "backend"))

import pgserver  # noqa: E402

pg = pgserver.get_server(str(DATA / "pg"), cleanup_mode="stop")
uri = pg.get_uri()
assert "host=" in uri and "5432" not in uri and "localhost" not in uri, "not the embedded database"
NOTETAKER = os.environ.get("QA_NOTETAKER", "on") == "on"
for k in list(os.environ):  # nothing from this shell may reach the app
    if re.search(r"KEY|TOKEN|SECRET|ANTHROPIC|OPENAI|DATABASE|SMTP|RECALL|ZOOM|GOOGLE|MICROSOFT", k):
        del os.environ[k]
os.environ.update({
    "ENV_FILE": os.devnull, "ENV": "development", "BASE_URL": f"http://127.0.0.1:{PORT}",
    "DATABASE_URL": uri.replace("postgresql://", "postgresql+psycopg://"),
    "STT_PROVIDER": "fake", "EMBED_MODEL": "fake", "LLM_EXTRACT": "fake:fake", "LLM_ESCALATE": "fake:fake",
    "LLM_QA": "fake:fake", "DEV_LOGIN": "true", "STORAGE_DIR": str(DATA / "audio"),
    "SMTP_HOST": "stand-in", "SMTP_FROM": "EasyStepIn Notes <notes@alpha.test>",
    "SECRET_KEY": "qa-only-secret-key-qa-only-secret-key", "FERNET_KEY": base64.urlsafe_b64encode(b"q" * 32).decode(),
    "BOOTSTRAP_ADMINS": "aman@alpha.test,olga@beta.test", "RECALL_API_KEY": "stand-in" if NOTETAKER else "",
    "RECALL_WEBHOOK_SECRET": "whsec_" + base64.b64encode(b"qa-webhook-secret-123").decode(),
    "OWN_AI_SERVERS": "http://127.0.0.1:8299/v1",
})

# ---------------------------------------------------------------- no outside calls: refused and written down
_real = socket.getaddrinfo


def _look_up(host, *a, **kw):
    h = host.decode() if isinstance(host, bytes) else host
    if h in ("localhost", "127.0.0.1", "::1", None):
        return _real(host, *a, **kw)
    with open(QA / "outside_calls.log", "a") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {h}\n")
    raise OSError(f"the test copy may not call {h}")


socket.getaddrinfo = _look_up

import app.config as config  # noqa: E402

config.WEB = QA / "dist"  # built by start.sh, so web/dist stays as it is

import uvicorn  # noqa: E402

from app import ai, integrations, stt, worker  # noqa: E402
from app.main import app  # noqa: E402

src = (ROOT / "scripts/demo.py").read_text()
exec(src[src.index("REF = "):src.index("def run_worker")], globals())  # its canned transcript, notes and answers

# ---------------------------------------------------------------- stand-in services


def _recall(method, path, **kw):
    if not config.settings().recall_api_key:
        raise integrations.NotSetUp("The meeting notetaker isn't set up yet: an administrator needs to add its key. "
                                    "Until then, upload a recording of the meeting.")
    return {"id": f"bot-{uuid.uuid4().hex[:8]}"} if method == "POST" and path == "/bot/" else {}


class Mail:
    """Instead of an SMTP server: every email is kept as a file."""

    def __init__(self, *a, **kw): pass
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def starttls(self): pass
    def login(self, *a): pass

    def send_message(self, msg):
        (MAIL / f"{time.time():.3f}.eml").write_bytes(bytes(msg))


integrations._recall = _recall
integrations.smtplib.SMTP = Mail
integrations._token = lambda provider, refresh, scope="": ("stand-in", None)
integrations.create_event = lambda provider, access, title, start, minutes, attendees: {
    "external_id": uuid.uuid4().hex, "join_url": f"https://teams.microsoft.com/l/meetup-join/{uuid.uuid4().hex}"}


class SignedIn:
    """The app with one person's session already there, for tools that can't sign in."""

    def __init__(self, email):
        self.email, self.cookie = email, None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await app(scope, receive, send)
        if scope["type"] == "http" and not any(k == b"cookie" for k, _ in scope["headers"]):
            scope = {**scope, "headers": [*scope["headers"], (b"cookie", self.cookie)]}
        await app(scope, receive, send)


def serve(target, port):
    server = uvicorn.Server(uvicorn.Config(target, host="127.0.0.1", port=port, log_level="info", lifespan="on"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.1)
    return server


if __name__ == "__main__":
    import httpx
    serve(app, PORT)
    import seed
    seed.fill(f"http://127.0.0.1:{PORT}")
    integrations.list_events = seed.events_of
    threading.Thread(target=worker.main, daemon=True).start()
    for email, port in (("aman@alpha.test", 8201), ("priya@alpha.test", 8202)):
        front = SignedIn(email)
        r = httpx.post(f"http://127.0.0.1:{PORT}/auth/dev-login", json={"email": email}, headers={"x-requested-with": "esn"})
        front.cookie = r.headers["set-cookie"].split(";")[0].encode()
        serve(front, port)
    seed.connect_calendar()
    print("READY", flush=True)
    while True:
        time.sleep(3600)
