"""HTTP API + static web app.  Run: uvicorn app.main:app --app-dir backend"""
import json
import logging
import re
import shutil
import time
import unicodedata
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Annotated, Literal

import httpx
from cryptography.fernet import InvalidToken
from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from pydantic import AfterValidator, BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import case, delete, func, select, text
from sqlalchemy.exc import DataError
from starlette.middleware.sessions import SessionMiddleware

from . import ai, export, integrations, notes as notes_mod, pricing, search, security, stt, worker
from .config import WEB, settings
from .models import (DEFAULT_POLICY, AIUsage, AuditLog, CalendarEvent, Job, LLMCache, Meeting, MeetingAccess, Org, Segment,
                     User, audit, get_db, init_db, now, plausible)
from .security import current_user, grant, meeting_for, readable_ids, require_admin
from .security import router as auth_router
from .text import forms, words as split_words

log = logging.getLogger("api")


@asynccontextmanager
async def lifespan(_app):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    init_db()
    yield


app = FastAPI(title="EasyStepIn Notes", version="1.0.0", docs_url="/api/docs", openapi_url="/api/openapi.json",
              lifespan=lifespan)


# ------------------------------------------------------------------ middleware

MAX_BODY = 5 << 20  # recordings arrive in pieces of 4 MB, so no request needs more


@app.middleware("http")
async def guard(request: Request, call_next):
    # CSRF: state-changing API calls must carry a custom header, which browsers never attach cross-site
    # without a CORS preflight (that we do not allow). Webhooks are authenticated by signature instead.
    p = request.url.path
    if (request.method not in ("GET", "HEAD", "OPTIONS") and (p.startswith("/api") or p.startswith("/auth"))
            and request.headers.get("x-requested-with") != "esn"):
        return JSONResponse({"detail": "Missing CSRF header"}, status_code=403)
    # FastAPI reads the whole body before it checks who is asking, so the size has to be settled here.
    size = request.headers.get("content-length")
    if size is None and "transfer-encoding" in request.headers:
        return JSONResponse({"detail": "Say how large the request is"}, status_code=411)
    if int(size or 0) > MAX_BODY:
        return JSONResponse({"detail": "That request is too large"}, status_code=413)
    resp = await call_next(request)
    resp.headers.update({
        "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                   "media-src 'self' blob:; frame-ancestors 'none'; base-uri 'self'",
    })
    if settings().is_prod:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return resp


app.add_middleware(SessionMiddleware, secret_key=settings().secret_key, session_cookie="esn_session",
                   max_age=12 * 3600, same_site="lax", https_only=settings().is_prod)
app.include_router(auth_router)

_hits: dict[tuple, deque] = defaultdict(deque)


def rate_limit(key: tuple, per_minute: int):
    # ponytail: in-process limiter (per worker); move to the reverse proxy or Redis when scaling out.
    q, t = _hits[key], time.monotonic()
    while q and t - q[0] > 60:
        q.popleft()
    if len(q) >= per_minute:
        raise HTTPException(429, "Too many requests, slow down")
    q.append(t)


@app.exception_handler(worker.CalendarLost)
def calendar_lost(request: Request, exc):
    return JSONResponse({"detail": "Your calendar was disconnected. Connect it again."}, 409)


@app.exception_handler(integrations.NotSetUp)
def not_set_up(request: Request, exc):
    return JSONResponse({"detail": str(exc)}, 503)


@app.exception_handler(httpx.HTTPError)
def vendor_failed(request: Request, exc):
    log.error("outside service failed", exc_info=exc)
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 507:  # only Recall.ai sends this
        return JSONResponse({"detail": "All notetakers are busy right now. Try again in 30 seconds."}, 503)
    return JSONResponse({"detail": "An outside service didn't respond. Try again in a minute."}, 502)


@app.exception_handler(ai.LLMError)
def ai_failed(request: Request, exc):
    log.error("AI call failed: %s", exc)
    return JSONResponse({"detail": "The AI service couldn't answer. Try again in a minute."}, 502)


@app.exception_handler(DataError)
@app.exception_handler(UnicodeEncodeError)
def unfit(request: Request, exc):
    """The database can't hold it: a mistake in the request, not a crash of ours."""
    log.warning("refused %s %r: %s", request.method, request.url.path, getattr(exc, "orig", exc))
    return JSONResponse({"detail": "That can't be handled: a number is too large, or a character isn't allowed."}, 422)


@app.get("/healthz")
def healthz(db=Depends(get_db)):
    db.execute(text("select 1"))
    return {"ok": True}


def ip(request: Request) -> str | None:
    return request.client.host if request.client else None


# ------------------------------------------------------------------ me

@app.get("/api/me")
def me(user: User = Depends(current_user), db=Depends(get_db)):
    org = db.get(Org, user.org_id)
    return {"id": user.id, "email": user.email, "name": user.name, "role": user.role,
            "org": {"name": org.name, "domain": org.domain},
            "calendar_connected": bool(user.refresh_token_enc),
            "calendar_lost": user.idp in ("microsoft", "google") and not user.refresh_token_enc, "auto_join": org.pol("auto_join"),
            "consent_message": org.pol("consent_message"), "max_upload_mb": settings().max_upload_mb,
            "notetaker_ready": bool(settings().recall_api_key), "meet_recordings": user.idp == "google",
            "zoom_recordings": integrations.zoom_ready(), "teams_recordings": user.idp == "microsoft"}


# ------------------------------------------------------------------ meetings

UNCLEAR = 0.7  # below this the page warns that the recording was hard to hear. A first guess: tune it with bench --noise


def _step(m: Meeting) -> str | None:
    """What the meeting list shows instead of "Processing"."""
    p = m.progress or {}
    last = (p.get("steps") or [[None]])[-1][0]
    if m.status == "processing":
        return "retry" if p.get("retry_at") else last
    return last if m.status == "recording" and last == "fetching" else None


