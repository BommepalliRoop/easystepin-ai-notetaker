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
import shutil
import smtplib
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx

from .config import settings
from .text import words

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ email

# One plain address. "a@out.com, b@ours.com" ends in our domain too, but mail for it goes to both.
EMAIL = re.compile(r'[^\s@<>()\[\]\\,;:"]+@[\w-]+(\.[\w-]+)+')


def send_email(to: list[str], subject: str, html_body: str, text_body: str, access: str | None = None) -> bool:
    """`access`: a Microsoft Graph token for Mail.Send, to send from that person's own mailbox. Without one, SMTP."""
    s = settings()
    if access and to:
        r = httpx.post("https://graph.microsoft.com/v1.0/me/sendMail", timeout=30, headers={"Authorization": f"Bearer {access}"},
                       json={"message": {"subject": subject, "body": {"contentType": "HTML", "content": html_body},
                                         "toRecipients": [{"emailAddress": {"address": a}} for a in to]}})
        r.raise_for_status()  # 202, no body; a copy lands in their Sent Items
        return True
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


def branded(title: str, body: str, sub: str = "") -> str:
    """An email in EasyStepIn's colours. Inline styles and a table: Outlook ignores almost everything else."""
    return f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eaf4fc"><tr><td align="center" style="padding:24px 12px">
<table role="presentation" width="640" cellpadding="0" cellspacing="0" style="max-width:640px;width:100%;background:#fff;font-family:Outfit,'Segoe UI',Arial,sans-serif;font-size:16px;line-height:1.5;color:#000a26">
<tr><td style="padding:18px 28px"><img src="{html.escape(settings().base_url)}/brand/logo.png" alt="EasyStepIn" height="48" style="display:block;height:48px;width:auto"></td></tr>
<tr><td style="background:#0f52ba;color:#fff;padding:22px 28px"><div style="font-size:24px;line-height:1.25">{html.escape(title)}</div>
<div style="color:#d6e6f2">{html.escape(sub)}</div></td></tr>
<tr><td style="padding:24px 28px 28px">{body}</td></tr></table></td></tr></table>"""


def button(link: str, label: str) -> str:
    return (f'<p style="margin:24px 0"><a href="{html.escape(link)}" style="background:#0f52ba;color:#fff;padding:12px 20px;'
            f'border-radius:8px;text-decoration:none;display:inline-block">{html.escape(label)}</a></p>')


def deadline(task: dict) -> str:
    """For emails and the Markdown export: "due 2026-12-14, 11:30 AM", or the words said if they gave no date."""
    if task.get("due"):
        return f"due {task['due']}" + (f", {task['due_time']}" if task.get("due_time") else "")
    return f"deadline as said: “{task['due_text']}”" if task.get("due_text") else ""


def render_notes_email(meeting, notes: dict, link: str, names: dict) -> tuple[str, str, str]:
    e = html.escape
    subject = f"Meeting notes: {notes.get('title') or meeting.title}"

    def li(items, fmt):
        return "".join(f"<li style='margin:4px 0'>{fmt(i)}</li>" for i in items) or "<li>None</li>"

    def act(a):
        who = names.get(a.get("owner"), a.get("owner")) or "Unassigned"
        return f"<b>{e(who)}</b>: {e(a['task'])}" + (f" &middot; {e(due)}" if (due := deadline(a)) else "")

    body = branded(notes.get("title") or meeting.title, f"""<h3 style="margin-top:0">Summary</h3><p>{e(notes.get('summary', ''))}</p>
