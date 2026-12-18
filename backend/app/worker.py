"""Background worker: Postgres job queue + the meeting processing pipeline.

Run one or more:  python -m app.worker
Jobs are claimed with SELECT ... FOR UPDATE SKIP LOCKED, retried with exponential backoff (3 attempts),
and requeued within a minute if a worker dies mid-job: a running job holds a Postgres advisory lock that vanishes
with its connection, so a slow job is never mistaken for a dead one. Every step is idempotent.
"""
import logging
import re
import shutil
import signal
import subprocess
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, func, or_, select, update

from . import ai, integrations, notes, stt
from .config import settings
from .models import (AuditLog, CalendarEvent, Chunk, Job, LLMCache, Meeting, MeetingAccess, Org, Segment, User, audit,
                     engine, init_db, now, plausible, SessionLocal)
from .pricing import stt_cost
from .search import index_meeting
from .security import decrypt, encrypt, grant

log = logging.getLogger("worker")
MAX_ATTEMPTS = 3
OUR_FILE = re.compile(r"(\d+_)?[0-9a-f]{32}\.(\w{1,7}|stt\.ogg)")
WITH_BOT = ("scheduled", "recording")  # the bot still has the meeting


# ------------------------------------------------------------------ queue

def enqueue(db, kind: str, delay_s: float = 0, **payload) -> Job:
    j = Job(kind=kind, payload=payload, run_after=now() + timedelta(seconds=delay_s))
    db.add(j)
    return j


def claim(db) -> Job | None:
    j = db.scalar(select(Job).where(Job.status == "queued", Job.run_after <= now())
                  .order_by(Job.id).limit(1).with_for_update(skip_locked=True))
    if j:
        j.status, j.locked_at, j.attempts = "running", now(), j.attempts + 1
        db.commit()
    return j


@contextmanager
def held(name: str):
    """Yields True if this process now holds the named lock, False if another one does. Uses its own connection, so
    the lock survives commits and disappears by itself if the process dies."""
    key = func.hashtextextended(name, 0)
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        got = c.scalar(select(func.pg_try_advisory_lock(key)))
        try:
            yield got
        finally:
            if got:
                c.execute(select(func.pg_advisory_unlock(key)))


def reclaim(db, grace_s: int = 30):
    """Requeue jobs whose worker died. The grace covers the moment between claiming a job and locking it."""
    for jid in db.scalars(select(Job.id).where(Job.status == "running",
                                               Job.locked_at < now() - timedelta(seconds=grace_s))).all():
        with held(f"job:{jid}") as dead:
            if dead and (j := db.get(Job, jid, populate_existing=True)).status == "running":
                log.warning("job %s %s: worker died, recovering", j.id, j.kind)
                _failed(db, j, "worker stopped unexpectedly")
    db.commit()


def _failed(db, j: Job, error: str, say: str = "Something went wrong while processing this meeting."):
    """`error` is for whoever runs the system; `say` is what people see on the meeting."""
    j.status, j.last_error = "failed", error[:2000]
    if j.attempts < MAX_ATTEMPTS:
        j.status, j.run_after = "queued", now() + timedelta(seconds=30 * 2 ** j.attempts)
    if mid := j.payload.get("meeting_id"):
        try:
            with db.begin_nested():
                _show_failure(db, j, mid, say)
        except Exception:  # noqa: BLE001 - one meeting that can't be read must not stop the worker for everyone
            log.exception("meeting %s can't show that job %s failed", mid, j.id)


def _show_failure(db, j: Job, mid: int, say: str):
    if j.status == "queued":
        m = db.get(Meeting, mid)
        if m and j.kind == "process_meeting" and m.status == "processing":  # say so, instead of timing a step that stopped
            m.progress = {**(m.progress or {"steps": []}), "retry_at": j.run_after.isoformat()}
        return
    if j.kind == "share_notes" and (m := db.get(Meeting, mid)):
        email_failed(m, "Sending failed three times. Use Share to send them again.")
    # a failed email must not turn finished notes into a failed meeting
    db.execute(update(Meeting).where(Meeting.id == mid, Meeting.status != "ready").values(status="failed", error=say))