def _meeting_row(m: Meeting, role: str) -> dict:
    n = m.notes or {}
    return {"id": m.id, "title": m.title, "started_at": m.started_at.isoformat(), "duration_s": m.duration_s,
            "status": m.status, "platform": m.platform, "source": m.source, "role": role,
            "step": _step(m),
            "language": m.language, "summary": (n.get("summary") or "")[:280],
            "action_items": len(n.get("action_items") or []), "decisions": len(n.get("decisions") or []),
            # who spoke, by name, in the order the transcript numbers them: the list shows them in their speaker colours
            "speakers": sorted(([t, v] for t, v in (m.speaker_map or {}).items() if v), key=lambda tv: int("0" + "".join(c for c in tv[0] if c.isdigit())))}


@app.get("/api/meetings")
def list_meetings(limit: int = Query(50, ge=1), offset: int = Query(0, ge=0), user: User = Depends(current_user), db=Depends(get_db)):
    rows = db.execute(select(Meeting, MeetingAccess.role).join(MeetingAccess, MeetingAccess.meeting_id == Meeting.id)
                      .where(MeetingAccess.email == user.email, Meeting.org_id == user.org_id)
                      .order_by(Meeting.started_at.desc()).limit(min(limit, 200)).offset(offset)).all()
    return [_meeting_row(m, r) for m, r in rows]


@app.get("/api/search")
def search_meetings(q: str, meeting_id: int | None = None, user: User = Depends(current_user), db=Depends(get_db)):
    if not q.strip():
        return []
    rate_limit(("search", user.id), 60)
    terms = [w for w in split_words(q) if len(w) > 2] or split_words(q) or [q.lower()]  # no quotes or question marks
    alike = {w: forms(w) for w in terms}  # "fixing" finds "fix"
    has = lambda t, w: any(f in t for f in alike[w])
    out, seen = [], set()
    for h in search.search(db, user, q[:500], limit=20, meeting_id=meeting_id):
        if h["seg_from"] >= 0:  # a passage is several lines: the result opens the one with the words
            names = db.get(Meeting, h["meeting_id"]).speaker_map or {}
            said = lambda s: f"{names.get(s.speaker, s.speaker)}: {s.text}"
            segs = db.scalars(select(Segment).where(Segment.meeting_id == h["meeting_id"],
                                                    Segment.idx.between(h["seg_from"], h["seg_to"])).order_by(Segment.idx)).all()
            if not segs:
                continue  # being transcribed again: its lines are gone until then
            # Substrings, not \b: Indic vowel signs break word boundaries. A word in most lines ("the") says little, in any
            # language. No line has the words (found by meaning): the first
            lines = [unicodedata.normalize("NFC", said(s)).lower() for s in segs]  # as split_words has the query
            weight = {w: 1 / n for w in alike if (n := sum(has(t, w) for t in lines))}
            s = segs[max(range(len(segs)), key=lambda i: sum(v for w, v in weight.items() if has(lines[i], w)))]
            if (h["meeting_id"], s.idx) in seen:
                continue  # neighbouring passages share a line
            seen.add((h["meeting_id"], s.idx))
            turn = unicodedata.normalize("NFC", s.text)
            key = max((w for w in weight if has(turn.lower(), w)), key=weight.get, default=None)
            at = min(p for f in alike[key] if (p := turn.lower().find(f)) >= 0) if key else 0
            cut = turn.rfind(" ", 0, at - 30) if at > 100 else -1  # a long turn: start near the words (2 lines show)
            h |= {"line": s.idx, "line_start": s.start,
                  "line_text": said(s) if cut <= 0 else f"{names.get(s.speaker, s.speaker)}: …{turn[cut + 1:]}"}
        out.append(h)
    return out


def _emails(raw: str | list | None) -> list[str]:
    items = raw if isinstance(raw, list) else re.split(r"[,;\s]+", raw or "")
    out = []
    for e in items:
        e = e.strip().lower()
        if e:
            if not integrations.EMAIL.fullmatch(e) or len(e) > 320:
                raise HTTPException(422, f"Invalid email: {e}")
            out.append(e)
    return list(dict.fromkeys(out))


# What people record with, and how the browser should play it. Python only knows some of these by itself. Nothing else
# is ever named as a type: a file called page.html must not open as a page.
AUDIO_TYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg",
               ".aac": "audio/aac", ".flac": "audio/flac", ".amr": "audio/amr", ".wma": "audio/x-ms-wma", ".mp4": "video/mp4",
               ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".mkv": "video/x-matroska",
               ".avi": "video/x-msvideo", ".3gp": "video/3gpp"}
UploadKey = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]  # picked by the browser, new for each upload
When = Annotated[datetime, AfterValidator(plausible)]


def _part(user: User, key: str) -> Path:
    """An unfinished upload. Its name carries the person's id, so nobody can see, add to or use someone else's.
    Abandoned ones are swept after a day by worker.retention."""
    return worker.storage() / f"{user.id}_{key}.part"


def _size(p: Path) -> int:
    return p.stat().st_size if p.exists() else 0


@app.get("/api/uploads/{key}")
def upload_state(key: UploadKey, user: User = Depends(current_user)):
    return {"size": _size(_part(user, key))}


@app.put("/api/uploads/{key}")
def upload_piece(key: UploadKey, at: int = Query(ge=0), piece: bytes = Body(media_type="application/octet-stream"),
                 user: User = Depends(current_user)):
    """One piece of a recording, so a dropped connection costs seconds instead of the whole upload. Answers how much is
    here now, and the browser goes on from there. Sending a piece twice does no harm."""
    p = _part(user, key)
    have = _size(p)
    if at > have:
        return {"size": have}
    if at + len(piece) > settings().max_upload_mb << 20:
        p.unlink(missing_ok=True)
        raise HTTPException(413, f"File larger than {settings().max_upload_mb} MB")
    if not have:
        rate_limit(("upload", user.id), 20)
    if shutil.disk_usage(p.parent).free < 1 << 30:  # keep the last GB: the database usually shares this disk
        raise HTTPException(507, "The server has no room for recordings. Tell your administrator.")
    p.touch()
    with open(p, "r+b") as f:
        f.seek(at)
        f.write(piece)
    return {"size": _size(p)}


class NewMeeting(BaseModel):
    upload: UploadKey
    filename: str = ""
    size: int = Field(gt=0)
    title: str = Field("", max_length=300)
    participants: str = ""
    language: str = Field("", max_length=10)
    consent: bool = False
    started_at: When | None = None