<h3>Action items</h3><ul>{li(notes.get('action_items', []), act)}</ul>
<h3>Decisions</h3><ul>{li(notes.get('decisions', []), lambda d: e(d['text']))}</ul>
{button(link, "Open the notes and transcript")}
<p style="font-size:14px;color:#4a5b78;margin:0">Written by AI from the meeting recording. Check important details against the transcript.</p>""",
                   f"{meeting.started_at:%d %b %Y}")
    text = (f"{subject}\n\n{notes.get('summary', '')}\n\nTasks:\n"
            + "\n".join(f"- {names.get(a.get('owner'), a.get('owner')) or 'Unassigned'}: {a['task']}"
                        + (f" ({due})" if (due := deadline(a)) else "") for a in notes.get("action_items", []))
            + f"\n\nFull notes: {link}")
    return subject, body, text


# ------------------------------------------------------------------ meeting bot (Recall.ai)

BOT_NAME = "EasyStepIn Notes"


PLATFORMS = {"zoom.us": "zoom", "teams.microsoft.com": "teams", "teams.live.com": "teams", "meet.google.com": "meet"}


def detect_platform(url: str | None) -> str | None:
    """By how the host name ends: "https://zoom.us.example.com/" is somebody else's server."""
    host = re.match(r"https://([\w.-]+)/\S", url or "")
    return next((p for d, p in PLATFORMS.items() if host and f".{host[1].lower()}".endswith(f".{d}")), None)


_JOIN_RX = re.compile(r"https://(?:[\w-]+\.)?(?:zoom\.us/[jw]/\S+|teams\.(?:microsoft|live)\.com/\S+|meet\.google\.com/[\w-]+)")


def find_join_url(*texts: str | None) -> str | None:
    for t in texts:
        if t and (m := _JOIN_RX.search(t)):
            return m.group(0).rstrip(">\"')")
    return None


def meeting_key(url: str) -> str:
    """Same meeting -> same key, whatever passcode/context parameters each invitee's link carries."""
    u = urlsplit(unquote(url))
    host, path = (u.hostname or "").lower(), u.path.rstrip("/")
    if host.endswith("zoom.us") and (m := re.search(r"/[jw]/(\d+)", path)):
        return f"zoom:{m.group(1)}"  # us02web.zoom.us and company.zoom.us share meeting numbers
    return f"{host}{path}".lower()


class NotSetUp(Exception):
    """A service whose key nobody has added yet. Retrying can't help, so it isn't reported as an outage."""


def _recall(method: str, path: str, **kw) -> dict:
    s = settings()
    if not s.recall_api_key:
        raise NotSetUp("The meeting notetaker isn't set up yet: an administrator needs to add its key. "
                       "Until then, upload a recording of the meeting.")
    r = httpx.request(method, f"https://{s.recall_region}.recall.ai/api/v1{path}", timeout=60,
                      headers={"Authorization": f"Token {s.recall_api_key}"}, **kw)
    r.raise_for_status()
    return r.json() if r.content else {}


def create_bot(meeting_url: str, consent_message: str, join_at: datetime | None = None) -> str:
    body = {"meeting_url": meeting_url, "bot_name": BOT_NAME,
            # Consent: the bot announces itself in chat as soon as it joins.
            "chat": {"on_bot_join": {"send_to": "everyone", "message": consent_message}},
            # Sound only: no one's camera or shared screen is kept. We delete it ourselves; 7 days is the backstop (and free).
            "recording_config": {"audio_mixed_mp3": {}, "video_mixed_mp4": None, "retention": {"type": "timed", "hours": 168}},
            # Billed by the hour, and by default it would sit through an hour of silence. The minute is for someone who drops and rejoins.
            "automatic_leave": {"everyone_left_timeout": {"timeout": 60}, "silence_detection": {"timeout": 900, "activate_after": 1200}}}
    if join_at and join_at > datetime.now(timezone.utc):  # already started: join now
        body["join_at"] = join_at.astimezone(timezone.utc).isoformat()
    return _recall("POST", "/bot/", json=body)["id"]


