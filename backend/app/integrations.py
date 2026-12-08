"""External integrations: email sharing, meeting bot (Recall.ai), Google / Microsoft calendars.

The meeting bot is a vendor adapter on purpose: building and maintaining our own Zoom/Teams/Meet bots
(Meet has no bot API at all) is months of work. Recall.ai covers all three for $0.50 per recording hour;
the adapter is small so a self-hosted bot (e.g. an open-source one) can replace it later.
NOTE: request/response fields below follow the vendors' public docs; verify against a live key.
"""
import base64
import hashlib
import hmac
import html
import logging
import re
import smtplib
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import httpx

from .config import settings

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ email

def send_email(to: list[str], subject: str, html_body: str, text_body: str) -> bool:
    s = settings()
    if not s.smtp_host or not to:
        log.info("email skipped (no SMTP configured or no recipients): %s", subject)
        return False
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from, ", ".join(to), subject
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
        smtp.starttls()
        if s.smtp_user:
            smtp.login(s.smtp_user, s.smtp_password)
        smtp.send_message(msg)
    return True


def render_notes_email(meeting, notes: dict, link: str, names: dict) -> tuple[str, str, str]:
    e = html.escape
    subject = f"Meeting notes: {notes.get('title') or meeting.title}"

    def li(items, fmt):
        return "".join(f"<li style='margin:4px 0'>{fmt(i)}</li>" for i in items) or "<li>None</li>"

    def act(a):
        who = names.get(a.get("owner"), a.get("owner")) or "Unassigned"
        due = f" &middot; due {e(a['due'])}" if a.get("due") else (f" &middot; {e(a['due_text'])}" if a.get("due_text") else "")
        return f"<b>{e(who)}</b>: {e(a['task'])}{due}"

    body = f"""<div style="font-family:Segoe UI,Arial,sans-serif;max-width:640px;margin:auto;color:#1f2937">
<div style="background:#0e5c61;color:#fff;padding:16px 20px;border-radius:10px 10px 0 0">
<div style="font-size:13px;opacity:.85">EasyStepIn Notes</div>
<div style="font-size:20px;font-weight:600">{e(notes.get('title') or meeting.title)}</div>
<div style="font-size:13px;opacity:.85">{meeting.started_at:%d %b %Y}</div></div>
<div style="border:1px solid #e5e7eb;border-top:0;padding:20px;border-radius:0 0 10px 10px">
<h3 style="margin-top:0">Summary</h3><p>{e(notes.get('summary', ''))}</p>
<h3>Action items</h3><ul>{li(notes.get('action_items', []), act)}</ul>
<h3>Decisions</h3><ul>{li(notes.get('decisions', []), lambda d: e(d['text']))}</ul>
<p><a href="{e(link)}" style="background:#e2a71e;color:#16202a;padding:10px 16px;border-radius:6px;text-decoration:none;font-weight:600">Open full notes &amp; transcript</a></p>
<p style="font-size:12px;color:#6b7280">AI-generated from the meeting recording. Please verify important details.</p>
</div></div>"""
    text = (f"{subject}\n\n{notes.get('summary', '')}\n\nAction items:\n"
            + "\n".join(f"- {names.get(a.get('owner'), a.get('owner')) or 'Unassigned'}: {a['task']}"
                        + (f" (due {a['due']})" if a.get("due") else "") for a in notes.get("action_items", []))
            + f"\n\nFull notes: {link}")
    return subject, body, text


# ------------------------------------------------------------------ meeting bot (Recall.ai)

def detect_platform(url: str | None) -> str | None:
    if not url:
        return None
    if "zoom.us" in url:
        return "zoom"
    if "teams.microsoft.com" in url or "teams.live.com" in url:
        return "teams"
    if "meet.google.com" in url:
        return "meet"
    return None


_JOIN_RX = re.compile(r"https://(?:[\w-]+\.)?(?:zoom\.us/[jw]/\S+|teams\.(?:microsoft|live)\.com/\S+|meet\.google\.com/[\w-]+)")


def find_join_url(*texts: str | None) -> str | None:
    for t in texts:
        if t and (m := _JOIN_RX.search(t)):
            return m.group(0).rstrip(">\"')")
    return None


def _recall(method: str, path: str, **kw) -> dict:
    s = settings()
    r = httpx.request(method, f"https://{s.recall_region}.recall.ai/api/v1{path}", timeout=60,
                      headers={"Authorization": f"Token {s.recall_api_key}"}, **kw)
    r.raise_for_status()
    return r.json() if r.content else {}


def create_bot(meeting_url: str, consent_message: str, join_at: datetime | None = None) -> str:
    body = {"meeting_url": meeting_url, "bot_name": "EasyStepIn Notes",
            # Consent: the bot announces itself in chat as soon as it joins.
            "chat": {"on_bot_join": {"send_to": "everyone", "message": consent_message}}}
    if join_at:
        body["join_at"] = join_at.astimezone(timezone.utc).isoformat()
    return _recall("POST", "/bot/", json=body)["id"]


def stop_bot(bot_id: str):
    _recall("POST", f"/bot/{bot_id}/leave_call/")


def bot_recording_url(bot_id: str) -> str | None:
    bot = _recall("GET", f"/bot/{bot_id}/")
    for rec in bot.get("recordings", []):
        media = rec.get("media_shortcuts") or {}
        for kind in ("audio_mixed", "video_mixed"):
            url = ((media.get(kind) or {}).get("data") or {}).get("download_url")
            if url:
                return url
    return None