def enqueue_periodic(db, kind: str, every_s: float):
    """One run per interval however many workers there are."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"periodic:{kind}", 0))))
    recent = select(Job.id).where(Job.kind == kind, or_(Job.status.in_(["queued", "running"]),
                                                        Job.created_at > now() - timedelta(seconds=every_s * 0.9)))
    if not db.scalar(recent.limit(1)):
        enqueue(db, kind)
    db.commit()


def run_once(db) -> bool:
    reclaim(db)
    j = claim(db)
    if not j:
        return False
    with held(f"job:{j.id}"):
        return _run(db, j)


def _run(db, j: Job) -> bool:
    try:
        HANDLERS[j.kind](db, **j.payload)
        j.status = "done"
        db.commit()
    except Exception as e:  # noqa: BLE001 - any failure is recorded and retried
        db.rollback()
        log.exception("job %s %s failed", j.id, j.kind)
        j = db.get(Job, j.id)
        if isinstance(e, stt.BadAudio):
            j.attempts = MAX_ATTEMPTS  # the file won't get better
            _failed(db, j, str(e), str(e))
        elif isinstance(e, integrations.DiskFull):  # the vendor keeps the recording for 7 days: Process again fetches it
            _failed(db, j, str(e), str(e))
        elif isinstance(e, ai.LLMError):
            _failed(db, j, f"LLMError: {e}", "The transcript is ready, but the AI service couldn't write the notes.")
        elif isinstance(e, stt.STTError):
            _failed(db, j, f"STTError: {e}", "The speech-to-text service couldn't process this recording.")
        else:
            _failed(db, j, f"{type(e).__name__}: {e}")
        db.commit()
    return True


# ------------------------------------------------------------------ pipeline

def storage() -> Path:
    p = Path(settings().storage_dir)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _rows(db, mid):
    return [(s.idx, s.speaker, s.start, s.text)
            for s in db.scalars(select(Segment).where(Segment.meeting_id == mid).order_by(Segment.idx))]


def step(db, m: Meeting, name: str, **facts):
    """Shown on the meeting page while it happens, so it is committed at once. Repeating the current step changes nothing."""
    p = m.progress or {"steps": []}
    again = p["steps"][-1:] and p["steps"][-1][0] == name  # a webhook sent twice, a recording looked for every minute
    m.progress = {**p, **facts, "steps": p["steps"] if again else [*p["steps"], [name, now().isoformat()]]}
    db.commit()


def transcribe_meeting(db, m: Meeting, org: Org, fresh: bool = False):
    """Fills segments. Reuses an identical recording's transcript (same sha256) at zero cost, unless it is in another
    language than the one asked for, or `fresh`: the person wants it done again."""
    db.execute(delete(Segment).where(Segment.meeting_id == m.id))
    db.commit()  # what follows can take an hour: don't keep a transaction open for it
    twin = None if fresh else db.scalar(
        select(Meeting).where(Meeting.org_id == m.org_id, Meeting.audio_sha256 == m.audio_sha256, Meeting.id != m.id,
                              Meeting.status == "ready", Meeting.transcript_purged.is_(False),
                              *([Meeting.language == m.language] if m.language else [])).limit(1))
    if twin:
        for s in db.scalars(select(Segment).where(Segment.meeting_id == twin.id)):
            db.add(Segment(meeting_id=m.id, idx=s.idx, speaker=s.speaker, start=s.start, end=s.end, text=s.text))
        m.duration_s, m.billed_audio_s, m.language = twin.duration_s, 0, twin.language
        m.notes_meta = {"stt_confidence": (twin.notes_meta or {}).get("stt_confidence")}
        m.progress = {**m.progress, "reused": True}
        ai.record(db, "stt", "dedupe", "sha256", org_id=m.org_id, meeting_id=m.id, local_cache_hit=True)
        return
    step(db, m, "preparing")
    audio, total, billed, offset = stt.prepare(m.audio_path, storage())
    m.progress = {**m.progress, "audio_s": round(total, 1), "speech_s": round(billed, 1)}
    if billed < 1:  # nothing but silence: don't pay to hear it
        audio.unlink(missing_ok=True)
        m.duration_s, m.billed_audio_s = total, 0
        return
    step(db, m, "transcribing")
    t0 = time.monotonic()
    try:
        tr = stt.transcribe(audio, m.language, terms=org.pol("terms"))
    finally:  # the compressed copy must not outlive this call, even when the provider fails
        if audio != Path(m.audio_path):
            audio.unlink(missing_ok=True)
    latency = int((time.monotonic() - t0) * 1000)
    ai.record(db, "stt", *tr.provider_model.split(":", 1), org_id=m.org_id, meeting_id=m.id,
              audio_seconds=billed, latency_ms=latency, cost=stt_cost(tr.provider_model, billed))
    if not tr.provider_model.startswith("fake:"):  # fake transcripts are already in original time
        for s in tr.segments:
            s.start, s.end = offset(s.start), offset(s.end)
    segs = notes.merge_turns(tr.segments)
    redact = org.pol("redact_pii")
    for i, s in enumerate(segs):
        db.add(Segment(meeting_id=m.id, idx=i, speaker=s.speaker, start=s.start, end=s.end,
                       text=stt.redact(s.text) if redact else s.text))
    m.duration_s, m.billed_audio_s, m.language = total, billed, tr.language
    m.notes_meta = {"stt_confidence": tr.confidence}


def name_speakers(db, m: Meeting):
    """The meeting platform knows who was speaking when, so S1 and S2 can get real names without guessing."""
    if m.source != "bot":
        return
    lengths = (m.progress or {}).get("parts") or []  # of the parts joined, as measured then
    try:
        if m.bot_id:
            turns = integrations.speaker_timeline(integrations.bot_details(m.bot_id))  # asked for again: its links expire
        elif m.platform == "meet":
            turns = meet_turns(db, m, lengths)
        elif m.platform == "zoom":
            turns = integrations.zoom_speaker_timeline(m.meeting_url, m.started_at, calendar_end(db, m), lengths)
        else:  # Teams' transcript, when the meeting was transcribed as well as recorded
            access = teams_token(db, m)
            turns = integrations.teams_speaker_timeline(access, teams_recordings(db, m, access), lengths)
    except Exception:  # noqa: BLE001 - nice to have; the notes still work with S1, S2
        log.exception("speaker timeline unavailable for meeting %s", m.id)
        return
    segs = db.scalars(select(Segment).where(Segment.meeting_id == m.id)).all()
    m.speaker_map = notes.names_from_timeline(segs, turns) | (m.speaker_map or {})  # names set by hand win


def process_meeting(db, meeting_id: int, fresh: bool = False):
    with held(f"meeting:{meeting_id}") as mine:
        if mine:
            _process(db, meeting_id, fresh)
        else:  # another worker has it: never pay for the same transcript twice, but look again in case it did not finish
            enqueue(db, "process_meeting", delay_s=60, meeting_id=meeting_id, fresh=fresh)


def _process(db, meeting_id: int, fresh: bool):
    m = db.get(Meeting, meeting_id, populate_existing=True)
    if not m or m.status == "ready":
        return
    org = db.get(Org, m.org_id)
    p = m.progress or {}
    m.status, m.error, m.progress = "processing", None, {"steps": [], "file": p.get("file"), **({"parts": p["parts"]} if p.get("parts") else {})}
    db.commit()
    if not db.scalar(select(Segment.id).where(Segment.meeting_id == m.id).limit(1)):
        transcribe_meeting(db, m, org, fresh)
        db.commit()  # paid for: safe from anything that goes wrong next
        name_speakers(db, m)
        db.commit()
    else:  # Process again: only the notes are written again
        m.progress = {**m.progress, "kept": True}
    rows = _rows(db, m.id)
    if not rows:
        finalize(db, m, {"title": m.title, "summary": "No speech was detected in this recording.",
                         **{k: [] for k in notes.LIST_KEYS}}, {"empty": True})
        return
    s = settings()
    step(db, m, "notes")
    prompt = notes.build_prompt(rows, m.speaker_map or {}, m.title, m.started_at, m.participants or [], org.pol("summary_language"), org.pol("terms"))
    model = ai.models(db, m.org_id)["extract"]
    if (org.pol("processing_mode") == "batch" and model.startswith("anthropic:")  # the half-price batch is Claude's
            and notes.est_tokens(prompt) <= s.map_reduce_threshold_tokens):
        m.progress = {**m.progress, "economy": True}
        bid = ai.batch_submit(db, [{"custom_id": f"m{m.id}", "model_key": model, "system": notes.SYSTEM,
                                    "user": prompt, "schema": notes.SCHEMA}], org_id=m.org_id)
        enqueue(db, "poll_batch", delay_s=120, meeting_id=m.id, batch_id=bid, polls=0, model=model)
        db.commit()
        return
    run_notes(db, m, org)


def run_notes(db, m: Meeting, org: Org, precomputed: dict | None = None):
    result, meta = notes.extract(db, rows=_rows(db, m.id), speaker_map=m.speaker_map or {}, title=m.title,
                                 when=m.started_at, participants=m.participants or [], out_lang=org.pol("summary_language"),
                                 org_id=m.org_id, meeting_id=m.id, precomputed=precomputed, terms=org.pol("terms"),
                                 spoken=m.language)
    finalize(db, m, result, meta)


def reindex(db, meeting_id: int):
    """Search again finds what a person corrected. In the worker, as reading a long meeting takes the local model a while."""
    with held(f"meeting:{meeting_id}") as mine:  # two at once would store every passage twice
        if not mine:
            enqueue(db, "reindex", delay_s=10, meeting_id=meeting_id)
        elif m := db.get(Meeting, meeting_id, populate_existing=True):
            index_meeting(db, m)
            db.commit()


def poll_batch(db, meeting_id: int, batch_id: str, polls: int, model: str = ""):
    m = db.get(Meeting, meeting_id)
    org = db.get(Org, m.org_id)
    res = ai.batch_results(db, batch_id, model or settings().llm_extract, "extract", org_id=m.org_id, meeting_id=m.id)
    if res is None:
        if polls > 200:  # ~24 h: the Batch API's own expiry; fall back to a normal call
            return run_notes(db, m, org)
        enqueue(db, "poll_batch", delay_s=min(600, 120 + polls * 60), meeting_id=m.id, batch_id=batch_id,
                polls=polls + 1, model=model)
        db.commit()
        return
    run_notes(db, m, org, precomputed=res.get(f"m{m.id}"))  # None -> normal call


def finalize(db, m: Meeting, result: dict, meta: dict):
    names = dict(m.speaker_map or {})
    for tag, name in (meta.get("speaker_names") or {}).items():
        names.setdefault(tag, name)  # never overwrite a name a user set by hand
    m.speaker_map = names
    if m.title in ("", "Untitled meeting", (m.progress or {}).get("file")) and result.get("title"):
        m.title = result["title"][:300]
    heard = {"stt_confidence": (m.notes_meta or {}).get("stt_confidence")}
    m.notes, m.notes_meta, m.status = result, meta | heard, "ready"
    p = m.progress or {"steps": []}
    m.progress = {**p, "steps": [*p["steps"], ["ready", now().isoformat()]]}
    index_meeting(db, m)
    org = db.get(Org, m.org_id)
    if int(org.pol("audio_retention_days")) == 0 and m.audio_path:  # policy: keep no audio after processing
        Path(m.audio_path).unlink(missing_ok=True)
        m.audio_path = None
    if m.bot_id:  # notes are done, so the vendor's copy has no further use
        enqueue(db, "delete_bot_media", bot_id=m.bot_id)
    if org.pol("auto_share") != "off" and not m.shared_at:
        enqueue(db, "share_notes", meeting_id=m.id)
    db.commit()


def share_notes(db, meeting_id: int, by_user_id: int | None = None, emails: list[str] | None = None):
    m = db.get(Meeting, meeting_id)
    org = db.get(Org, m.org_id)
    owner = db.get(User, m.owner_id)
    if emails:
        to = emails  # shared by hand: do not mail everyone else again
    elif org.pol("auto_share") == "owner" and by_user_id is None:
        to = [owner.email]
    else:
        to = list(db.scalars(select(MeetingAccess.email).where(MeetingAccess.meeting_id == m.id)))
    to = [e for e in to if integrations.EMAIL.fullmatch(e) and (org.pol("share_external") or e.endswith("@" + org.domain))]
    subject, html_body, text_body = integrations.render_notes_email(
        m, m.notes or {}, f"{settings().base_url}/meetings/{m.id}", m.speaker_map or {})
    sender = db.get(User, by_user_id) if by_user_id else owner  # who shared it by hand, else the meeting's owner
    sent = refused = False
    if to and sender.idp == "microsoft" and sender.refresh_token_enc:  # from their own mailbox
        try:
            sent = integrations.send_email(to, subject, html_body, text_body, ms_token(db, sender, "Mail.Send"))
        except integrations.httpx.HTTPStatusError as e:
            if e.response.status_code >= 500 or e.response.status_code in (408, 429):
                raise  # Microsoft having a bad moment: tried again
            log.warning("Microsoft refused Mail.Send for user %s (HTTP %s): trying SMTP", sender.id, e.response.status_code)
            refused = True  # no approval, or signed in before Mail.Send was asked for: a retry won't change that
    if not sent:
        sent = integrations.send_email(to, subject, html_body, text_body)  # by SMTP, if it is set up
    if sent:
        m.shared_at = now()
        m.notes_meta = {k: v for k, v in (m.notes_meta or {}).items() if k != "email_error"}
        audit(db, sender, "share_notes", f"meeting:{m.id}", recipients=len(to))
    elif to and refused:
        email_failed(m, f"Microsoft didn't let EasyStepIn Notes send email from {sender.email}, and no other way to send "
                        "email is set up. Signing in again may fix this, or an administrator may need to approve it.")
    elif to:
        email_failed(m, "No way to send email is set up. An administrator can set one up.")
    db.commit()


def email_failed(m: Meeting, why: str):
    """Shown to the meeting's owner, so notes that weren't emailed don't go unnoticed."""
    log.warning("notes of meeting %s not emailed: %s", m.id, why)
    m.notes_meta = {**(m.notes_meta or {}), "email_error": f"The notes weren't emailed. {why}"}