def move_bot(bot_id: str | None, meeting_url: str, consent_message: str, join_at: datetime) -> str | None:
    """Move a bot that has not joined yet. Returns the id of the bot that will join."""
    if not bot_id:  # the platform records this meeting itself: nothing to move
        return None
    try:
        _recall("PATCH", f"/bot/{bot_id}/", json={"meeting_url": meeting_url,
                                                 "join_at": join_at.astimezone(timezone.utc).isoformat()})
        return bot_id
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 400 or "update_bot_failed" not in e.response.text:
            raise  # anything else is our mistake: keep the working bot
    # Recall refuses moves to under 10 minutes away, or once the bot is on its way: replace it instead.
    cancel_bot(bot_id)
    return create_bot(meeting_url, consent_message, join_at)


def cancel_bot(bot_id: str | None):
    """Remove a bot that has not joined yet."""
    if not bot_id:  # the platform records this meeting itself: no bot to cancel
        return
    try:
        _recall("DELETE", f"/bot/{bot_id}/")
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            return  # already gone
        if e.response.status_code not in (400, 405):
            raise
        stop_bot(bot_id)  # under 10 minutes to go: already dispatched


def delete_bot_media(bot_id: str):
    """Permanently remove the recording and participant data held by Recall.ai."""
    try:
        _recall("POST", f"/bot/{bot_id}/delete_media/")
    except httpx.HTTPStatusError as e:
        if e.response.status_code not in (404, 409):  # gone, or already being deleted
            raise


def stop_bot(bot_id: str):
    _recall("POST", f"/bot/{bot_id}/leave_call/")


def bot_details(bot_id: str) -> dict:
    return _recall("GET", f"/bot/{bot_id}/")


def _participant_data(bot: dict, kind: str) -> list[dict]:
    out = []
    for rec in bot.get("recordings", []):
        data = ((rec.get("media_shortcuts") or {}).get("participant_events") or {}).get("data") or {}
        if url := data.get(kind):
            r = httpx.get(url, timeout=60)  # presigned: no auth header
            r.raise_for_status()
            out += r.json()
    return out


def _display_name(p: dict) -> str:
    return " ".join((p.get("name") or "").split())[:100]


def joined_names(bot: dict) -> list[str]:
    """Display names of everyone who was in the call. Platforms do not reveal their email addresses."""
    return list(dict.fromkeys(n for p in _participant_data(bot, "participants_download_url") if (n := _display_name(p))))


def speaker_timeline(bot: dict) -> list[tuple[str, float, float]]:
    """Who the meeting showed as speaking, in seconds from the start of the recording."""
    return [(n, t["start_timestamp"]["relative"], t["end_timestamp"]["relative"])
            for t in _participant_data(bot, "speaker_timeline_download_url") if (n := _display_name(t["participant"])) not in ("", BOT_NAME)]


def name_tokens(s: str) -> set[str]:
    return {w for w in words(s.replace("_", " ")) if not w.isdigit()}


def same_person(name: str, person: dict) -> bool:
    """Whether a display name plausibly belongs to an invitee. Used only to decide who to point out to the owner."""
    n = name_tokens(name)
    for known in (name_tokens(person.get("name") or ""), name_tokens((person.get("email") or "").split("@")[0])):
        if n and known and (n <= known or known <= n):
            return True
    return False


def bot_recording_url(bot: dict) -> str | None:
    for rec in bot.get("recordings", []):
        if url := (((rec.get("media_shortcuts") or {}).get("audio_mixed") or {}).get("data") or {}).get("download_url"):
            return url
    return None


# Recall.ai adds reasons without notice, so these match on part of the code. The first match wins.
_WHY = [
    (r"kicked", "The host removed the notetaker."),
    (r"waiting_room", "Nobody let the notetaker in from the waiting room."),
    (r"noone_joined", "Nobody else joined the meeting."),
    (r"recording", "The host didn't allow the notetaker to record."),
    (r"leave_call", "The notetaker was stopped before it recorded anything."),
    (r"not_started", "The meeting hadn't started when the notetaker tried to join."),
    (r"sign_in|sso|anonymous|authorized|organisation_restricted|not_invited", "This meeting only admits signed-in people. Ask the host to allow guests."),
    (r"password", "The meeting link is missing its passcode."),
    (r"registration", "This meeting needs registration, so the notetaker couldn't join."),
    (r"link|not_found|meeting_ended", "The meeting link is no longer valid."),
    (r"locked|full|blocked|knocking_disabled|not_accessible", "The meeting's settings kept the notetaker out."),
]