def verify_svix(secret: str, headers, body: bytes, tolerance_s: int = 300) -> bool:
    """Recall.ai signs webhooks with Svix: HMAC-SHA256 over "{id}.{timestamp}.{body}"."""
    msg_id, ts, sigs = headers.get("webhook-id"), headers.get("webhook-timestamp"), headers.get("webhook-signature")
    if not (secret and msg_id and ts and sigs):
        return False
    try:
        if abs(time.time() - int(ts)) > tolerance_s:
            return False
    except ValueError:
        return False
    key = base64.b64decode(secret.split("_", 1)[1] if secret.startswith("whsec_") else secret)
    expected = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    return any(hmac.compare_digest(expected, s.split(",", 1)[-1]) for s in sigs.split())


def download(url: str, dest) -> None:
    with httpx.stream("GET", url, timeout=600, follow_redirects=True) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)


# ------------------------------------------------------------------ calendars

def _token(provider: str, refresh_token: str) -> tuple[str, str | None]:
    """Returns (access_token, rotated_refresh_token_or_None)."""
    s = settings()
    if provider == "google":
        r = httpx.post("https://oauth2.googleapis.com/token", timeout=30, data={
            "client_id": s.google_client_id, "client_secret": s.google_client_secret,
            "refresh_token": refresh_token, "grant_type": "refresh_token"})
    else:
        r = httpx.post(f"https://login.microsoftonline.com/{s.microsoft_tenant}/oauth2/v2.0/token", timeout=30, data={
            "client_id": s.microsoft_client_id, "client_secret": s.microsoft_client_secret,
            "refresh_token": refresh_token, "grant_type": "refresh_token",
            "scope": "offline_access Calendars.ReadWrite"})
    r.raise_for_status()
    j = r.json()
    return j["access_token"], j.get("refresh_token")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str) -> datetime:
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def list_events(provider: str, access: str, days: int = 7) -> list[dict]:
    """Normalised: {external_id, title, start, end, join_url, attendees:[{name,email}]}"""
    t0 = datetime.now(timezone.utc)
    t1 = t0 + timedelta(days=days)
    out = []
    if provider == "google":
        r = httpx.get("https://www.googleapis.com/calendar/v3/calendars/primary/events", timeout=30,
                      headers={"Authorization": f"Bearer {access}"},
                      params={"timeMin": _iso(t0), "timeMax": _iso(t1), "singleEvents": "true",
                              "orderBy": "startTime", "maxResults": 250})
        r.raise_for_status()
        for ev in r.json().get("items", []):
            if "dateTime" not in ev.get("start", {}):
                continue  # all-day events have no meeting
            eps = (ev.get("conferenceData") or {}).get("entryPoints") or []
            url = ev.get("hangoutLink") or next((p["uri"] for p in eps if p.get("entryPointType") == "video"), None)
            out.append({"external_id": ev["id"], "title": ev.get("summary", ""),
                        "start": _parse(ev["start"]["dateTime"]), "end": _parse(ev["end"]["dateTime"]),
                        "join_url": url or find_join_url(ev.get("location"), ev.get("description")),
                        "attendees": [{"name": a.get("displayName", ""), "email": a.get("email", "")}
                                      for a in ev.get("attendees", [])]})
    else:
        r = httpx.get("https://graph.microsoft.com/v1.0/me/calendarView", timeout=30,
                      headers={"Authorization": f"Bearer {access}", "Prefer": 'outlook.timezone="UTC"'},
                      params={"startDateTime": _iso(t0), "endDateTime": _iso(t1), "$top": 250,
                              "$select": "id,subject,start,end,onlineMeeting,attendees,bodyPreview,location"})
        r.raise_for_status()
        for ev in r.json().get("value", []):
            url = (ev.get("onlineMeeting") or {}).get("joinUrl") or find_join_url(
                ev.get("bodyPreview"), (ev.get("location") or {}).get("displayName"))
            out.append({"external_id": ev["id"], "title": ev.get("subject", ""),
                        "start": _parse(ev["start"]["dateTime"] + "Z"), "end": _parse(ev["end"]["dateTime"] + "Z"),
                        "join_url": url,
                        "attendees": [{"name": a["emailAddress"].get("name", ""),
                                       "email": a["emailAddress"].get("address", "")} for a in ev.get("attendees", [])]})
    return out


def create_event(provider: str, access: str, title: str, start: datetime, minutes: int,
                 attendees: list[str]) -> dict:
    """Schedule a meeting with an online-meeting link (Meet or Teams). Returns {external_id, join_url}."""
    end = start + timedelta(minutes=minutes)
    if provider == "google":
        r = httpx.post("https://www.googleapis.com/calendar/v3/calendars/primary/events", timeout=30,
                       headers={"Authorization": f"Bearer {access}"},
                       params={"conferenceDataVersion": 1, "sendUpdates": "all"},
                       json={"summary": title, "start": {"dateTime": _iso(start)}, "end": {"dateTime": _iso(end)},
                             "attendees": [{"email": a} for a in attendees],
                             "conferenceData": {"createRequest": {"requestId": uuid.uuid4().hex,
                                                                  "conferenceSolutionKey": {"type": "hangoutsMeet"}}}})
        r.raise_for_status()
        j = r.json()
        return {"external_id": j["id"], "join_url": j.get("hangoutLink")}
    r = httpx.post("https://graph.microsoft.com/v1.0/me/events", timeout=30,
                   headers={"Authorization": f"Bearer {access}"},
                   json={"subject": title, "start": {"dateTime": _iso(start)[:-1], "timeZone": "UTC"},
                         "end": {"dateTime": _iso(end)[:-1], "timeZone": "UTC"},
                         "attendees": [{"emailAddress": {"address": a}, "type": "required"} for a in attendees],
                         "isOnlineMeeting": True, "onlineMeetingProvider": "teamsForBusiness"})
    r.raise_for_status()
    j = r.json()
    return {"external_id": j["id"], "join_url": (j.get("onlineMeeting") or {}).get("joinUrl")}