# ------------------------------------------------------------------ retention (privacy policy)

def retention(db):
    t = now()
    for org in db.scalars(select(Org)):
        audio_cut = t - timedelta(days=int(org.pol("audio_retention_days")))
        for m in db.scalars(select(Meeting).where(Meeting.org_id == org.id, Meeting.audio_path.is_not(None),
                                                  Meeting.created_at < audio_cut, Meeting.status.in_(["ready", "failed"]))):
            Path(m.audio_path).unlink(missing_ok=True)
            m.audio_path = None
        tr_cut = t - timedelta(days=int(org.pol("transcript_retention_days")))
        old = select(Meeting.id).where(Meeting.org_id == org.id, Meeting.created_at < tr_cut,
                                       Meeting.transcript_purged.is_(False))
        ids = list(db.scalars(old))
        if ids:
            db.execute(delete(Segment).where(Segment.meeting_id.in_(ids)))
            db.execute(delete(Chunk).where(Chunk.meeting_id.in_(ids), Chunk.seg_from >= 0))  # keep summary chunk
            db.execute(update(Meeting).where(Meeting.id.in_(ids)).values(transcript_purged=True))
            db.add(AuditLog(org_id=org.id, action="retention_purge", target=f"org:{org.id}", detail={"meetings": len(ids)}))
    # Files without a record (a crash while saving). Only names this app gives, in case STORAGE_DIR points somewhere else.
    owned = {Path(p).name for p in db.scalars(select(Meeting.audio_path).where(Meeting.audio_path.is_not(None)))}
    for f in storage().iterdir():
        if OUR_FILE.fullmatch(f.name) and f.name not in owned and f.is_file() and time.time() - f.stat().st_mtime > 86400:
            f.unlink(missing_ok=True)
    # Cached LLM outputs contain meeting content: never keep them longer than 30 days.
    db.execute(delete(LLMCache).where(LLMCache.created_at < t - timedelta(days=30)))
    db.execute(delete(Job).where(Job.status == "done", Job.created_at < t - timedelta(days=14)))
    db.commit()