def why_no_recording(bot: dict) -> str | None:
    """Why this bot will never have a recording, or None while there may still be one."""
    past = bot.get("status_changes") or []
    codes = {c["code"] for c in past}
    if any((r.get("status") or {}).get("code") not in ("failed", "deleted") for r in bot.get("recordings") or []):
        return None
    # After a crash during a call, "done" still follows, with the part that was recorded.
    if "done" not in codes and not ("fatal" in codes and "in_call_recording" not in codes):
        return None
    sub = next((c["sub_code"] for c in reversed(past) if c.get("sub_code")), None)
    return next((text for rx, text in _WHY if sub and re.search(rx, sub)),
                "The notetaker couldn't record this meeting." + (f" Reason given: {sub}" if sub else ""))


def verify_svix(secret: str, headers, body: bytes, tolerance_s: int = 300) -> bool:
    """Recall.ai signs webhooks with Svix: HMAC-SHA256 over "{id}.{timestamp}.{body}". Accounts from before
    2025-12-15 get the same three headers under the svix- prefix."""
    msg_id, ts, sigs = (headers.get(f"webhook-{k}") or headers.get(f"svix-{k}") for k in ("id", "timestamp", "signature"))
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


KEEP_FREE = 1 << 30  # as for uploads: the last GB stays free, as the database usually shares this disk


class DiskFull(Exception):
    """Too little space to fetch a recording. The meeting app keeps it, so it can be fetched once there is room."""

    def __init__(self):
        super().__init__("The server's disk is nearly full, so the recording wasn't downloaded. An administrator needs to "
                         "free some space, then use Process again.")


def download(url: str, dest, headers: dict | None = None) -> None:
    """A download that fails or is cut off leaves nothing behind: each retry would leave another copy, of gigabytes."""
    try:
        with httpx.stream("GET", url, headers=headers, timeout=600, follow_redirects=True) as r:  # httpx drops Authorization off-site
            if not r.is_success:  # not raise_for_status: it quotes the URL, which is signed, and this text is logged and shown
                raise RuntimeError(f"the recording could not be downloaded ({r.status_code})")
            with open(dest, "wb") as f:
                left = int(r.headers.get("content-length") or 0)  # a size given: what won't fit is refused before it is written
                for chunk in r.iter_bytes(1 << 20):
                    if shutil.disk_usage(Path(dest).parent).free < KEEP_FREE + max(len(chunk), left):
                        raise DiskFull
                    f.write(chunk)
                    left -= len(chunk)
    except BaseException:
        Path(dest).unlink(missing_ok=True)
        raise


def _in_order(parts: list[tuple[list[tuple[str, float, float]], float | None]], lengths=()) -> list[tuple[str, float, float]]:
    """Who spoke when, in seconds from the start of the parts joined in order. Each part comes with who spoke when in it,
    in seconds from its own start, and its length as the service reports it (None: not reported). `lengths`, measured
    when the parts were joined, win: a service's own times can be seconds off, and every later name would be as far off."""
    out, offset = [], 0.0
    for i, (turns, reported) in enumerate(parts):
        length = lengths[i] if i < len(lengths) else reported
        end = float("inf") if length is None else length
        out += [(n, offset + max(a, 0.0), offset + min(b, end)) for n, a, b in turns if a < end and b > 0]  # within its part
        offset += length or 0.0
    return out


# ------------------------------------------------------------------ Google Meet's own recordings (no bot)

MEET_API = "https://meet.googleapis.com/v2"