@app.post("/api/meetings")
def create_meeting(body: NewMeeting, request: Request, user: User = Depends(current_user), db=Depends(get_db)):
    """Turns a finished upload into a meeting. Asking twice gives the same meeting: the first answer may have got lost."""
    if not body.consent:
        raise HTTPException(422, "Confirm that all participants consented to recording and transcription")
    org = db.get(Org, user.org_id)
    emails = _emails(body.participants)
    if not org.pol("share_external"):
        outside = [e for e in emails if not e.endswith("@" + org.domain)]
        if outside:
            raise HTTPException(422, f"External participants are not allowed by policy: {', '.join(outside)}")
    if body.upload == "0" * 32:  # the form's check before sending the file (web/src/Meetings.tsx): the details are fine
        return {"checked": True}
    part, ext = _part(user, body.upload), Path(body.filename).suffix.lower()
    dest = part.with_suffix(ext if ext in AUDIO_TYPES else ".bin")
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(str(dest), 0))))  # the same question twice at once
    if done := db.scalar(select(Meeting).where(Meeting.owner_id == user.id, Meeting.audio_path == str(dest))):
        return {"id": done.id, "status": done.status}
    if _size(part) == body.size:
        part.rename(dest)
    if _size(dest) != body.size:  # it can be there already, if something failed right after the renaming
        raise HTTPException(409, "The upload isn't complete. Try again.")
    if not stt.has_sound(dest):
        dest.unlink(missing_ok=True)
        raise HTTPException(422, str(stt.BadAudio()))
    when = body.started_at or now()
    file = Path(body.filename).stem.strip()[:300]  # the title until the notes suggest a better one
    m = Meeting(org_id=user.org_id, owner_id=user.id, title=body.title.strip() or file or "Untitled meeting",
                progress=None if body.title.strip() else {"steps": [], "file": file},
                source="upload", platform="upload", started_at=when if when.tzinfo else when.replace(tzinfo=timezone.utc),
                language=body.language.strip() or None, audio_path=str(dest), audio_sha256=stt.sha256_file(dest),
                participants=[{"email": e, "name": ""} for e in emails],
                consent={"method": "uploader_attestation", "by": user.email, "at": now().isoformat(),
                         "text": "Uploader confirmed all participants consented to recording and AI processing."})
    db.add(m)
    db.flush()
    grant(db, m, user.email, "owner")
    for e in emails:
        grant(db, m, e, "viewer")
    worker.enqueue(db, "process_meeting", meeting_id=m.id)
    audit(db, user, "upload", f"meeting:{m.id}", ip=ip(request), bytes=body.size)
    db.commit()
    return {"id": m.id, "status": m.status}


class BotJoin(BaseModel):
    meeting_url: str = Field(max_length=2000)
    title: str = Field("", max_length=300)
    participants: list[str] = []


@app.post("/api/meetings/bot")
def join_with_bot(body: BotJoin, request: Request, user: User = Depends(current_user), db=Depends(get_db)):
    org = db.get(Org, user.org_id)
    if org.pol("auto_join") == "off":
        raise HTTPException(403, "Meeting bots are disabled by your organisation's policy")
    platform = integrations.detect_platform(body.meeting_url)
    if not platform or not body.meeting_url.startswith("https://"):
        raise HTTPException(422, "Paste a Zoom, Microsoft Teams or Google Meet link")
    worker._lock_meeting(db, org.id, body.meeting_url)
    live = worker.find_bot_meeting(db, org.id, body.meeting_url, now() - timedelta(hours=12),
                                   now() + timedelta(minutes=15), statuses=("scheduled", "recording"))
    if live:  # one notetaker per meeting
        if db.get(MeetingAccess, (live.id, user.email)) is None:
            raise HTTPException(409, "A notetaker is already covering this meeting. Ask the organiser to share the notes with you.")
        return {"id": live.id, "status": live.status}
    m = Meeting(org_id=org.id, owner_id=user.id, title=body.title or f"{platform.title()} meeting", source="bot",
                platform=platform, meeting_url=body.meeting_url, status="recording",
                participants=[{"email": e, "name": ""} for e in _emails(body.participants)],
                consent={"method": "bot_chat_announcement", "text": org.pol("consent_message"), "by": user.email,
                         "at": now().isoformat()})
    db.add(m)
    db.flush()
    grant(db, m, user.email, "owner")
    for p in m.participants:
        grant(db, m, p["email"], "viewer")
    m.bot_id = integrations.create_bot(body.meeting_url, org.pol("consent_message"))
    audit(db, user, "bot_join", f"meeting:{m.id}", ip=ip(request), platform=platform)
    db.commit()
    return {"id": m.id, "status": m.status}


def _previous(db, user: User, m: Meeting) -> dict | None:
    """The last meeting in this series and what is still open from it. Plain SQL, no AI tokens."""
    earlier = db.scalars(select(Meeting).where(Meeting.id.in_(readable_ids(user)), Meeting.id != m.id,
                                               Meeting.status == "ready", Meeting.started_at < m.started_at)
                         .order_by(Meeting.started_at.desc()).limit(100)).all()

    def others(x):
        return {a.email for a in db.scalars(select(MeetingAccess).where(MeetingAccess.meeting_id == x.id))} - {user.email}
    key, title = m.meeting_url and integrations.meeting_key(m.meeting_url), m.title.strip().lower()
    for p in earlier:
        same_link = key and p.meeting_url and integrations.meeting_key(p.meeting_url) == key
        if same_link or (title and title == p.title.strip().lower()):
            a, b = others(m), others(p)
            if not (a & b or not (a or b)):
                continue  # a personal room, or a title like "1:1", reused with different people
            names = p.speaker_map or {}
            return {"id": p.id, "title": p.title, "started_at": p.started_at.isoformat(),
                    "open": [{"task": i["task"], "owner": names.get(i.get("owner"), i.get("owner")) or "",
                              "due": i.get("due"), "due_time": i.get("due_time")}
                             for i in (p.notes or {}).get("action_items", []) if not i.get("done")]}
    return None


