"""Database schema (Postgres + pgvector) and session helpers."""
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON, BigInteger, Boolean, Computed, DateTime, Float, ForeignKey, Index, Integer, Numeric,
    String, Text, create_engine, inspect, text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import settings

EMBED_DIM = 384
JSONType = JSON().with_variant(JSONB(), "postgresql")


def now() -> datetime:
    return datetime.now(timezone.utc)


def plausible(d: datetime) -> datetime:
    """For dates from outside. Near the years 1 and 9999 one can be stored, but not read back in the office's time zone."""
    if not 1900 <= d.year <= 2100:
        raise ValueError("Pick a date between 1900 and 2100")
    return d


# Org-level policy. Admins edit it in the Admin screen; every key has a safe default.
DEFAULT_POLICY = {
    "auto_join": "organizer_opt_in",  # off | organizer_opt_in | all
    "consent_message": (
        "EasyStepIn Notes is recording and transcribing this meeting to produce notes. "
        "Tell the organiser if you do not consent and the recording will be stopped."
    ),
    "audio_retention_days": 7,  # raw audio is the most sensitive and least useful artefact
    "transcript_retention_days": 365,
    "auto_share": "participants",  # off | owner | participants
    "share_external": False,  # email notes to addresses outside the org domain
    "redact_pii": False,  # mask emails/phones/IDs in transcripts before storage
    "processing_mode": "standard",  # standard | batch (50% cheaper LLM, minutes-to-hours latency)
    "summary_language": "auto",  # auto = language of the meeting; or ISO code like "en", "hi"
    "terms": [],  # names and words speech-to-text gets wrong; a small extra charge per hour, only when filled in
}


class Base(DeclarativeBase):
    pass


class Org(Base):
    __tablename__ = "orgs"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    domain: Mapped[str] = mapped_column(String(200), unique=True)
    policy: Mapped[dict] = mapped_column(JSONType, default=lambda: dict(DEFAULT_POLICY))
    # Its own AI provider, None = the server's: {provider, model, strong_model, url, key (Fernet-encrypted), hint}
    ai: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    def pol(self, key: str):
        return (self.policy or {}).get(key, DEFAULT_POLICY[key])


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    role: Mapped[str] = mapped_column(String(20), default="member")  # admin | member
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    idp: Mapped[str] = mapped_column(String(20), default="")  # microsoft | google | dev
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted, for calendar access
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Meeting(Base):
    __tablename__ = "meetings"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(300), default="Untitled meeting")
    source: Mapped[str] = mapped_column(String(20), default="upload")  # upload | bot
    platform: Mapped[str] = mapped_column(String(20), default="upload")  # zoom | teams | meet | upload
    meeting_url: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    duration_s: Mapped[float] = mapped_column(Float, default=0)
    billed_audio_s: Mapped[float] = mapped_column(Float, default=0)  # after silence trimming
    language: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|recording|processing|ready|failed
    error: Mapped[str | None] = mapped_column(Text)
    audio_path: Mapped[str | None] = mapped_column(Text)
    audio_sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    participants: Mapped[list] = mapped_column(JSONType, default=list)  # [{"name","email"}]
    speaker_map: Mapped[dict] = mapped_column(JSONType, default=dict)  # {"S1": "Priya Sharma"}
    notes: Mapped[dict | None] = mapped_column(JSONType)
    notes_meta: Mapped[dict | None] = mapped_column(JSONType)  # model, dropped items, escalated...
    progress: Mapped[dict | None] = mapped_column(JSONType)  # {"steps": [[step, started_at]], "audio_s", "speech_s", "reused", "economy"}
    consent: Mapped[dict | None] = mapped_column(JSONType)  # {"by","at","method","text"}
    bot_id: Mapped[str | None] = mapped_column(String(100), index=True)
    shared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    transcript_purged: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MeetingAccess(Base):
    """Who may read a meeting. Every read path (API, search, Q&A) filters through this table."""
    __tablename__ = "meeting_access"
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), primary_key=True)
    email: Mapped[str] = mapped_column(String(320), primary_key=True)
    role: Mapped[str] = mapped_column(String(20), default="viewer")  # owner | editor | viewer
    __table_args__ = (Index("ix_access_email", "email"),)