def delete_meeting_files(m: Meeting):
    if m.audio_path:
        Path(m.audio_path).unlink(missing_ok=True)


# ------------------------------------------------------------------ calendar + bot

def sync_calendars(db):
    for u in db.scalars(select(User).where(User.refresh_token_enc.is_not(None), User.active.is_(True))):
        try:
            sync_user_calendar(db, u)
        except CalendarLost:
            link = f"{settings().base_url}/calendar"
            msg = "The notetaker has lost access to your calendar, so it won't join new meetings until you connect it again."
            try:
                integrations.send_email([u.email], "Reconnect your calendar to EasyStepIn Notes",
                                        integrations.branded("Reconnect your calendar", f"<p>{msg}</p>" + integrations.button(link, "Connect calendar")),
                                        f"{msg}\n\n{link}")
            except Exception:  # noqa: BLE001 - the app shows the same message
                log.exception("could not tell user %s their calendar is disconnected", u.id)
        except Exception:  # noqa: BLE001 - one user's failure must not stop the others
            db.rollback()  # first: after a failed write, even reading u.id raises again
            log.exception("calendar sync failed for user %s", u.id)


class CalendarLost(Exception):
    """The person revoked access, changed their password or was disabled: only signing in again can fix it."""


def calendar_token(db, u: User) -> str:
    try:
        access, rotated = integrations._token(u.idp, decrypt(u.refresh_token_enc))
    except integrations.httpx.HTTPStatusError as e:
        # Only these two mean this person's sign-in ended. invalid_client etc. is our setup: keep everyone connected.
        if not any(c in e.response.text for c in ("invalid_grant", "interaction_required")):
            raise
        u.refresh_token_enc = None
        audit(db, u, "calendar_disconnected", f"user:{u.id}")
        db.commit()
        raise CalendarLost from e
    if rotated:
        u.refresh_token_enc = encrypt(rotated)
        db.commit()
    return access