def _ahead(db, m: Meeting) -> int | None:
    """Recordings that will be processed before this one. Only a count: nothing else about other companies' meetings."""
    if m.status != "queued":
        return None
    line = select(Job.id).where(Job.kind == "process_meeting", Job.status == "queued")
    mine = db.scalar(line.where(Job.payload["meeting_id"].as_integer() == m.id).order_by(Job.id).limit(1))
    return mine and db.scalar(select(func.count()).select_from(line.where(Job.id < mine).subquery()))


@app.get("/api/meetings/{mid}")
def get_meeting(mid: int, user: User = Depends(current_user), db=Depends(get_db)):
    m = meeting_for(db, user, mid)
    role = db.get(MeetingAccess, (m.id, user.email)).role
    segs = db.scalars(select(Segment).where(Segment.meeting_id == m.id).order_by(Segment.idx)).all()
    out = _meeting_row(m, role) | {
        "notes": m.notes, "speaker_map": m.speaker_map or {}, "participants": m.participants or [],
        "consent": m.consent, "error": m.error if m.status == "failed" else None,
        "transcript_purged": m.transcript_purged, "has_audio": bool(m.audio_path),
        "unclear": ((m.notes_meta or {}).get("stt_confidence") or 1) < UNCLEAR,
        "quality": (m.notes_meta or {}).get("validation"), "escalated": (m.notes_meta or {}).get("escalated"),
        "segments": [{"id": s.idx, "speaker": s.speaker, "start": s.start, "end": s.end, "text": s.text} for s in segs],
        "progress": m.progress, "ahead": _ahead(db, m), "now": now().isoformat(),
    }
    out["previous"] = _previous(db, user, m)
    out["my_tasks"] = [i for i, a in enumerate((m.notes or {}).get("action_items", [])) if _is_mine(user, _owner(m, a))]
    if role == "owner":
        have = {a.email for a in db.scalars(select(MeetingAccess).where(MeetingAccess.meeting_id == m.id))}
        out["uninvited"] = []
        for p in (p for p in m.participants or [] if p.get("uninvited")):
            hits = [u.email for u in db.scalars(select(User).where(User.org_id == m.org_id, User.active.is_(True)))
                    if integrations.name_tokens(u.name) == integrations.name_tokens(p["name"])]
            if not set(hits) & have:
                out["uninvited"].append({"name": p["name"], "suggest": hits[0] if len(hits) == 1 else None})
        out["access"] = [{"email": a.email, "role": a.role} for a in
                         db.scalars(select(MeetingAccess).where(MeetingAccess.meeting_id == m.id))]
        out["email_error"] = (m.notes_meta or {}).get("email_error")
    return out


class MeetingPatch(BaseModel):
    title: str | None = Field(None, max_length=300)
    speaker_map: dict[str, str] | None = None


@app.patch("/api/meetings/{mid}")
def patch_meeting(mid: int, body: MeetingPatch, user: User = Depends(current_user), db=Depends(get_db)):
    """Names for the speakers sent only (blank = no name), under a row lock: two people naming speakers keep both names."""
    m = meeting_for(db, user, mid, need="editor")
    db.refresh(m, with_for_update=True)
    if body.title is not None:
        m.title = body.title.strip() or m.title
    if body.speaker_map is not None:
        names = m.speaker_map | {k[:20]: v.strip()[:100] for k, v in body.speaker_map.items()}
        m.speaker_map = {k: v for k, v in names.items() if v}
    worker.enqueue(db, "reindex", meeting_id=m.id)
    audit(db, user, "edit_meeting", f"meeting:{m.id}")
    db.commit()
    return {"ok": True}


class TaskPatch(BaseModel):
    was: str  # the task as the person saw it: the list may have been rebuilt since
    done: bool = False
    task: str = Field("", pattern=r"\S", max_length=1000)
    owner: str | None = Field(None, max_length=100)
    due: date | None = None


@app.patch("/api/meetings/{mid}/action-items/{i}")
def patch_task(mid: int, i: int, body: TaskPatch, user: User = Depends(current_user), db=Depends(get_db)):
    """One task at a time under a row lock, so people editing the same meeting never undo each other."""
    m = meeting_for(db, user, mid)
    db.refresh(m, with_for_update=True)
    items = (m.notes or {}).get("action_items", [])
    if not 0 <= i < len(items) or items[i]["task"] != body.was:
        raise HTTPException(409, "These tasks have changed. Reload the page and try again.")
    change = body.model_dump(mode="json", exclude_unset=True, exclude={"was"})
    if change.keys() != {"done"} or not _is_mine(user, _owner(m, items[i])):  # your own task: view access is enough
        meeting_for(db, user, mid, need="editor")
    new = items[i] | change
    if change.keys() - {"done"}:
        new.pop("confidence", None)  # a person has checked it
    if "due" in change:
        new["due_text"] = new["due_time"] = None
    m.notes = m.notes | {"action_items": items[:i] + [new] + items[i + 1:]}
    if new["task"] != body.was:
        worker.enqueue(db, "reindex", meeting_id=m.id)
    audit(db, user, "edit_task", f"meeting:{m.id}", fields=sorted(change))
    db.commit()
    return new


class Reprocess(BaseModel):
    language: str = Field(max_length=10)  # write the transcript again in this language; "" = detect it


@app.post("/api/meetings/{mid}/reprocess")
def reprocess(mid: int, body: Reprocess | None = None, user: User = Depends(current_user), db=Depends(get_db)):
    m = meeting_for(db, user, mid, need="owner")
    db.refresh(m, with_for_update=True)
    if m.transcript_purged:
        raise HTTPException(409, "Transcript was deleted by the retention policy")
    if m.status not in ("ready", "failed"):
        raise HTTPException(409, "This meeting is already being processed")
    if body:
        if not m.audio_path:
            raise HTTPException(409, "The recording was already deleted, so it can't be transcribed again")
        # Speaker numbers are handed out anew, so the old names could end up on the wrong people.
        m.language, m.speaker_map, m.status, m.notes = body.language.strip() or None, {}, "queued", None
        db.execute(delete(Segment).where(Segment.meeting_id == m.id))
        worker.enqueue(db, "process_meeting", meeting_id=m.id, fresh=True)
        db.commit()
        return {"ok": True}
    has_text = db.scalar(select(Segment.id).where(Segment.meeting_id == m.id).limit(1))
    if m.audio_path or has_text:
        m.status, m.notes = "queued", None
        worker.enqueue(db, "process_meeting", meeting_id=m.id)
    elif m.source == "bot":  # the download failed, or Teams' recording turned up late: try again
        m.status = "recording"
        worker.enqueue(db, "fetch_bot_recording", meeting_id=m.id)
    elif m.source == "bot":  # no bot: the meeting app recorded it, and the worker's next look tries again
        m.status = "recording"
    else:
        raise HTTPException(409, "The recording is no longer available")
    db.commit()
    return {"ok": True}