def _meet(access: str, path: str, key: str, **params) -> list[dict]:
    """Every page of a Meet API list."""
    out, params = [], {"pageSize": 100, **params}
    while True:
        r = httpx.get(f"{MEET_API}/{path}", params=params, timeout=30, headers={"Authorization": f"Bearer {access}"})
        r.raise_for_status()
        j = r.json()
        out += j.get(key, [])
        if not j.get("nextPageToken"):
            return out
        params["pageToken"] = j["nextPageToken"]


def meet_calls(access: str, join_url: str, start: datetime, end: datetime) -> list[dict]:
    """The calls held on this Meet link that began between `start` (less 15 minutes) and `end`, each with its "recordings".
    Recurring meetings reuse one link, hence the window. Google shows a call only to its organizer."""
    code = re.sub(r"[^\w-]", "", urlsplit(join_url).path)
    calls = _meet(access, "conferenceRecords", "conferenceRecords", filter=(
        f'space.meeting_code = "{code}" AND start_time >= "{_iso(start - timedelta(minutes=15))}" AND start_time <= "{_iso(end)}"'))
    for c in calls:
        c["recordings"] = _meet(access, f"{c['name']}/recordings", "recordings")
    return calls


def meet_recordings(calls: list[dict]) -> list[dict]:
    """Every recording of the meeting, oldest first, once every call has ended and Meet has saved every recording to
    Drive. Someone who stops recording and starts again makes several: they are joined, so no part of the meeting is lost."""
    recs = sorted((r | {"call": c["name"]} for c in calls for r in c["recordings"]), key=lambda r: _parse(r["startTime"]))
    if recs and all(c.get("endTime") for c in calls) and all(r.get("state") == "FILE_GENERATED" for r in recs):
        return recs
    return []


def meet_file(rec: dict) -> str:
    """The recording: an MP4 in the organizer's Drive."""
    return f"https://www.googleapis.com/drive/v3/files/{rec['driveDestination']['file']}?alt=media"


def meet_speaker_timeline(access: str, recs: list[dict], lengths=()) -> list[tuple[str, float, float]]:
    """Who spoke when, in seconds from the start of the recordings joined in order, from Meet's own transcripts (when
    someone turned them on)."""
    shown = lambda p: (p.get("signedinUser") or p.get("anonymousUser") or {}).get("displayName")  # a phone shows only digits
    said = {}  # each call's lines, in clock time
    for call in dict.fromkeys(r["call"] for r in recs):
        names = {p["name"]: _display_name({"name": shown(p)}) for p in _meet(access, f"{call}/participants", "participants")}
        said[call] = [(n, _parse(e["startTime"]), _parse(e["endTime"]))
                      for t in _meet(access, f"{call}/transcripts", "transcripts")
                      for e in _meet(access, f"{t['name']}/entries", "transcriptEntries") if (n := names.get(e.get("participant")))]
    parts = []
    for rec in recs:  # each part's lines, in seconds from its own start
        t0, t1 = _parse(rec["startTime"]), _parse(rec["endTime"])
        parts.append(([(n, (a - t0).total_seconds(), (b - t0).total_seconds()) for n, a, b in said[rec["call"]] if a < t1 and b > t0],
                      (t1 - t0).total_seconds()))
    return _in_order(parts, lengths)


# ------------------------------------------------------------------ Zoom's own cloud recordings (no bot)
# Someone records the meeting to the Zoom cloud (or automatic cloud recording is on), and the file is read afterwards
# through a Server-to-Server OAuth app that the Zoom account's admin creates. See docs/DEPLOYMENT.md.

def zoom_ready() -> bool:
    s = settings()
    return bool(s.zoom_account_id and s.zoom_client_id and s.zoom_client_secret)


def zoom_number(url: str | None) -> str | None:
    """The meeting number of a zoom.us/j/... link, which Zoom's API is asked by."""
    key = meeting_key(url) if url else ""
    return key.removeprefix("zoom:") if key.startswith("zoom:") else None


def _zoom(token: str, path: str, **params) -> httpx.Response:
    return httpx.get(f"https://api.zoom.us/v2{path}", params=params, timeout=30, headers={"Authorization": f"Bearer {token}"})


