"""Background worker: Postgres job queue + the meeting processing pipeline.

Run one or more:  python -m app.worker
Jobs are claimed with SELECT ... FOR UPDATE SKIP LOCKED, retried with exponential backoff (3 attempts),
and requeued if a worker dies mid-job (stale lock > 30 min). Every step is idempotent.
"""
import logging
import shutil
import time
import uuid
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, select, update

from . import ai, integrations, notes, stt
from .config import settings
from .models import (CalendarEvent, Chunk, Job, LLMCache, Meeting, MeetingAccess, Org, Segment, User, audit,
                     init_db, now, SessionLocal)
from .search import index_meeting
from .security import decrypt, encrypt, grant

log = logging.getLogger("worker")
MAX_ATTEMPTS = 3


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


def run_once(db) -> bool:
    db.execute(update(Job).where(Job.status == "running", Job.locked_at < now() - timedelta(minutes=30))
               .values(status="queued"))
    db.commit()
    j = claim(db)
    if not j:
        return False
    try:
        HANDLERS[j.kind](db, **j.payload)
        j.status = "done"
        db.commit()
    except Exception as e:  # noqa: BLE001 - any failure is recorded and retried
        db.rollback()
        log.exception("job %s %s failed", j.id, j.kind)
        j = db.get(Job, j.id)
        j.last_error = f"{type(e).__name__}: {e}"[:2000]
        if j.attempts < MAX_ATTEMPTS:
            j.status, j.run_after = "queued", now() + timedelta(seconds=30 * 2 ** j.attempts)
        else:
            j.status = "failed"
            if mid := j.payload.get("meeting_id"):
                db.execute(update(Meeting).where(Meeting.id == mid).values(status="failed", error=j.last_error))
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


def transcribe_meeting(db, m: Meeting, org: Org):
    """Fills segments. Reuses an identical recording's transcript (same sha256) at zero cost."""
    db.execute(delete(Segment).where(Segment.meeting_id == m.id))
    twin = db.scalar(select(Meeting).where(Meeting.org_id == m.org_id, Meeting.audio_sha256 == m.audio_sha256,
                                           Meeting.id != m.id, Meeting.status == "ready",
                                           Meeting.transcript_purged.is_(False)))
    if twin:
        for s in db.scalars(select(Segment).where(Segment.meeting_id == twin.id)):
            db.add(Segment(meeting_id=m.id, idx=s.idx, speaker=s.speaker, start=s.start, end=s.end, text=s.text))
        m.duration_s, m.billed_audio_s, m.language = twin.duration_s, 0, twin.language
        ai.record(db, "stt", "dedupe", "sha256", org_id=m.org_id, meeting_id=m.id, local_cache_hit=True)
        return
    audio, total, billed, offset = stt.prepare(m.audio_path, storage())
    t0 = time.monotonic()
    try:
        tr = stt.transcribe(audio, m.language)
    finally:  # the compressed copy must not outlive this call, even when the provider fails
        if audio != Path(m.audio_path):
            audio.unlink(missing_ok=True)
    latency = int((time.monotonic() - t0) * 1000)
    from .pricing import stt_cost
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


def _out_lang(org: Org) -> str:
    return org.pol("summary_language")


def process_meeting(db, meeting_id: int):
    m = db.get(Meeting, meeting_id)
    if not m or m.status == "ready":
        return
    org = db.get(Org, m.org_id)
    m.status, m.error = "processing", None
    db.commit()
    if not db.scalar(select(Segment.id).where(Segment.meeting_id == m.id).limit(1)):
        transcribe_meeting(db, m, org)
        db.commit()
    rows = _rows(db, m.id)
    if not rows:
        finalize(db, m, {"title": m.title, "summary": "No speech was detected in this recording.",
                         **{k: [] for k in notes.LIST_KEYS}}, {"empty": True})
        return
    s = settings()
    prompt = notes.build_prompt(rows, m.speaker_map or {}, m.title, m.started_at, m.participants or [], _out_lang(org))
    if (org.pol("processing_mode") == "batch" and s.llm_extract.startswith("anthropic:")
            and notes.est_tokens(prompt) <= s.map_reduce_threshold_tokens):
        bid = ai.batch_submit([{"custom_id": f"m{m.id}", "model_key": s.llm_extract, "system": notes.SYSTEM,
                                "user": prompt, "schema": notes.SCHEMA}])
        enqueue(db, "poll_batch", delay_s=120, meeting_id=m.id, batch_id=bid, polls=0)
        db.commit()
        return
    run_notes(db, m, org)


def run_notes(db, m: Meeting, org: Org, precomputed: dict | None = None):
    result, meta = notes.extract(db, rows=_rows(db, m.id), speaker_map=m.speaker_map or {}, title=m.title,
                                 when=m.started_at, participants=m.participants or [], out_lang=_out_lang(org),
                                 org_id=m.org_id, meeting_id=m.id, precomputed=precomputed)
    finalize(db, m, result, meta)


def poll_batch(db, meeting_id: int, batch_id: str, polls: int):
    m = db.get(Meeting, meeting_id)
    org = db.get(Org, m.org_id)
    res = ai.batch_results(db, batch_id, settings().llm_extract, "extract", org_id=m.org_id, meeting_id=m.id)
    if res is None:
        if polls > 200:  # ~24 h: the Batch API's own expiry; fall back to a normal call
            return run_notes(db, m, org)
        enqueue(db, "poll_batch", delay_s=min(600, 120 + polls * 60), meeting_id=m.id, batch_id=batch_id,
                polls=polls + 1)
        db.commit()
        return
    run_notes(db, m, org, precomputed=res.get(f"m{m.id}"))  # None -> normal call