class ShareBody(BaseModel):
    emails: list[str]
    role: Literal["viewer", "editor"] = "viewer"
    send_email: bool = True


@app.post("/api/meetings/{mid}/share")
def share(mid: int, body: ShareBody, request: Request, user: User = Depends(current_user), db=Depends(get_db)):
    m = meeting_for(db, user, mid, need="owner")
    org = db.get(Org, user.org_id)
    emails = _emails(body.emails)
    if not emails:
        raise HTTPException(422, "Enter at least one email address")
    if not org.pol("share_external") and any(not e.endswith("@" + org.domain) for e in emails):
        raise HTTPException(403, "Sharing outside the organisation is disabled by policy")
    for e in emails:
        grant(db, m, e, body.role)
    if body.send_email and m.status == "ready":
        worker.enqueue(db, "share_notes", meeting_id=m.id, by_user_id=user.id, emails=emails)
    audit(db, user, "share", f"meeting:{m.id}", ip=ip(request), emails=emails, role=body.role)
    db.commit()
    return {"ok": True}


@app.delete("/api/meetings/{mid}/access/{email}")
def revoke(mid: int, email: str, user: User = Depends(current_user), db=Depends(get_db)):
    m = meeting_for(db, user, mid, need="owner")
    acc = db.get(MeetingAccess, (m.id, email.lower()))
    if acc and acc.role != "owner":
        db.delete(acc)
        audit(db, user, "revoke", f"meeting:{m.id}", email=email)
        db.commit()
    return {"ok": True}


@app.post("/api/meetings/{mid}/stop-bot")
def stop_bot(mid: int, user: User = Depends(current_user), db=Depends(get_db)):
    m = meeting_for(db, user, mid, need="owner")
    if m.bot_id:
        integrations.stop_bot(m.bot_id)
        audit(db, user, "bot_stop", f"meeting:{m.id}")
        db.commit()
    return {"ok": True}


@app.delete("/api/meetings/{mid}")
def delete_meeting(mid: int, request: Request, user: User = Depends(current_user), db=Depends(get_db)):
    m = meeting_for(db, user, mid, need="owner")
    if m.bot_id and m.status == "scheduled":
        integrations.cancel_bot(m.bot_id)
    elif m.bot_id:
        if m.status == "recording":
            integrations.stop_bot(m.bot_id)
        worker.enqueue(db, "delete_bot_media", delay_s=60, bot_id=m.bot_id)  # give the bot time to leave
    worker.delete_meeting_files(m)
    audit(db, user, "delete_meeting", f"meeting:{m.id}", ip=ip(request), title=m.title)
    db.execute(delete(LLMCache).where(LLMCache.meeting_id == m.id))
    db.delete(m)
    db.commit()
    return {"ok": True}


@app.get("/api/meetings/{mid}/audio")
def audio(mid: int, user: User = Depends(current_user), db=Depends(get_db)):
    m = meeting_for(db, user, mid)
    if not m.audio_path or not Path(m.audio_path).exists():
        raise HTTPException(404, "Audio no longer available (retention policy)")
    return FileResponse(m.audio_path, media_type=AUDIO_TYPES.get(Path(m.audio_path).suffix, "application/octet-stream"))


class TranslateBody(BaseModel):
    lang: str = Field(min_length=2, max_length=20)


@app.post("/api/meetings/{mid}/translate")
def translate(mid: int, body: TranslateBody, user: User = Depends(current_user), db=Depends(get_db)):
    m = meeting_for(db, user, mid)
    if not m.notes:
        raise HTTPException(409, "Notes are not ready yet")
    rate_limit(("llm", user.id), 30)
    return notes_mod.translate(db, m.notes, body.lang, org_id=m.org_id, meeting_id=m.id)


class TranslateLines(BaseModel):
    lang: str = Field(min_length=2, max_length=20)
    after: int = Field(-1, ge=-1)  # the last line already translated: each call does one batch, so none runs for minutes


@app.post("/api/meetings/{mid}/translate-transcript")
def translate_transcript(mid: int, body: TranslateLines, user: User = Depends(current_user), db=Depends(get_db)):
    """The next batch of transcript lines in another language. The stored transcript is never changed.
    Answers {"lines": {id: text}, "next": the id to ask after, or null when that was the last batch}."""
    m = meeting_for(db, user, mid)
    if m.transcript_purged:
        raise HTTPException(409, "The transcript was deleted by the retention policy")
    segs = db.scalars(select(Segment).where(Segment.meeting_id == m.id, Segment.idx > body.after)
                      .order_by(Segment.idx)).all()
    batch, size = [], 0
    for s in segs:
        if batch and size + len(s.text) > notes_mod.LINES_BATCH_CHARS:
            break
        batch.append(s)
        size += len(s.text)
    if not batch:
        return {"lines": {}, "next": None}
    rate_limit(("llm-lines", user.id), 60)
    lines = notes_mod.translate_lines(db, [(s.idx, s.text) for s in batch], body.lang, org_id=m.org_id, meeting_id=m.id)
    return {"lines": lines, "next": batch[-1].idx if len(batch) < len(segs) else None}


