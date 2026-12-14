"""Tests run against a real embedded Postgres 16 + pgvector (pgserver) and offline fake AI providers."""
import base64
import json
import os
import socket
import subprocess
import tempfile
import uuid
from pathlib import Path

import httpx
import pytest

_tmp = Path(tempfile.mkdtemp(prefix="esn-test-"))
import pgserver  # noqa: E402

_pg = pgserver.get_server(str(_tmp / "pg"), cleanup_mode="stop")
_uri = _pg.get_uri()  # postgresql://postgres:@/postgres?host=/tmp/...
os.environ.update({
    "ENV_FILE": os.devnull,  # never read the real .env: no real keys, accounts or mail
    "DATABASE_URL": _uri.replace("postgresql://", "postgresql+psycopg://"),
    "STT_PROVIDER": "fake", "EMBED_MODEL": "fake", "LLM_EXTRACT": "fake:fake", "LLM_ESCALATE": "fake:fake",
    "LLM_QA": "fake:fake", "DEV_LOGIN": "true", "STORAGE_DIR": str(_tmp / "audio"), "SMTP_HOST": "",
    "SECRET_KEY": "test-secret-key-test-secret-key-123",
    "FERNET_KEY": base64.urlsafe_b64encode(b"t" * 32).decode(),
})

from fastapi.testclient import TestClient  # noqa: E402

from app import ai, main, stt  # noqa: E402
from app.main import app  # noqa: E402
from app.models import SessionLocal  # noqa: E402


@pytest.fixture(scope="session")
def tmp():
    return _tmp


@pytest.fixture(scope="session")
def wav(tmp) -> Path:
    """3 s tone, 6 s silence, 3 s tone."""
    p = tmp / "sample.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=6", "-f", "lavfi",
                    "-i", "sine=frequency=660:duration=3", "-filter_complex",
                    "[0:a]aresample=16000,aformat=channel_layouts=mono[a];[2:a]aresample=16000,"
                    "aformat=channel_layouts=mono[c];[a][1:a][c]concat=n=3:v=0:a=1", str(p)], check=True)
    return p


@pytest.fixture
def db():
    s = SessionLocal()()
    yield s
    s.close()


def login(email: str, name: str = "") -> TestClient:
    c = TestClient(app)
    c.headers["x-requested-with"] = "esn"
    c.__enter__()
    r = c.post("/auth/dev-login", json={"email": email, "name": name})
    assert r.status_code == 200, r.text
    return c


def send(c: TestClient, data: bytes, name: str = "standup.wav", piece: int = 4 << 20, **form):
    """Upload a recording the way the browser does: in pieces, then create the meeting."""
    key, at = uuid.uuid4().hex, 0
    while at < len(data):
        r = c.put(f"/api/uploads/{key}?at={at}", content=data[at:at + piece])
        assert r.status_code == 200, r.text
        at = r.json()["size"]
    return c.post("/api/meetings", json={"upload": key, "filename": name, "size": len(data), "consent": True, **form})


@pytest.fixture(autouse=True)
def _no_outside_calls(monkeypatch):
    """Refuse and report them: the worker catches network errors, so a test could call a real service unnoticed."""
    tried, real = [], socket.getaddrinfo

    def look_up(host, *a, **kw):
        if host in ("localhost", "127.0.0.1", "::1", None):
            return real(host, *a, **kw)
        tried.append(host)
        raise OSError(f"tests may not call {host}")
    monkeypatch.setattr(socket, "getaddrinfo", look_up)
    yield
    assert not tried, f"this test tried to call {set(tried)}"


@pytest.fixture(autouse=True)
def _reset_fakes():
    main._hits.clear()  # the suite uploads more in a minute than a person may
    yield
    ai.fake_responder = lambda s, u, sc: {}
    stt.fake_segments, stt.fake_confidence = [], None


def fake_service(monkeypatch, answer) -> list[httpx.Request]:
    """Every call to an AI service in OpenAI's format goes to answer(request, body) instead. Returns the requests."""
    import openai
    seen = []

    def handle(request):
        seen.append(request)
        return answer(request, json.loads(request.content))
    http = httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(ai, "_openai", lambda url, key: openai.OpenAI(api_key=key, base_url=url, max_retries=0,
                                                                      http_client=http))
    return seen


def chat(content: str, **usage) -> httpx.Response:
    """An answer in OpenAI's format."""
    return httpx.Response(200, json={
        "id": "c1", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100_000, "completion_tokens": 10, "total_tokens": 100_010} | usage})  # read it all