def sync_user_calendar(db, u: User):
    org = db.get(Org, u.org_id)
    access = calendar_token(db, u)
    events = integrations.list_events(u.idp, access)
    for ev in events:
        try:
            _sync_event(db, u, org, ev)
            db.commit()  # per event: keeps every booked bot on record and releases the per-meeting lock
        except Exception as e:  # noqa: BLE001 - one bad event must not block the rest; retried next sync
            db.rollback()
            log.exception("calendar event sync failed for user %s", u.id)
            if isinstance(e, integrations.httpx.HTTPStatusError) and e.response.status_code == 507:
                no_bot_free(db)
    if len(events) < 250:  # complete list: anything missing was cancelled, or moved out of the window
        seen = {ev["external_id"] for ev in events}
        for row in db.scalars(select(CalendarEvent).where(CalendarEvent.user_id == u.id, CalendarEvent.start > now(),
                                                          CalendarEvent.start < now() + timedelta(days=7))).all():
            if row.external_id not in seen:
                try:
                    row.record = False
                    release_bot(db, row)
                    db.delete(row)
                    db.commit()
                except Exception:  # noqa: BLE001
                    db.rollback()
                    log.exception("could not cancel bot for event %s", row.id)


def no_bot_free(db):
    """Recall.ai had no notetaker left for a meeting starting within 10 minutes: the next regular sync would be too late."""
    if not db.scalar(select(Job.id).where(Job.kind == "sync_calendars", Job.status == "queued").limit(1)):
        enqueue(db, "sync_calendars", delay_s=30)
        db.commit()


def _sync_event(db, u: User, org: Org, ev: dict):
    row = db.scalar(select(CalendarEvent).where(CalendarEvent.user_id == u.id,
                                                CalendarEvent.external_id == ev["external_id"]))
    if row is None:
        row = CalendarEvent(org_id=u.org_id, user_id=u.id, external_id=ev["external_id"],
                            record=org.pol("auto_join") == "all")
        db.add(row)
    row.title, row.attendees = (ev["title"] or "Meeting")[:300], ev["attendees"]
    row.start, row.end = plausible(ev["start"]), plausible(ev["end"])  # else this one invitation is left out
    row.join_url, row.platform = ev["join_url"], integrations.detect_platform(ev["join_url"])
    if org.pol("auto_join") == "off":
        row.record = False
    db.flush()
    if row.meeting_id:
        _follow_event(db, u, row)
    if row.platform and not row.meeting_id:
        book_notetaker(db, u, org, row)
    if not row.record:
        release_bot(db, row)


# One meeting = one notetaker = one record, however many attendees turn recording on.