@app.get("/api/meetings/{mid}/export.md", response_class=PlainTextResponse)
def export_md(mid: int, user: User = Depends(current_user), db=Depends(get_db)):
    m = meeting_for(db, user, mid)
    n, names = m.notes or {}, m.speaker_map or {}
    lines = [f"# {m.title}", f"_{m.started_at:%d %b %Y} · {round(m.duration_s / 60)} min_", "", "## Summary",
             n.get("summary", ""), "", "## Tasks"]
    lines += [f"- [{'x' if a.get('done') else ' '}] **{names.get(a.get('owner'), a.get('owner')) or 'Unassigned'}**: {a['task']}"
              + (f" ({due})" if (due := integrations.deadline(a)) else "")
              for a in n.get("action_items", [])]
    for key, label in (("decisions", "Decisions"), ("key_points", "Key points"), ("open_questions", "Open questions")):
        lines += ["", f"## {label}"] + [f"- {i['text']}" for i in n.get(key, [])]
    return "\n".join(lines)


@app.get("/api/meetings/{mid}/export.docx")
def export_docx(mid: int, user: User = Depends(current_user), db=Depends(get_db)):
    m = meeting_for(db, user, mid)
    segs = db.scalars(select(Segment).where(Segment.meeting_id == m.id).order_by(Segment.idx)).all()
    return Response(export.docx(m, segs), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"content-disposition": f'attachment; filename="meeting-{m.id}-notes.docx"'})


