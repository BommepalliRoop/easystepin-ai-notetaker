"""Checks what is in .env with one free call per service. Nothing is bought, sent or changed, and no key is printed.

    .venv/bin/python scripts/check_keys.py
"""
import os
import smtplib
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("ENV_FILE", str(ROOT / ".env"))
sys.path.insert(0, str(ROOT / "backend"))
from app.ai import PROVIDERS  # noqa: E402
from app.config import Settings, settings  # noqa: E402


class Wrong(Exception):
    """Says what to do. Never holds a key or a service's own reply."""


def _ask(method: str, url: str, hint: str = "", **kw) -> httpx.Response:
    r = httpx.request(method, url, timeout=20, **kw)
    if r.status_code in (401, 403):
        raise Wrong(f"key refused ({r.status_code}). Copy it again, without spaces{hint}")
    if not r.is_success:
        raise Wrong(f"the service answered {r.status_code}. Try again in a minute")
    return r


def llm(s):
    import anthropic
    client = anthropic.Anthropic(api_key=s.anthropic_api_key, max_retries=1, timeout=20)
    for model in sorted({k.split(":", 1)[1] for k in (s.llm_extract, s.llm_escalate, s.llm_qa) if k.startswith("anthropic:")}):
        try:
            client.messages.count_tokens(model=model, messages=[{"role": "user", "content": "Hi"}])  # free
        except anthropic.APIStatusError as e:
            raise Wrong("key refused. Copy it again, without spaces" if e.status_code in (401, 403)
                        else f"{model}: the service answered {e.status_code}") from None
        except anthropic.APIConnectionError:
            raise Wrong("couldn't be reached. Check the internet connection") from None
    return "key works. This can't show your balance, so check there is credit"


def chat_api(provider: str):
    """A service in OpenAI's format. These four list their models for free, and only with a valid key."""
    def check(s):
        if provider not in ("openai", "gemini", "mistral", "groq"):  # Qwen documents no such list; DeepSeek's and OpenRouter's may not need the key
            return "filled in. Only a paid call can test it: the first meeting will"
        url = (getattr(s, f"{provider}_base_url", "") or PROVIDERS[provider]["url"]).rstrip("/")
        _ask("GET", f"{url}/models", headers={"Authorization": f"Bearer {getattr(s, f'{provider}_api_key')}"})
        return "key works. This can't show your balance, so check there is credit"
    return check


def assemblyai(s):
    _ask("GET", "https://api.assemblyai.com/v2/transcript?limit=1", headers={"authorization": s.assemblyai_api_key})
    return "key works. On a paid plan, turn off model training under Data Controls"


def deepgram(s):
    _ask("GET", "https://api.deepgram.com/v1/projects", headers={"Authorization": f"Token {s.deepgram_api_key}"})
    return "key works"


def recall(s):
    _ask("GET", f"https://{s.recall_region}.recall.ai/api/v1/bot/", f", and check RECALL_REGION={s.recall_region} is your account's region",
         headers={"Authorization": f"Token {s.recall_api_key}"})
    if not s.recall_webhook_secret.startswith("whsec_"):
        raise Wrong("key works, but RECALL_WEBHOOK_SECRET is missing. Create it on Recall.ai's API keys page; it starts with whsec_")
    return f"key works. Send its bot status events to {s.base_url}/webhooks/recall"


def microsoft(s):
    if s.microsoft_tenant in ("", "organizations", "common"):
        raise Wrong("put your Entra tenant id in MICROSOFT_TENANT")
    r = httpx.post(f"https://login.microsoftonline.com/{s.microsoft_tenant}/oauth2/v2.0/token", timeout=20, data={
        "client_id": s.microsoft_client_id, "client_secret": s.microsoft_client_secret,
        "grant_type": "client_credentials", "scope": "https://graph.microsoft.com/.default"})
    if not r.is_success:
        raise Wrong("Microsoft refused it. Check the tenant id, client id and secret (the secret's Value, not its ID)")
    return f"works. Its redirect URI must be {s.base_url}/auth/callback/microsoft"