def _lock_meeting(db, org_id: int, url: str):
    """Serialises booking per meeting until commit, so simultaneous syncs cannot both send a bot."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"{org_id}|{integrations.meeting_key(url)}", 0))))


def find_bot_meeting(db, org_id: int, url: str, start, end, statuses=None, exclude: int | None = None) -> Meeting | None:
    """The record already covering this call. Recurring meetings reuse one link, so time must match as well."""
    q = select(Meeting).where(Meeting.org_id == org_id, Meeting.source == "bot", Meeting.meeting_url.is_not(None),
                              Meeting.started_at >= start - timedelta(minutes=15), Meeting.started_at < end,
                              Meeting.status != "failed").order_by(Meeting.id)
    if statuses:
        q = q.where(Meeting.status.in_(statuses))
    key = integrations.meeting_key(url)
    return next((m for m in db.scalars(q) if m.id != exclude and integrations.meeting_key(m.meeting_url) == key), None)


def add_attendees(db, m: Meeting, attendees: list[dict]):
    known = {(p.get("email") or "").lower() for p in m.participants or []}
    new = [a for a in attendees or [] if a.get("email") and a["email"].lower() not in known]
    for a in new:
        grant(db, m, a["email"], "viewer")
    if new:
        m.participants = [*(m.participants or []), *new]
        audit(db, db.get(User, m.owner_id), "attendees_added", f"meeting:{m.id}", emails=[a["email"] for a in new])
    db.flush()


def book_notetaker(db, u: User, org: Org, ev: CalendarEvent) -> bool:
    """Join the existing record, or send the one bot. False = a bot is booked but this user is not on its invite."""
    _lock_meeting(db, org.id, ev.join_url)
    m = find_bot_meeting(db, org.id, ev.join_url, ev.start, ev.end)
    if m:
        # Knowing a link is not proof of an invitation: only people on the owner's invite get in.
        if db.get(MeetingAccess, (m.id, u.email)) is None:
            return False
        ev.meeting_id = m.id
    elif ev.record and settings().recall_api_key:  # no key yet: the first sync after it's added books the bot
        schedule_bot(db, u, org, ev)
    elif ev.record and ev.platform == "meet" and u.idp == "google":  # no bot: Meet records it, check_meet_recordings fetches it
        schedule_bot(db, u, org, ev, bot=False)
    elif ev.record and integrations.zoom_ready() and integrations.zoom_number(ev.join_url):  # no bot: Zoom records it
        schedule_bot(db, u, org, ev, bot=False)  # and check_zoom_recordings fetches it
    elif ev.record and ev.platform == "teams" and u.idp == "microsoft" and any(a.get("organizer") for a in ev.attendees or []):
        schedule_bot(db, u, org, ev, bot=False)  # no bot: Teams' own recording, which only the organiser may download
    db.flush()
    return True


def _follow_event(db, u: User, row: CalendarEvent):
    """Carry calendar changes (late invitees, new time or link) over to the booked notetaker."""
    m = db.get(Meeting, row.meeting_id)
    if not m:
        return  # the owner deleted the record: do not book again
    if m.owner_id == u.id:  # only the owner's invite can widen access
        add_attendees(db, m, row.attendees)
    if not row.platform or not m.meeting_url:
        return
    if m.status != "scheduled":
        if m.status != "recording" and row.start > now() and row.start > m.started_at + timedelta(minutes=15):
            row.meeting_id = None  # already recorded, then moved to a later date: that is a new call
            db.flush()
        return
    if m.started_at == row.start and integrations.meeting_key(m.meeting_url) == integrations.meeting_key(row.join_url):
        return
    _lock_meeting(db, m.org_id, row.join_url)
    other = find_bot_meeting(db, m.org_id, row.join_url, row.start, row.end, exclude=m.id)
    if other:  # an attendee who synced first already booked the new time: keep that one bot
        for a in db.scalars(select(MeetingAccess).where(MeetingAccess.meeting_id == m.id)).all():
            grant(db, other, a.email, a.role)
        db.execute(update(CalendarEvent).where(CalendarEvent.meeting_id == m.id).values(meeting_id=other.id))
        integrations.cancel_bot(m.bot_id)
        db.delete(m)
    else:
        consent = db.get(Org, m.org_id).pol("consent_message")
        m.bot_id = integrations.move_bot(m.bot_id, row.join_url, consent, row.start)
        m.started_at, m.meeting_url, m.platform = row.start, row.join_url, row.platform
    db.flush()


def release_bot(db, row: CalendarEvent):
    """Called when someone stops wanting a recording. The bot is cancelled only when nobody else wants it."""
    m = db.get(Meeting, row.meeting_id) if row.meeting_id else None
    if not m or m.status != "scheduled":
        return
    _lock_meeting(db, m.org_id, m.meeting_url)
    db.flush()
    if db.scalar(select(CalendarEvent.id).where(CalendarEvent.meeting_id == m.id, CalendarEvent.record.is_(True),
                                                CalendarEvent.id != row.id).limit(1)):
        return
    integrations.cancel_bot(m.bot_id)
    db.execute(update(CalendarEvent).where(CalendarEvent.meeting_id == m.id).values(meeting_id=None))
    audit(db, db.get(User, row.user_id), "bot_cancelled", f"meeting:{m.id}")
    db.delete(m)
    db.flush()


def schedule_bot(db, u: User, org: Org, ev: CalendarEvent, bot: bool = True):
    """bot=False: the meeting app records the call itself, and the worker downloads the file afterwards."""
    m = Meeting(org_id=org.id, owner_id=u.id, title=ev.title or "Meeting", source="bot", platform=ev.platform,
                meeting_url=ev.join_url, started_at=ev.start, status="scheduled",
                participants=ev.attendees or [],
                consent={"method": "bot_chat_announcement", "text": org.pol("consent_message"), "by": u.email, "at": now().isoformat()}
                if bot else {"method": "platform_recording_notice", "by": u.email, "at": now().isoformat()})
    db.add(m)
    db.flush()
    grant(db, m, u.email, "owner")
    for a in ev.attendees or []:
        if a.get("email"):
            grant(db, m, a["email"], "viewer")
    if bot:
        m.bot_id = integrations.create_bot(ev.join_url, org.pol("consent_message"), join_at=ev.start)
    ev.meeting_id = m.id
    audit(db, u, "bot_scheduled", f"meeting:{m.id}", platform=ev.platform)


def note_uninvited(db, m: Meeting, joined: list[str]):
    """Remember who joined without an invite so the owner can share with them.

    Access is never granted from this: anyone can type any display name when joining a call."""
    people, owner = list(m.participants or []), db.get(User, m.owner_id)
    known = [*people, {"name": owner.name, "email": owner.email}]
    new = [{"name": n, "email": "", "uninvited": True} for n in joined
           if n != integrations.BOT_NAME and not any(integrations.same_person(n, p) for p in known)]
    if new:
        m.participants = people + new


def fetch_bot_recording(db, meeting_id: int):
    with held(f"meeting:{meeting_id}") as mine:
        m = db.get(Meeting, meeting_id, populate_existing=True)
        # Webhooks are delivered at least once, and several events mean "done".
        if mine and m and not m.audio_path and m.status in WITH_BOT:
            _fetch(db, m)


def check_bots(db):
    """Safety net for lost webhooks: without it a meeting would say "Recording in progress" for ever. Teams' own
    recordings send nothing at all, so this is how they are found."""
    for m in db.scalars(select(Meeting).where(Meeting.source == "bot", Meeting.status.in_(WITH_BOT),
                                              Meeting.started_at < now() - timedelta(minutes=15))).all():
        if not m.bot_id:
            ended = calendar_end(db, m) or m.started_at
            if m.platform == "teams" and ended < now():  # Meet and Zoom have checks of their own. During the call, a
                # recording stopped and started again would be taken half made
                enqueue(db, "fetch_bot_recording", meeting_id=m.id)
                db.commit()
            continue
        try:
            bot = integrations.bot_details(m.bot_id)
            settled = integrations.bot_recording_url(bot) or integrations.why_no_recording(bot)
        except Exception:  # noqa: BLE001 - one bad bot must not hide the others
            log.exception("bot check failed for meeting %s", m.id)
            settled = None
        if settled:
            enqueue(db, "fetch_bot_recording", meeting_id=m.id)
        elif m.started_at < now() - timedelta(hours=12):  # "Process again" still works if the recording turns up
            m.status, m.error = "failed", "The notetaker never sent a recording. It may not have been let into the meeting."
        db.commit()


def ms_token(db, u: User, scope: str) -> str:
    """A request of its own per use, so that a missing admin approval can't disconnect anyone's calendar."""
    access, rotated = integrations._token("microsoft", decrypt(u.refresh_token_enc), scope)
    if rotated:
        u.refresh_token_enc = encrypt(rotated)
        db.commit()
    return access


def calendar_end(db, m: Meeting) -> datetime | None:
    """When the meeting is booked to end, if it came from a calendar."""
    return db.scalar(select(func.max(CalendarEvent.end)).where(CalendarEvent.meeting_id == m.id))


def teams_recordings(db, m: Meeting, access: str) -> list[dict]:
    """Within the calendar's time for it, when there is one: another meeting on the same link must not be joined in."""
    return integrations.teams_recordings(access, m.meeting_url, m.started_at, calendar_end(db, m))