def zoom_recording(join_url: str, start: datetime, end: datetime | None = None) -> tuple[dict | None, str]:
    """The cloud recording of the call held on this link nearest `start`, and the token its files download with (each
    file also carries its own, as "token"). One link serves many calls (a recurring meeting, someone's personal room), so
    the call is picked by its start time, never "the latest": that could be the next call on the link, and its recording
    would go to this meeting's people. Everyone leaving and starting the meeting again makes another call: its files are
    added when it began before the calendar's `end`, on a scheduled meeting's own link (type 2, or 8: recurring at a
    fixed time). A personal room (4) or a link with no fixed time (3) holds meeting after meeting: only its nearest call."""
    s = settings()
    r = httpx.post("https://zoom.us/oauth/token", timeout=30, auth=(s.zoom_client_id, s.zoom_client_secret),
                   data={"grant_type": "account_credentials", "account_id": s.zoom_account_id})
    r.raise_for_status()
    token = r.json()["access_token"]
    near = lambda t: start - timedelta(minutes=30) <= t < start + timedelta(hours=1)  # noqa: E731
    # Calls that have ended. Refused (say the app lacks that scope) counts as none listed: the fallback below stays safe.
    r = _zoom(token, f"/past_meetings/{zoom_number(join_url)}/instances")
    listed = sorted((_parse(c["start_time"]), c["uuid"]) for c in (r.json().get("meetings", []) if r.is_success else [])
                    if c.get("start_time"))
    first = min((c for c in listed if near(c[0])), key=lambda c: abs(c[0] - start), default=None)
    # ponytail: Zoom's docs don't say whether one-off meetings are listed; if not, its latest call, if it began in time
    rec = _zoom_call(token, first[1] if first else zoom_number(join_url))
    if not rec or not first and not (rec.get("start_time") and near(_parse(rec["start_time"]))):
        return None, token
    if first and end and zoom_own_link(rec):
        for t, uid in listed:
            if first[0] < t < end and (again := _zoom_call(token, uid)):
                rec["recording_files"] += again["recording_files"]
    return rec, rec.get("download_access_token") or token


def zoom_own_link(rec: dict) -> bool:
    """A scheduled meeting's own link (type 2, or 8: recurring at a fixed time), not a room for meeting after meeting."""
    return rec.get("type") in (2, 8)


def _zoom_call(token: str, uid: str) -> dict | None:
    """One call's cloud recording, each file with the token it downloads with. None: nobody recorded it (code 3301),
    or the meeting was hosted in another company's Zoom account."""
    path = quote(quote(uid, safe=""), safe="") if uid.startswith("/") or "//" in uid else quote(uid, safe="")  # as Zoom asks
    r = _zoom(token, f"/meetings/{path}/recordings", include_fields="download_access_token")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    rec = r.json()
    rec["recording_files"] = [f | {"token": rec.get("download_access_token") or token} for f in rec.get("recording_files", [])]
    return rec


def zoom_files(rec: dict | None) -> list[tuple[dict, dict | None]]:
    """[(sound, transcript)] for each part of the recording, oldest first, once Zoom has prepared them all: the
    sound-only file (the largest video if there is none), and the audio transcript that goes with it, if the account
    makes one. Recording stopped and started again makes several parts: they are joined, so no part is lost."""
    files, sounds = (rec or {}).get("recording_files", []), []
    rank = lambda f: (f["file_type"] == "M4A", f.get("file_size") or 0)  # noqa: E731
    for f in sorted((f for f in files if f.get("file_type") in ("M4A", "MP4")), key=rank, reverse=True):
        if not any(_same_part(f, g) for g in sounds):  # a part can have several videos (gallery, speaker, screen): its sound once
            sounds.append(f)
    sounds.sort(key=lambda f: f.get("recording_start") or "")
    if not sounds or any(f.get("status") != "completed" for f in sounds):
        return []
    return [(f, next((t for t in files if t.get("file_type") == "TRANSCRIPT" and t.get("status") == "completed"
                      and _same_part(t, f)), None)) for f in sounds]