class AskBody(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    meeting_id: int | None = None


@app.post("/api/ask")
def ask(body: AskBody, user: User = Depends(current_user), db=Depends(get_db)):
    rate_limit(("llm", user.id), 30)
    try:
        return search.ask(db, user, body.question, body.meeting_id)
    except PermissionError:
        raise HTTPException(404, "Meeting not found")


def _owner(m: Meeting, item: dict) -> str:
    return (m.speaker_map or {}).get(item.get("owner"), item.get("owner")) or ""


def _is_mine(user: User, owner: str) -> bool:
    mine = {t for t in (user.name or "").lower().split() if len(t) > 2} | {user.email.split("@")[0].lower()}
    return bool(mine & set(owner.lower().split()))


@app.get("/api/action-items")
def my_action_items(user: User = Depends(current_user), db=Depends(get_db)):
    """Open action items across the user's meetings, with the ones owned by the user first."""
    rows = db.execute(select(Meeting, MeetingAccess.role).join(MeetingAccess, MeetingAccess.meeting_id == Meeting.id)
                      .where(MeetingAccess.email == user.email, Meeting.org_id == user.org_id, Meeting.status == "ready")
                      .order_by(Meeting.started_at.desc()).limit(100)).all()
    out = []
    for m, role in rows:
        for i, a in enumerate((m.notes or {}).get("action_items", [])):
            if a.get("done"):
                continue
            owner = _owner(m, a)
            mine = _is_mine(user, owner)
            out.append({"meeting_id": m.id, "meeting": m.title, "index": i, "task": a["task"], "owner": owner,
                        "due": a.get("due"), "due_text": a.get("due_text"), "due_time": a.get("due_time"),
                        "mine": mine, "can_tick": mine or role != "viewer"})
    return sorted(out, key=lambda x: (not x["mine"], x["due"] or "9999"))


# ------------------------------------------------------------------ calendar

@app.get("/api/calendar")
def calendar(user: User = Depends(current_user), db=Depends(get_db)):
    evs = db.scalars(select(CalendarEvent).where(CalendarEvent.user_id == user.id, CalendarEvent.end > now())
                     .order_by(CalendarEvent.start).limit(100)).all()
    return [{"id": e.id, "title": e.title, "start": e.start.isoformat(), "end": e.end.isoformat(),
             "platform": e.platform, "join_url": e.join_url, "record": e.record, "meeting_id": e.meeting_id,
             "attendees": len(e.attendees or [])} for e in evs]


class RecordToggle(BaseModel):
    record: bool


@app.post("/api/calendar/{eid}/record")
def toggle_record(eid: int, body: RecordToggle, user: User = Depends(current_user), db=Depends(get_db)):
    ev = db.get(CalendarEvent, eid)
    if not ev or ev.user_id != user.id:
        raise HTTPException(404)
    org = db.get(Org, user.org_id)
    if body.record and org.pol("auto_join") == "off":
        raise HTTPException(403, "Meeting bots are disabled by policy")
    ev.record = body.record
    note = None
    if not body.record:
        worker.release_bot(db, ev)
    elif ev.platform:
        if ev.meeting_id and not db.get(Meeting, ev.meeting_id):
            ev.meeting_id = None  # the earlier record was deleted
        if not ev.meeting_id and not worker.book_notetaker(db, user, org, ev):
            note = "A notetaker is already booked for this meeting. Ask the organiser to share the notes with you."
        elif not ev.meeting_id and ev.platform == "teams" and not settings().recall_api_key:
            note = ("Teams lets only the meeting's organiser fetch its recording. This meeting gets notes once its organiser "
                    "turns recording on here.")
    db.commit()
    return {"ok": True, "note": note}


@app.post("/api/calendar/sync")
def calendar_sync(user: User = Depends(current_user), db=Depends(get_db)):
    if not user.refresh_token_enc:
        raise HTTPException(409, "Sign in with Microsoft or Google to connect your calendar")
    worker.sync_user_calendar(db, user)
    return {"ok": True}


class NewEvent(BaseModel):
    title: str = Field(max_length=300)
    start: When
    minutes: int = Field(30, ge=5, le=600)
    attendees: list[str] = []
    record: bool = True


@app.post("/api/calendar/events")
def schedule_meeting(body: NewEvent, user: User = Depends(current_user), db=Depends(get_db)):
    if not user.refresh_token_enc:
        raise HTTPException(409, "Connect your calendar first")
    access = worker.calendar_token(db, user)
    start = body.start if body.start.tzinfo else body.start.replace(tzinfo=timezone.utc)
    ev = integrations.create_event(user.idp, access, body.title, start, body.minutes, _emails(body.attendees))
    row = CalendarEvent(org_id=user.org_id, user_id=user.id, external_id=ev["external_id"], title=body.title,
                        start=start, end=start + timedelta(minutes=body.minutes), join_url=ev["join_url"],
                        platform=integrations.detect_platform(ev["join_url"]), record=body.record,
                        attendees=[{"email": e, "name": ""} for e in _emails(body.attendees)])
    db.add(row)
    db.flush()
    if row.record and row.platform:
        worker.book_notetaker(db, user, db.get(Org, user.org_id), row)
    db.commit()
    return {"id": row.id, "join_url": row.join_url}


# ------------------------------------------------------------------ admin

class Policy(BaseModel):
    auto_join: Literal["off", "organizer_opt_in", "all"]
    consent_message: str = Field(min_length=20, max_length=500)  # the most Google Meet's chat accepts
    audio_retention_days: int = Field(ge=0, le=3650)
    transcript_retention_days: int = Field(ge=1, le=3650)
    auto_share: Literal["off", "owner", "participants"]
    share_external: bool
    redact_pii: bool
    processing_mode: Literal["standard", "batch"]
    summary_language: str = Field(min_length=2, max_length=10)
    terms: list[str] = []

    @field_validator("terms")
    @classmethod
    def _terms(cls, v):
        v = list({" ".join(t.split()).lower(): " ".join(t.split()) for t in reversed(v) if t.strip()}.values())[::-1]
        if len(v) > 50 or any(len(t) > 50 or len(t.split()) > 6 for t in v):  # the speech-to-text services' own limits
            raise ValueError("Use at most 50 company terms, each up to 6 words and 50 characters")
        return v


@app.get("/api/admin/policy")
def get_policy(admin: User = Depends(require_admin), db=Depends(get_db)):
    return DEFAULT_POLICY | (db.get(Org, admin.org_id).policy or {})


@app.put("/api/admin/policy")
def put_policy(body: Policy, request: Request, admin: User = Depends(require_admin), db=Depends(get_db)):
    org = db.get(Org, admin.org_id)
    before = DEFAULT_POLICY | (org.policy or {})
    org.policy = body.model_dump()
    audit(db, admin, "policy_update", f"org:{org.id}", ip=ip(request),
          changed={k: [before.get(k), v] for k, v in org.policy.items() if before.get(k) != v})
    db.commit()
    return org.policy


# ------------------------------------------------------------------ the organisation's own AI provider

Model = Annotated[str, StringConstraints(strip_whitespace=True, max_length=80, pattern=r"^\S*$")]  # as AIUsage.model


class AIChoice(BaseModel):
    provider: str
    model: Annotated[Model, StringConstraints(min_length=1)]
    strong_model: Model = ""  # for notes that fail the fact check; empty = the same model
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""
    key: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""  # empty = keep the saved one


def _ai_view(db, org: Org) -> dict:
    """Never the key: only its last four characters."""
    own, servers = org.ai or {}, ai.own_servers()
    return {"providers": [{"id": p, "name": n, "models": [k.split(":", 1)[1] for k in pricing.LLM if k.startswith(p + ":")],
                           "address": bool(ai.PROVIDERS.get(p, {}).get("hosts")), "servers": servers if p == "own" else []}
                          for p, n in ai.NAMES.items() if p != "own" or servers],  # offered once the server lists one
            "own": {k: own.get(k, "") for k in ("provider", "model", "strong_model", "url", "hint")} if own else None,
            "server": ai.models(db, None)}


@app.get("/api/admin/ai")
def get_ai(admin: User = Depends(require_admin), db=Depends(get_db)):
    return _ai_view(db, db.get(Org, admin.org_id))


@app.put("/api/admin/ai")
def put_ai(body: AIChoice, request: Request, admin: User = Depends(require_admin), db=Depends(get_db)):
    """Try the key and models with one small call each, then keep them, the key encrypted."""
    rate_limit(("ai_key", admin.id), 10)  # each save makes real calls
    org = db.get(Org, admin.org_id)
    old, name = org.ai or {}, ai.NAMES.get(body.provider)
    if not name:
        raise HTTPException(422, "Pick one of the listed AI providers")
    hosts = ai.PROVIDERS.get(body.provider, {}).get("hosts")
    # Only the provider's own domain, or for "own" a server listed in OWN_AI_SERVERS: any address would let an admin
    # make the server call machines inside its network
    if body.provider == "own":
        if body.url.rstrip("/") not in ai.own_servers():
            raise HTTPException(422, "Pick one of the servers listed in the server's OWN_AI_SERVERS")
    elif body.url and not (hosts and re.match(rf"https://[\w.-]+{re.escape(hosts)}(/|$)", body.url, re.I)):
        raise HTTPException(422, f"The address must start with https:// and end in {hosts}" if hosts else f"{name} takes no address")
    try:  # a saved key goes only to the provider and address it was entered for
        saved = security.decrypt(old["key"]) if (old.get("provider"), old.get("url", "")) == (body.provider, body.url) else None
    except InvalidToken:  # the server's FERNET_KEY changed
        saved = None
    key = body.key or saved
    if not key:
        raise HTTPException(422, f"Enter your {name} API key")
    sealed = security.encrypt(key)
    if not sealed:
        raise HTTPException(409, "The server can't store keys safely: whoever runs it must set FERNET_KEY first")
    choice = {"provider": body.provider, "model": body.model, "strong_model": body.strong_model, "url": body.url}
    try:
        ai.check(choice, key)
    except ai.LLMError as e:
        raise HTTPException(400, f"{name} didn't accept this: {e}") from None
    org.ai = choice | {"key": sealed, "hint": key[-4:]}
    audit(db, admin, "ai_provider_update", f"org:{org.id}", ip=ip(request), **choice, key_changed=bool(body.key))
    db.commit()
    return _ai_view(db, org)


@app.delete("/api/admin/ai")
def delete_ai(request: Request, admin: User = Depends(require_admin), db=Depends(get_db)):
    org = db.get(Org, admin.org_id)
    org.ai = None
    audit(db, admin, "ai_provider_remove", f"org:{org.id}", ip=ip(request))
    db.commit()
    return _ai_view(db, org)


@app.get("/api/admin/users")
def users(admin: User = Depends(require_admin), db=Depends(get_db)):
    return [{"id": u.id, "email": u.email, "name": u.name, "role": u.role, "active": u.active,
             "last_login": u.last_login.isoformat() if u.last_login else None}
            for u in db.scalars(select(User).where(User.org_id == admin.org_id).order_by(User.email))]


class UserPatch(BaseModel):
    role: Literal["admin", "member"] | None = None
    active: bool | None = None


@app.patch("/api/admin/users/{uid}")
def patch_user(uid: int, body: UserPatch, request: Request, admin: User = Depends(require_admin), db=Depends(get_db)):
    u = db.get(User, uid)
    if not u or u.org_id != admin.org_id:
        raise HTTPException(404)
    if u.id == admin.id and (body.role == "member" or body.active is False):
        raise HTTPException(409, "You cannot demote or disable yourself")
    if body.role:
        u.role = body.role
    if body.active is not None:
        u.active = body.active
    audit(db, admin, "user_update", f"user:{u.id}", ip=ip(request), **body.model_dump(exclude_none=True))
    db.commit()
    return {"ok": True}


@app.get("/api/admin/usage")
def usage(days: int = Query(30, ge=1), admin: User = Depends(require_admin), db=Depends(get_db)):
    days = min(days, 365)  # whole office days, today included, so the totals and the chart cover the same days
    office = ZoneInfo(settings().timezone)
    today = datetime.now(office).date()
    since = datetime.combine(today - timedelta(days=days - 1), datetime.min.time(), office)
    w = (AIUsage.org_id == admin.org_id, AIUsage.created_at >= since)
    by = db.execute(select(AIUsage.task, AIUsage.provider, AIUsage.model, func.count(),
                           func.sum(AIUsage.input_tokens), func.sum(AIUsage.cache_read_tokens),
                           func.sum(AIUsage.cache_write_tokens), func.sum(AIUsage.output_tokens),
                           func.sum(AIUsage.audio_seconds), func.sum(AIUsage.cost_usd),
                           func.avg(AIUsage.latency_ms), func.sum(case((AIUsage.local_cache_hit, 1), else_=0)))
                    .where(*w).group_by(AIUsage.task, AIUsage.provider, AIUsage.model)).all()
    day = func.date_trunc("day", AIUsage.created_at)
    spent = {d.date(): float(c or 0) for d, c in db.execute(select(day, func.sum(AIUsage.cost_usd)).where(*w).group_by(day))}
    mw = (Meeting.org_id == admin.org_id, Meeting.created_at >= since)
    hours = float(db.scalar(select(func.coalesce(func.sum(Meeting.duration_s), 0)).where(*mw, Meeting.status == "ready")) or 0) / 3600
    status = dict(db.execute(select(Meeting.status, func.count()).where(*mw).group_by(Meeting.status)).all())
    total = float(sum(r[9] or 0 for r in by))
    ready, failed = status.get("ready", 0), status.get("failed", 0)
    return {
        "days": days, "total_cost_usd": round(total, 4), "meeting_hours": round(hours, 2),
        "cost_per_meeting_hour": round(total / hours, 4) if hours else None,
        "meetings": status, "success_rate": round(ready / (ready + failed), 4) if ready + failed else None,
        "by_model": [{"task": r[0], "provider": r[1], "model": r[2], "calls": r[3], "input_tokens": r[4] or 0,
                      "cache_read_tokens": r[5] or 0, "cache_write_tokens": r[6] or 0, "output_tokens": r[7] or 0,
                      "audio_minutes": round((r[8] or 0) / 60, 1), "cost_usd": round(float(r[9] or 0), 4),
                      "avg_latency_ms": int(r[10] or 0), "local_cache_hits": r[11] or 0,
                      # $0 from calls the price table has no price for is not free: say so
                      "priced": r[11] == r[3] or f"{r[1]}:{r[2]}" in pricing.LLM | pricing.STT} for r in by],
        # every day of the period, so quiet days show as gaps in the chart. The connection's time zone is the office's
        "daily": [{"day": d.isoformat(), "cost_usd": round(spent.get(d, 0.0), 4)}
                  for d in (today - timedelta(days=i) for i in range(days - 1, -1, -1))],
    }


@app.get("/api/admin/audit")
def audit_log(limit: int = Query(200, ge=1), admin: User = Depends(require_admin), db=Depends(get_db)):
    rows = db.execute(select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.user_id)
                      .where(AuditLog.org_id == admin.org_id).order_by(AuditLog.id.desc()).limit(min(limit, 1000))).all()
    return [{"at": a.created_at.isoformat(), "user": e, "action": a.action, "target": a.target, "detail": a.detail,
             "ip": a.ip} for a, e in rows]