def finalize(db, m: Meeting, result: dict, meta: dict):
    names = dict(m.speaker_map or {})
    for tag, name in (meta.get("speaker_names") or {}).items():
        names.setdefault(tag, name)  # never overwrite a name a user set by hand
    m.speaker_map = names
    if m.title in ("", "Untitled meeting") and result.get("title"):
        m.title = result["title"][:300]
    m.notes, m.notes_meta, m.status = result, meta, "ready"
    index_meeting(db, m)
    org = db.get(Org, m.org_id)
    if int(org.pol("audio_retention_days")) == 0 and m.audio_path:  # policy: keep no audio after processing
        Path(m.audio_path).unlink(missing_ok=True)
        m.audio_path = None
    if org.pol("auto_share") != "off" and not m.shared_at:
        enqueue(db, "share_notes", meeting_id=m.id)
    db.commit()


def share_notes(db, meeting_id: int, by_user_id: int | None = None):
    m = db.get(Meeting, meeting_id)
    org = db.get(Org, m.org_id)
    owner = db.get(User, m.owner_id)
    if org.pol("auto_share") == "owner" and by_user_id is None:
        to = [owner.email]
    else:
        to = list(db.scalars(select(MeetingAccess.email).where(MeetingAccess.meeting_id == m.id)))
    if not org.pol("share_external"):
        to = [e for e in to if e.endswith("@" + org.domain)]
    subject, html_body, text_body = integrations.render_notes_email(
        m, m.notes or {}, f"{settings().base_url}/meetings/{m.id}", m.speaker_map or {})
    if integrations.send_email(to, subject, html_body, text_body):
        m.shared_at = now()
        audit(db, db.get(User, by_user_id) if by_user_id else owner, "share_notes", f"meeting:{m.id}",
              recipients=len(to))
    db.commit()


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
            audit(db, None, "retention_purge", f"org:{org.id}", meetings=len(ids))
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
        except Exception:  # noqa: BLE001 - one user's expired token must not stop the others
            log.exception("calendar sync failed for user %s", u.id)
            db.rollback()


def sync_user_calendar(db, u: User):
    org = db.get(Org, u.org_id)
    access, rotated = integrations._token(u.idp, decrypt(u.refresh_token_enc))
    if rotated:
        u.refresh_token_enc = encrypt(rotated)
    for ev in integrations.list_events(u.idp, access):
        row = db.scalar(select(CalendarEvent).where(CalendarEvent.user_id == u.id,
                                                    CalendarEvent.external_id == ev["external_id"]))
        if row is None:
            row = CalendarEvent(org_id=u.org_id, user_id=u.id, external_id=ev["external_id"],
                                record=org.pol("auto_join") == "all")
            db.add(row)
        row.title, row.start, row.end, row.attendees = ev["title"], ev["start"], ev["end"], ev["attendees"]
        row.join_url, row.platform = ev["join_url"], integrations.detect_platform(ev["join_url"])
        if org.pol("auto_join") == "off":
            row.record = False
        db.flush()
        if row.record and row.platform and not row.meeting_id:
            schedule_bot(db, u, org, row)
    db.commit()


def schedule_bot(db, u: User, org: Org, ev: CalendarEvent):
    m = Meeting(org_id=org.id, owner_id=u.id, title=ev.title or "Meeting", source="bot", platform=ev.platform,
                meeting_url=ev.join_url, started_at=ev.start, status="scheduled",
                participants=ev.attendees or [],
                consent={"method": "bot_chat_announcement", "text": org.pol("consent_message"),
                         "by": u.email, "at": now().isoformat()})
    db.add(m)
    db.flush()
    grant(db, m, u.email, "owner")
    for a in ev.attendees or []:
        if a.get("email"):
            grant(db, m, a["email"], "viewer")
    m.bot_id = integrations.create_bot(ev.join_url, org.pol("consent_message"), join_at=ev.start)
    ev.meeting_id = m.id
    audit(db, u, "bot_scheduled", f"meeting:{m.id}", platform=ev.platform)


def fetch_bot_recording(db, meeting_id: int):
    m = db.get(Meeting, meeting_id)
    url = integrations.bot_recording_url(m.bot_id)
    if not url:
        raise RuntimeError("recording not available yet")  # retried with backoff
    dest = storage() / f"{m.id}_{uuid.uuid4().hex}.mp4"
    integrations.download(url, dest)
    m.audio_path, m.audio_sha256, m.status = str(dest), stt.sha256_file(dest), "queued"
    enqueue(db, "process_meeting", meeting_id=m.id)
    db.commit()


HANDLERS = {
    "process_meeting": process_meeting,
    "poll_batch": poll_batch,
    "share_notes": share_notes,
    "retention": retention,
    "sync_calendars": sync_calendars,
    "fetch_bot_recording": fetch_bot_recording,
}


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg is required")
    init_db()
    db = SessionLocal()()
    periodic = {"retention": (6 * 3600, 0.0), "sync_calendars": (600, 0.0)}
    log.info("worker started")
    while True:
        t = time.time()
        for kind, (every, last) in periodic.items():
            # ponytail: each worker schedules its own periodic jobs; both are idempotent, so duplicates
            # across workers are harmless. Move to a single scheduler if you run many workers.
            if t - last >= every:
                enqueue(db, kind)
                db.commit()
                periodic[kind] = (every, t)
        if not run_once(db):
            time.sleep(2)


if __name__ == "__main__":
    main()