def teams_token(db, m: Meeting) -> str:
    """The organiser's, as only they book Teams' recording."""
    return ms_token(db, db.get(User, m.owner_id), integrations.TEAMS_SCOPES)


def keep_sound(db, m: Meeting, parts: list[tuple[str, dict]]):
    """Downloads the meeting app's recording and keeps its sound only, as the bot does: nobody's camera or shared screen
    is kept. Someone who stops recording and starts again makes several parts: they are joined in order, so no part of
    the meeting is missing from the notes. Then the meeting is queued for its notes."""
    videos = [storage() / f"{m.id}_{uuid.uuid4().hex}.mp4" for _ in parts]
    dest = storage() / f"{m.id}_{uuid.uuid4().hex}.m4a"
    sound = (["-vn", "-c:a", "copy"] if len(parts) == 1 else  # one part: its sound as it is, no decoding
             ["-filter_complex", "".join(f"[{i}:a:0]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=0:a=1[a]",
              "-map", "[a]", "-c:a", "aac"])
    try:
        for (url, headers), video in zip(parts, videos):
            integrations.download(url, video, headers)
        # where each part begins in the sound joined, so its speakers get their names at the right moments
        lengths = [round(stt.duration(v), 3) for v in videos] if len(videos) > 1 else []
        subprocess.run(["ffmpeg", "-v", "error", "-y", *[x for v in videos for x in (*stt.ONLY, "-i", str(v))], *sound, str(dest)],
                       check=True)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    finally:
        for video in videos:
            video.unlink(missing_ok=True)
    m.audio_path, m.audio_sha256, m.status = str(dest), stt.sha256_file(dest), "queued"
    m.progress = {**(m.progress or {"steps": []}), "parts": lengths}
    enqueue(db, "process_meeting", meeting_id=m.id)


def _fetch_teams(db, m: Meeting):
    m.status = "recording"  # the call is over: Teams has the recording, if anyone made one
    step(db, m, "fetching")
    try:
        access = teams_token(db, m)
        recs = teams_recordings(db, m, access)
    except integrations.httpx.HTTPStatusError as e:
        if e.response.status_code not in (400, 401, 403):
            raise  # Microsoft having a bad moment: tried again
        m.status, m.error = "failed", ("Teams didn't let EasyStepIn Notes fetch this meeting's recording. An administrator "
                                       "may need to approve its access to Teams recordings, or the organiser may need to sign in again.")
        db.commit()
        return
    try:
        if recs:
            keep_sound(db, m, [(integrations.teams_content_url(r), {"Authorization": f"Bearer {access}"}) for r in recs])
        elif m.started_at < now() - timedelta(hours=12):  # "Process again" looks again
            m.status, m.error = "failed", "Nobody recorded this meeting in Teams."
    except integrations.DiskFull as e:  # Teams keeps the recording: check_bots asks again in 10 minutes
        log.warning("meeting %s: %s", m.id, e)
        if m.started_at < now() - timedelta(hours=12):
            m.status, m.error = "failed", str(e)
    db.commit()


def _fetch(db, m: Meeting):
    if not m.bot_id:  # Meet and Zoom: their own checks fetch it, now that "Process again" set it to "recording"
        return _fetch_teams(db, m) if m.platform == "teams" else None
    step(db, m, "fetching")
    bot = integrations.bot_details(m.bot_id)
    url = integrations.bot_recording_url(bot)
    if not url:
        if why := integrations.why_no_recording(bot):
            m.status, m.error = "failed", why
        else:  # still being prepared: look again. check_bots gives up after 12 hours, which ends this too
            enqueue(db, "fetch_bot_recording", delay_s=60, meeting_id=m.id)
        db.commit()
        return
    dest = storage() / f"{m.id}_{uuid.uuid4().hex}.mp3"
    integrations.download(url, dest)
    try:
        note_uninvited(db, m, integrations.joined_names(bot))
    except Exception:  # noqa: BLE001 - nice to have; never lose a recording over it
        log.exception("participant list unavailable for meeting %s", m.id)
    m.audio_path, m.audio_sha256, m.status = str(dest), stt.sha256_file(dest), "queued"
    enqueue(db, "process_meeting", meeting_id=m.id)
    db.commit()


# ------------------------------------------------------------------ Google Meet records the call itself (no bot)

def _meet_calls(db, m: Meeting) -> tuple[str | None, list[dict]]:
    """The calls on a Meet meeting's link. Google shows them only to the organizer, so every attendee who signed in with
    Google is asked in turn. Returns that person's access token too: the recording is in the organizer's Drive."""
    end = calendar_end(db, m) or m.started_at + timedelta(hours=1)
    for u in db.scalars(select(User).join(CalendarEvent, CalendarEvent.user_id == User.id).where(
            CalendarEvent.meeting_id == m.id, User.idp == "google", User.refresh_token_enc.is_not(None))).all():
        try:
            access = calendar_token(db, u)
            if calls := integrations.meet_calls(access, m.meeting_url, m.started_at, end):
                return access, calls
        except Exception:  # noqa: BLE001 - e.g. someone who signed in before Meet access was asked for: try the others
            log.exception("Meet lookup failed for meeting %s as user %s", m.id, u.id)
    return None, []


def meet_turns(db, m: Meeting, lengths=()) -> list[tuple[str, float, float]]:
    access, calls = _meet_calls(db, m)
    recs = integrations.meet_recordings(calls)
    return integrations.meet_speaker_timeline(access, recs, lengths) if recs else []


def check_meet_recordings(db):
    """Meet meetings with no Recall.ai bot: someone presses Record in Meet (or the host turned on auto-recording), and the
    file is downloaded from the organizer's Drive once Meet has saved it."""
    for mid in db.scalars(select(Meeting.id).where(Meeting.source == "bot", Meeting.platform == "meet", Meeting.bot_id.is_(None),
                                                    Meeting.status.in_(WITH_BOT), Meeting.started_at < now())).all():
        with held(f"meeting:{mid}") as mine:
            m = db.get(Meeting, mid, populate_existing=True)
            if not (mine and m and m.status in WITH_BOT and not m.audio_path):
                continue
            try:
                why = _fetch_meet(db, m)
            except Exception as e:  # noqa: BLE001 - tried again on the next round
                log.exception("Meet recording download failed for meeting %s", mid)
                db.rollback()
                why = str(e) if isinstance(e, integrations.DiskFull) else "The recording couldn't be downloaded from Google Drive."
            if why and m.started_at < now() - timedelta(hours=12):
                m.status, m.error = "failed", why
            db.commit()


def _fetch_meet(db, m: Meeting) -> str | None:
    """Downloads the recording once Meet has saved it. Until then, returns what to tell people if it never comes."""
    access, calls = _meet_calls(db, m)
    if not calls:
        return ("No Google Meet call was found for this meeting. Google shows it only to the meeting's organiser, who needs to "
                "sign in to EasyStepIn Notes with Google, or sign out and in again if they signed in before Meet recordings were set up.")
    if m.status == "scheduled":
        m.status = "recording"
        step(db, m, "recording")  # the call has begun
    recs = integrations.meet_recordings(calls)
    if not recs:
        return ("Google Meet didn't finish saving the recording." if any(c["recordings"] for c in calls)
                else "Nobody recorded this meeting in Google Meet.")
    step(db, m, "fetching")
    keep_sound(db, m, [(integrations.meet_file(r), {"Authorization": f"Bearer {access}"}) for r in recs])
    return None


def delete_bot_media(db, bot_id: str):
    integrations.delete_bot_media(bot_id)


# ------------------------------------------------------------------ Zoom records the call itself (no bot)

def check_zoom_recordings(db):
    """Zoom meetings with no Recall.ai bot: someone records to the Zoom cloud (or automatic cloud recording is on), and
    the file is downloaded once Zoom has prepared it. Zoom tells us nothing, so this looks every 10 minutes."""
    for mid in db.scalars(select(Meeting.id).where(Meeting.source == "bot", Meeting.platform == "zoom", Meeting.bot_id.is_(None),
                                                    Meeting.status.in_(WITH_BOT), Meeting.started_at < now())).all():
        with held(f"meeting:{mid}") as mine:
            m = db.get(Meeting, mid, populate_existing=True)
            if not (mine and m and m.status in WITH_BOT and not m.audio_path):
                continue
            try:
                why = _fetch_zoom(db, m)
            except Exception as e:  # noqa: BLE001 - tried again on the next round
                log.exception("Zoom recording download failed for meeting %s", mid)
                db.rollback()
                why = str(e) if isinstance(e, integrations.DiskFull) else "The recording couldn't be downloaded from Zoom."
            if why and m.started_at < now() - timedelta(hours=12):  # "Process again" looks once more
                m.status, m.error = "failed", why
            db.commit()


def _fetch_zoom(db, m: Meeting) -> str | None:
    """Downloads the recording once Zoom has prepared it. Until then, returns what to tell people if it never comes."""
    rec, _ = integrations.zoom_recording(m.meeting_url, m.started_at, end := calendar_end(db, m))
    if not rec:
        return "Nobody recorded this meeting to the Zoom cloud, or it was hosted in another company's Zoom account."
    m.status = "recording"
    if end and end > now() and integrations.zoom_own_link(rec):  # it can be started again before its booked end, and
        return None  # Zoom lists a call only once it is over: fetched after the end, so a call started again is joined in
    step(db, m, "fetching")  # the call is over, and was recorded
    parts = integrations.zoom_files(rec)
    if not parts:
        return "Zoom didn't finish preparing the recording."
    keep_sound(db, m, [(sound["download_url"], {"Authorization": f"Bearer {sound['token']}"}) for sound, _ in parts])
    return None


HANDLERS = {
    "delete_bot_media": delete_bot_media,
    "process_meeting": process_meeting,
    "poll_batch": poll_batch,
    "reindex": reindex,
    "share_notes": share_notes,
    "retention": retention,
    "sync_calendars": sync_calendars,
    "fetch_bot_recording": fetch_bot_recording,
    "check_bots": check_bots,
    "check_meet_recordings": check_meet_recordings,
    "check_zoom_recordings": check_zoom_recordings,
}


stopping = False


def stop(*_):
    """Finish the job in hand, then leave: a transcription cut off halfway has to be paid for again."""
    global stopping
    stopping = True


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg is required")
    init_db()
    db = SessionLocal()()
    periodic = {"retention": (6 * 3600, 0.0), "sync_calendars": (600, 0.0), "check_bots": (600, 0.0),
                "check_meet_recordings": (600, 0.0), "check_zoom_recordings": (600, 0.0)}
    log.info("worker started")
    while not stopping:
        t = time.time()
        for kind, (every, last) in periodic.items():
            if t - last >= every:
                enqueue_periodic(db, kind, every)
                periodic[kind] = (every, t)
        if not run_once(db):
            time.sleep(2)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)  # as PID 1 in Docker, Python would otherwise ignore it
    main()