# ------------------------------------------------------------------ webhooks

@app.post("/webhooks/recall")
async def recall_webhook(request: Request, db=Depends(get_db)):
    body = await request.body()
    if not integrations.verify_svix(settings().recall_webhook_secret, request.headers, body):
        raise HTTPException(401, "Bad signature")
    ev = json.loads(body)
    data = ev.get("data") or {}
    bot_id = (data.get("bot") or {}).get("id")
    code = ((data.get("data") or {}).get("code") or ev.get("event", "")).split(".")[-1]
    m = db.scalar(select(Meeting).where(Meeting.bot_id == bot_id)) if bot_id else None
    if not m:
        return {"ok": True}
    if m.status not in worker.WITH_BOT:
        return {"ok": True}  # late or repeated event: never move a finished meeting backwards
    if code in ("in_call_recording", "recording"):
        m.status = "recording"
        worker.step(db, m, "recording")  # so a notetaker that was never let in isn't shown as having recorded
    elif code in ("done", "failed", "fatal"):  # the worker finds out whether there is a recording, and if not, why
        worker.enqueue(db, "fetch_bot_recording", meeting_id=m.id)
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ web app (built React bundle)

if WEB.exists():
    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        try:
            f = (WEB / path).resolve()
            ours = f.is_file() and WEB in f.parents
        except (OSError, ValueError):  # no file can have such a name
            ours = False
        if ours:
            hashed = f.parent == WEB / "assets"  # Vite fingerprints these, so they never change
            return FileResponse(f, headers={"cache-control": "public, max-age=31536000, immutable" if hashed else "no-cache"})
        if path.startswith(("api/", "auth/", "webhooks/", "assets/")):  # a script that is gone must not get the page instead
            raise HTTPException(404)
        return FileResponse(WEB / "index.html", headers={"cache-control": "no-cache"})