def _same_part(f: dict, g: dict) -> bool:
    """Two of Zoom's files of the same stretch of recording: they start together, or their times overlap."""
    if f.get("recording_start") == g.get("recording_start"):
        return True
    if not all(x.get(k) for x in (f, g) for k in ("recording_start", "recording_end")):
        return False
    return _parse(f["recording_start"]) < _parse(g["recording_end"]) and _parse(g["recording_start"]) < _parse(f["recording_end"])


_ZOOM_CUE = re.compile(r"([\d:.]+) --> ([\d:.]+)[^\n]*\n(.+?): ")  # 00:00:01.480 --> 00:00:04.960 / Priya Sharma: Good morning


def zoom_speaker_timeline(join_url: str, start: datetime, end: datetime | None = None, lengths=()) -> list[tuple[str, float, float]]:
    """Who spoke when, in seconds from the start of the recording's parts joined in order, from Zoom's audio transcripts."""
    rec, _ = zoom_recording(join_url, start, end)
    parts = []
    for sound, text in zoom_files(rec):
        turns = []
        if text:  # each part's transcript starts at 0
            r = httpx.get(text["download_url"], timeout=60, follow_redirects=True, headers={"Authorization": f"Bearer {text['token']}"})
            if not r.is_success:  # not raise_for_status: it quotes the URL
                raise RuntimeError(f"Zoom's transcript could not be downloaded ({r.status_code})")
            turns = [(n, _secs(a), _secs(b)) for a, b, who in _ZOOM_CUE.findall(r.text)
                     if (n := _display_name({"name": who})) and n != "Unknown Speaker"]
        timed = sound.get("recording_start") and sound.get("recording_end")
        parts.append((turns, (_parse(sound["recording_end"]) - _parse(sound["recording_start"])).total_seconds() if timed else None))
    return _in_order(parts, lengths)


# ------------------------------------------------------------------ Teams' own recordings (no bot)
# Someone in the call presses Record, or the meeting records automatically; afterwards it is fetched through Graph.
# Teams lets only the meeting's organiser download a recording (delegated access), so only organisers book one.

TEAMS_SCOPES = "OnlineMeetings.Read OnlineMeetingRecording.Read.All OnlineMeetingTranscript.Read.All"
_MEETINGS = "https://graph.microsoft.com/v1.0/me/onlineMeetings"


def _graph(access: str, path: str = "", **params) -> httpx.Response:
    r = httpx.get(_MEETINGS + path, params=params, timeout=60, headers={"Authorization": f"Bearer {access}"})
    r.raise_for_status()
    return r


def teams_recordings(access: str, join_url: str, start: datetime, end: datetime | None = None) -> list[dict]:
    """Teams' recordings of the call that started at `start`, oldest first: one for each time someone pressed Record,
    joined so that no part of the meeting is lost. A recurring series, or a team that reuses one link, is one Teams
    meeting with one link, so recordings begun outside `start` (less 15 minutes) to the calendar's `end` are left out."""
    # The link as Graph gave it: already percent-encoded, and encoded once more as a parameter, as Graph's docs show.
    found = _graph(access, **{"$filter": "JoinWebUrl eq '%s'" % join_url.replace("'", "''")}).json()["value"]
    if not found:
        return []
    return sorted((r for r in _graph(access, f"/{found[0]['id']}/recordings").json()["value"]
                   if start - timedelta(minutes=15) <= _parse(r["createdDateTime"]) < (end or start + timedelta(hours=12))),
                  key=lambda r: _parse(r["createdDateTime"]))


def teams_content_url(rec: dict) -> str:
    return f"{_MEETINGS}/{rec['meetingId']}/recordings/{rec['id']}/content"  # an .mp4, with the organiser's token


_TEAMS_CUE = re.compile(r"((?:\d+:)?\d+:\d+\.\d+) --> ((?:\d+:)?\d+:\d+\.\d+)[^\n]*\n<v ([^>]+)>")