class Segment(Base):
    __tablename__ = "segments"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(Integer)  # stable id cited by the LLM
    speaker: Mapped[str] = mapped_column(String(20))  # S1, S2 ...
    start: Mapped[float] = mapped_column(Float)
    end: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)


class Chunk(Base):
    """Search unit: a window of consecutive segments, embedded locally."""
    __tablename__ = "chunks"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    seg_from: Mapped[int] = mapped_column(Integer)
    seg_to: Mapped[int] = mapped_column(Integer)
    start: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)
    embedding = mapped_column(Vector(EMBED_DIM))
    tsv = mapped_column(TSVECTOR, Computed("to_tsvector('simple', text)", persisted=True))
    __table_args__ = (Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),)


class Job(Base):
    """Postgres-backed work queue (SELECT ... FOR UPDATE SKIP LOCKED): no Redis to run or pay for."""
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AIUsage(Base):
    """One row per AI call (STT, LLM, embeddings): the source of every cost figure we report."""
    __tablename__ = "ai_usage"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    org_id: Mapped[int | None] = mapped_column(Integer, index=True)
    meeting_id: Mapped[int | None] = mapped_column(Integer, index=True)
    task: Mapped[str] = mapped_column(String(40))  # stt | extract | extract_escalate | qa | translate | embed
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(80))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)  # uncached input
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    audio_seconds: Mapped[float] = mapped_column(Float, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Numeric(12, 6), default=0)
    local_cache_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    batch: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class LLMCache(Base):
    """Exact-match response cache: identical (model, prompt) is never paid for twice."""
    __tablename__ = "llm_cache"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    meeting_id: Mapped[int | None] = mapped_column(Integer, index=True)  # deleted together with the meeting
    response: Mapped[dict] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CalendarEvent(Base):
    __tablename__ = "calendar_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(300))
    title: Mapped[str] = mapped_column(String(300), default="")
    start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    join_url: Mapped[str | None] = mapped_column(Text)
    platform: Mapped[str | None] = mapped_column(String(20))
    attendees: Mapped[list] = mapped_column(JSONType, default=list)
    record: Mapped[bool] = mapped_column(Boolean, default=False)
    meeting_id: Mapped[int | None] = mapped_column(Integer)
    __table_args__ = (Index("ux_cal_user_ext", "user_id", "external_id", unique=True),)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    org_id: Mapped[int | None] = mapped_column(Integer, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(60))
    target: Mapped[str] = mapped_column(String(120), default="")
    detail: Mapped[dict] = mapped_column(JSONType, default=dict)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


@lru_cache
def engine():
    # Dates come back in this zone whatever the database server is set to.
    return create_engine(settings().database_url, pool_pre_ping=True, pool_size=10, max_overflow=20,
                         connect_args={"options": f"-c timezone={settings().timezone}",
                                       "keepalives_idle": 60})  # firewalls drop quiet connections, and a job's lock with them


@lru_cache
def SessionLocal():
    return sessionmaker(engine(), expire_on_commit=False)


def get_db():
    db = SessionLocal()()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Bring the database to the current schema. One transaction: an upgrade that fails leaves nothing half done."""
    from alembic import command
    from alembic.config import Config
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations").replace("%", "%%"))
    with engine().begin() as c:
        # API and workers start together; the lock lets one migrate while the others wait.
        c.execute(text("SELECT pg_advisory_xact_lock(7342001)"))
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        cfg.attributes["connection"] = c
        tables = inspect(c).get_table_names()
        if "meetings" in tables and "alembic_version" not in tables:
            command.stamp(cfg, "0001")  # created before migrations existed
        command.upgrade(cfg, "head")


def audit(db, user, action: str, target: str = "", ip: str | None = None, **detail):
    db.add(AuditLog(org_id=getattr(user, "org_id", None), user_id=getattr(user, "id", None),
                    action=action, target=target, detail=detail, ip=ip))
