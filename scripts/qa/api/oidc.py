"""Sign-in against a pretend Microsoft/Google on this Mac, through the app's real sign-in library.
Run: PYTHONPATH=backend/tests:backend .venv/bin/python -m pytest -p conftest --rootdir . scripts/qa/api/oidc.py -q -s"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from authlib.integrations.starlette_client import OAuth
from authlib.jose import JsonWebKey, jwt
from conftest import app
from fastapi.testclient import TestClient

from app import security
from app.models import init_db

KEY = JsonWebKey.generate_key("RSA", 2048, {"kid": "k1"}, is_private=True)
OTHER = JsonWebKey.generate_key("RSA", 2048, {"kid": "k1"}, is_private=True)
TID = "11111111-2222-3333-4444-555555555555"
reply = {}  # what the pretend provider's token endpoint answers next
import os
RAISE = bool(os.environ.get("RAISE"))


class IdP(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, body, code=200):
        out = json.dumps(body).encode()
        self.send_response(code); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(out)))
        self.end_headers(); self.wfile.write(out)

    def do_GET(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        if self.path.endswith("openid-configuration"):
            tenant = self.path.split("/")[1]
            self.send({"issuer": f"{base}/{{tenantid}}/v2.0" if tenant == "organizations" else f"{base}/{tenant}/v2.0",
                       "authorization_endpoint": f"{base}/authorize", "token_endpoint": f"{base}/token", "jwks_uri": f"{base}/keys",
                       "id_token_signing_alg_values_supported": ["RS256"]})
        else:
            self.send({"keys": [KEY.as_dict(is_private=False)]})

    def do_POST(self):
        self.send(reply["body"], reply.get("code", 200))


srv = HTTPServer(("127.0.0.1", 0), IdP)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"


def flow(monkeypatch, provider="microsoft", tenant=TID, key=KEY, alg="RS256", state=None, token=None, **claims):
    """Start signing in, let the pretend provider answer, come back. Returns where the browser lands, and who is signed in."""
    o = OAuth()
    o.register(provider, client_id="our-app", client_secret="made-up", server_metadata_url=f"{BASE}/{tenant}/v2.0/.well-known/openid-configuration",
               client_kwargs={"scope": "openid email profile"})
    monkeypatch.setattr(security, "oauth", lambda: o)
    c = TestClient(app, raise_server_exceptions=RAISE)
    r = c.get(f"/auth/login/{provider}", follow_redirects=False)
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    now = int(time.time())
    body = {"iss": f"{BASE}/{TID}/v2.0", "aud": "our-app", "sub": "s1", "tid": TID, "iat": now, "nbf": now, "exp": now + 3600, "nonce": q["nonce"],
            "email": "nisha@gamma.test", "email_verified": True, "name": "Nisha Rao"} | claims
    body = {k: v for k, v in body.items() if v is not None}
    if token is None:
        if alg == "none":
            import base64
            b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
            token = f"{b({'alg': 'none', 'typ': 'JWT'})}.{b(body)}."
        elif alg == "HS256":
            import base64, hashlib, hmac
            b = lambda d: base64.urlsafe_b64encode(d).rstrip(b"=").decode()
            head = b(json.dumps({"alg": "HS256", "kid": "k1"}).encode()) + "." + b(json.dumps(body).encode())
            token = head + "." + b(hmac.new(key, head.encode(), hashlib.sha256).digest())
        else:
            token = jwt.encode({"alg": alg, "kid": "k1"}, body, key).decode()
    reply["body"] = {"access_token": "a", "token_type": "Bearer", "expires_in": 3600, "id_token": token} if token else {"access_token": "a", "token_type": "Bearer"}
    r = c.get(f"/auth/callback/{provider}?code=abc&state={q['state'] if state is None else state}", follow_redirects=False)
    me = c.get("/api/me")
    return r.status_code, r.headers.get("location"), me.json().get("email") if me.status_code == 200 else None


def show(label, got, good):
    print(f"{'ok  ' if good else 'FAIL'} {label}: answer {got[0]}, lands on {got[1]}, signed in as {got[2]}")
    return good


def test_all(monkeypatch):
    init_db()
    f = lambda **kw: flow(monkeypatch, **kw)
    print()
    r = f(); assert show("a correct Microsoft sign-in", r, r[1] == "/" and r[2] == "nisha@gamma.test")
    r = f(provider="google"); assert show("a correct Google sign-in", r, r[1] == "/" and r[2] == "nisha@gamma.test")
    refused = {  # none may sign anybody in; each should land on the sign-in page with a reason
        "a token from another issuer": dict(iss="https://evil.example/v2.0"), "a token made for another app": dict(aud="someone-else"),
        "a token with another nonce (replayed)": dict(nonce="old"), "a token without a nonce": dict(nonce=None), "an expired token": dict(exp=1000, iat=900, nbf=900),
        "a token not valid yet": dict(nbf=int(time.time()) + 9000), "an unsigned token": dict(alg="none"), "a token signed with another key": dict(key=OTHER),
        "a token signed with the public key as a password": dict(alg="HS256", key=KEY.as_pem(is_private=False)), "a token signed with a guessable secret": dict(alg="HS256", key=b"made-up"),
        "rubbish instead of a token": dict(token="abc.def.ghi"), "no token at all": dict(token=""), "another tab's state": dict(state="wrong"), "an empty state": dict(state=""),
        "no email": dict(email=None), "Google: an unverified address": dict(provider="google", email_verified=False), "Google: no word on verification": dict(provider="google", email_verified=None),
    }
    bad = []
    for label, kw in refused.items():
        r = f(**kw)
        if not show(label, r, r[2] is None and r[0] in (302, 307) and (r[1] or "").startswith("/?signin=")):
            bad.append((label, r))
    r = f(tenant="organizations"); print(f"note Microsoft with the tenant left at 'organizations', a correct token: answer {r[0]}, lands on {r[1]}, signed in as {r[2]}")
    print(f"\n{len(bad)} not as expected; anyone signed in wrongly: {[b for b in bad if b[1][2]]}")