def _secs(t: str) -> float:
    return sum(float(x) * 60 ** i for i, x in enumerate(reversed(t.split(":"))))


def teams_speaker_timeline(access: str, recs: list[dict], lengths=()) -> list[tuple[str, float, float]]:
    """Who Teams' transcripts of those recordings show speaking, in seconds from the start of the recordings joined in order."""
    if not recs:
        return []
    path, parts = f"/{recs[0]['meetingId']}/transcripts", []
    transcripts = _graph(access, path).json()["value"]
    for rec in recs:
        turns = []
        if t := next((t for t in transcripts if t["contentCorrelationId"] == rec["contentCorrelationId"]), None):
            shift = (_parse(t["createdDateTime"]) - _parse(rec["createdDateTime"])).total_seconds()  # transcribing can start first
            # WebVTT, each line tagged <v Speaker Name>. Graph answers 400 "Invalid format '*/*'" unless the format is named.
            vtt = _graph(access, f"{path}/{t['id']}/content", **{"$format": "text/vtt"}).text
            turns = [(n, _secs(a) + shift, _secs(b) + shift) for a, b, v in _TEAMS_CUE.findall(vtt)
                     if (n := " ".join(html.unescape(v).split())[:100])]
        parts.append((turns, (_parse(rec["endDateTime"]) - _parse(rec["createdDateTime"])).total_seconds()))
    return _in_order(parts, lengths)


# ------------------------------------------------------------------ calendars

def _token(provider: str, refresh_token: str, scope: str = "offline_access Calendars.ReadWrite") -> tuple[str, str | None]:
    """Returns (access_token, rotated_refresh_token_or_None). `scope` is Microsoft's: one sign-in, a token per use."""
    s = settings()
    if provider == "google":
        r = httpx.post("https://oauth2.googleapis.com/token", timeout=30, data={
            "client_id": s.google_client_id, "client_secret": s.google_client_secret,
            "refresh_token": refresh_token, "grant_type": "refresh_token"})
    else:
        r = httpx.post(f"https://login.microsoftonline.com/{s.microsoft_tenant}/oauth2/v2.0/token", timeout=30, data={
            "client_id": s.microsoft_client_id, "client_secret": s.microsoft_client_secret,
            "refresh_token": refresh_token, "grant_type": "refresh_token",
            "scope": scope})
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
                                      for a in [*ev.get("attendees", []), ev.get("organizer") or {}]]})
    else:
        r = httpx.get("https://graph.microsoft.com/v1.0/me/calendarView", timeout=30,
                      headers={"Authorization": f"Bearer {access}", "Prefer": 'outlook.timezone="UTC"'},
                      params={"startDateTime": _iso(t0), "endDateTime": _iso(t1), "$top": 250,
                              "$select": "id,subject,start,end,onlineMeeting,attendees,organizer,isOrganizer,isCancelled,bodyPreview,location"})
        r.raise_for_status()
        for ev in r.json().get("value", []):
            if ev.get("isCancelled"):
                continue
            url = (ev.get("onlineMeeting") or {}).get("joinUrl") or find_join_url(
                ev.get("bodyPreview"), (ev.get("location") or {}).get("displayName"))
            out.append({"external_id": ev["id"], "title": ev.get("subject", ""),
                        "start": _parse(ev["start"]["dateTime"] + "Z"), "end": _parse(ev["end"]["dateTime"] + "Z"),
                        "join_url": url,
                        "attendees": [{"name": a["emailAddress"].get("name", ""),
                                       "email": a["emailAddress"].get("address", ""),
                                       # only on the calendar owner's own meetings: only they may download Teams' recording
                                       **({"organizer": True} if a is ev.get("organizer") and ev.get("isOrganizer") else {})}
                                      for a in [*ev.get("attendees", []), ev.get("organizer") or {}]
                                      if a.get("emailAddress")]})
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
