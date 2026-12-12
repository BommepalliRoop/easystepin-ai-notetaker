"""Database upgrades: a new database matches the models, and an existing one keeps its data."""
import uuid

from alembic import command
from alembic.script import ScriptDirectory
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app import models
from app.models import LLMCache, Meeting, User, engine
from conftest import login


def test_new_database_matches_the_models():
    cfg = Config("backend/alembic.ini")
    with engine().begin() as c:
        cfg.attributes["connection"] = c
        command.check(cfg)  # raises if models.py changed without a migration


def test_database_from_before_migrations_is_upgraded_in_place(monkeypatch):
    name = f"legacy_{uuid.uuid4().hex[:8]}"
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.execute(text(f"CREATE DATABASE {name}"))
    old = create_engine(make_url(str(engine().url.render_as_string(hide_password=False))).set(database=name))
    monkeypatch.setattr(models, "engine", lambda: old)
    with old.begin() as c:
        c.execute(text("CREATE EXTENSION vector"))
        cfg = Config("backend/alembic.ini")
        cfg.attributes["connection"] = c
        command.upgrade(cfg, "0001")
        c.execute(text("DROP TABLE alembic_version"))  # how create_all left it
        c.execute(text("INSERT INTO llm_cache VALUES ('k', '{\"text\": \"kept\"}', now())"))
    models.init_db()
    models.init_db()  # every restart runs it again
    with old.connect() as c:
        assert c.execute(text("SELECT response->>'text', meeting_id FROM llm_cache")).one() == ("kept", None)
        assert c.scalar(text("SELECT version_num FROM alembic_version")) == ScriptDirectory.from_config(cfg).get_current_head()
    old.dispose()


def test_deleting_a_meeting_deletes_its_cached_ai_answers(db):
    c = login("owner@cache.com")
    u = db.query(User).filter_by(email="owner@cache.com").one()
    m = Meeting(org_id=u.org_id, owner_id=u.id, title="x", status="ready")
    db.add(m)
    db.flush()
    db.add_all([models.MeetingAccess(meeting_id=m.id, email=u.email, role="owner"),
                LLMCache(key="mine", meeting_id=m.id, response={"text": "secret"}), LLMCache(key="other", response={"text": "x"})])
    db.commit()
    assert c.delete(f"/api/meetings/{m.id}").status_code == 200
    db.expire_all()
    assert db.get(LLMCache, "mine") is None and db.get(LLMCache, "other") is not None