def google(s):
    r = httpx.post("https://oauth2.googleapis.com/token", timeout=20, data={  # a made-up token: only the app itself is tested
        "client_id": s.google_client_id, "client_secret": s.google_client_secret, "grant_type": "refresh_token", "refresh_token": "x"})
    if "invalid_grant" not in r.text:  # the reply may not be JSON, for example from a company proxy
        raise Wrong("Google refused it. Check the client id and secret")
    return f"works. Its redirect URI must be {s.base_url}/auth/callback/google"


def smtp(s):
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as c:
            c.starttls()
            if s.smtp_user:
                c.login(s.smtp_user, s.smtp_password)
    except smtplib.SMTPAuthenticationError:
        raise Wrong("user name or password refused. Gmail and Microsoft 365 may need an app password") from None
    except (smtplib.SMTPException, OSError):
        raise Wrong(f"couldn't connect to {s.smtp_host}:{s.smtp_port}") from None
    return "sign-in works. No email was sent"


def sarvam(s):
    return "key is filled in. To test it (about Rs 1): .venv/bin/python scripts/sarvam_check.py. Keep its Data policy on No retention"


def main() -> int:
    s, bad = Settings(), 0

    def say(mark, name, text):
        print(f"{mark:8} {name:22} {text}")
    try:
        settings()
        say("OK", "Settings", f"ENV={s.env}, {s.base_url}, {s.timezone}")
    except RuntimeError as e:
        bad += 1
        say("FIX", "Settings", f"{e}. How to make one is written next to it in .env.example")
    speech = {"assemblyai": (assemblyai, s.assemblyai_api_key), "deepgram": (deepgram, s.deepgram_api_key), "sarvam": (sarvam, s.sarvam_api_key)}
    uses_claude = any(k.startswith("anthropic:") for k in (s.llm_extract, s.llm_escalate, s.llm_qa))
    used = {k.split(":", 1)[0] for k in (s.llm_extract, s.llm_escalate, s.llm_qa)} & set(PROVIDERS)
    checks = [  # name, what is filled in, needed?, check, why it matters
        ("Claude (notes)", [s.anthropic_api_key], uses_claude, llm, "ANTHROPIC_API_KEY: writes the notes"),
        *((f"{p} (notes)", [getattr(s, f"{p}_api_key")], True, chat_api(p), f"{p.upper()}_API_KEY: writes the notes")
          for p in sorted(used)),
        *((f"{n} (speech)", [key], n == s.stt_provider, f, f"{n.upper()}_API_KEY: " + ("turns speech into text" if n == s.stt_provider else "spare or comparison"))
          for n, (f, key) in speech.items()),
        ("Microsoft sign-in", [s.microsoft_client_id, s.microsoft_client_secret], False, microsoft, "MICROSOFT_CLIENT_ID, _SECRET, _TENANT: sign-in, Outlook calendar and Teams"),
        ("Google sign-in", [s.google_client_id, s.google_client_secret], False, google, "GOOGLE_CLIENT_ID, _SECRET: sign-in, Google Calendar and Meet"),
        ("Recall.ai (notetaker)", [s.recall_api_key], False, recall, "RECALL_API_KEY, _WEBHOOK_SECRET: joins meetings. Uploads work without it"),
        ("Email", [s.smtp_host], False, smtp, "SMTP_HOST, _USER, _PASSWORD: sends the notes by email"),
    ]
    for name, filled, needed, check, why in checks:
        if not all(filled):
            needed = needed or any(filled)  # half filled in is a mistake
            bad += needed
            say("MISSING" if needed else "not set", name, why)
            continue
        try:
            say("OK", name, check(s))
        except Wrong as e:
            bad += 1
            say("FIX", name, str(e))
        except httpx.TransportError:
            bad += 1
            say("FIX", name, "couldn't be reached. Check the internet connection")
    if s.is_prod and not (s.microsoft_client_id or s.google_client_id):
        bad += 1
        say("MISSING", "Sign-in", "nobody can sign in yet: fill in Microsoft or Google")
    print("\nReady: everything filled in works." if not bad else f"\n{bad} to fix in .env, then run this again.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
