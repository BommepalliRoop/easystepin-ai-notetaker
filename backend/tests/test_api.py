"""End-to-end: upload -> worker -> notes, plus access control, Q&A grounding, dedupe, escalation, retention."""
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select, update

from app import ai, stt, worker
from app.models import AIUsage, Meeting, Segment, now
from conftest import login

TRANSCRIPT = [
    {"speaker": "S1", "start": 0.0, "end": 4.0, "text": "Hi everyone, I'm Anita. Let's review the Q1 launch plan."},
    {"speaker": "S2", "start": 4.5, "end": 9.0, "text": "The payment gateway integration is still blocked on the vendor."},
    {"speaker": "S1", "start": 9.5, "end": 14.0, "text": "Okay, we agreed to move the launch to the 15th of January."},
    {"speaker": "S2", "start": 14.5, "end": 18.0, "text": "I'll email the vendor about the API keys by Friday."},
]


def notes_responder(system, user, schema):
    if "QUESTION:" in user:  # Q&A call: one real citation, one invented
        key = user.split("[", 1)[1].split("]", 1)[0]
        return {"answer": f"The launch moved to 15 January [{key}] [m999:1].", "citations": [key, "m999:1"]}
    return {
        "title": "Q1 launch review", "language": "en",
        "summary": "The team reviewed the Q1 launch plan and moved the launch to 15 January.",
        "key_points": [{"text": "Payment gateway integration is blocked on the vendor", "refs": [1]}],
        "decisions": [{"text": "Move the launch to the 15th of January", "refs": [2]},
                      {"text": "Double the marketing budget", "refs": [42]}],  # hallucinated -> dropped
        "action_items": [{"task": "Email the vendor about the API keys", "owner": "S2", "due": "2026-12-11",
                          "due_text": "by Friday", "refs": [3]}],
        "open_questions": [],
        "speaker_names": [{"tag": "S1", "name": "Anita", "evidence_ref": 0}],
    }


def drain(db):
    while worker.run_once(db):
        pass


def upload(c, wav: Path, **form):
    with open(wav, "rb") as f:
        return c.post("/api/meetings", files={"file": ("standup.wav", f, "audio/wav")},
                      data={"title": "", "consent": "true", **form})


def test_full_flow_and_access_control(wav, db):
    stt.fake_segments = TRANSCRIPT
    ai.fake_responder = notes_responder
    a = login("anita@acme.com", "Anita Rao")
    r = upload(a, wav, participants="ravi@acme.com")
    assert r.status_code == 200, r.text
    mid = r.json()["id"]
    drain(db)

    m = a.get(f"/api/meetings/{mid}").json()
    assert m["status"] == "ready", m
    assert m["title"] == "Q1 launch review"
    assert [d["text"] for d in m["notes"]["decisions"]] == ["Move the launch to the 15th of January"]
    assert m["quality"]["dropped"] == 1
    assert m["speaker_map"] == {"S1": "Anita"}
    assert m["notes"]["action_items"][0]["owner"] == "S2" and m["notes"]["action_items"][0]["due"] == "2026-12-11"
    assert len(m["segments"]) == 4

    tasks = {u.task for u in db.scalars(select(AIUsage).where(AIUsage.meeting_id == mid))}
    assert {"stt", "extract"} <= tasks

    # participant can read; another member of the org cannot; another org cannot.
    ravi = login("ravi@acme.com")
    assert ravi.get(f"/api/meetings/{mid}").status_code == 200
    eve = login("eve@acme.com")
    other = login("mallory@evil.com")
    for c in (eve, other):
        assert c.get(f"/api/meetings/{mid}").status_code == 404
        assert c.get("/api/meetings").json() == []
        assert c.get("/api/search", params={"q": "launch January"}).json() == []
        assert c.post("/api/ask", json={"question": "When is the launch?", "meeting_id": mid}).status_code == 404
        assert c.post("/api/ask", json={"question": "When is the launch?"}).json()["citations"] == []
        assert c.get(f"/api/meetings/{mid}/audio").status_code == 404

    # viewer cannot edit or share; owner can share.
    assert ravi.patch(f"/api/meetings/{mid}", json={"title": "x"}).status_code == 403
    assert ravi.post(f"/api/meetings/{mid}/share", json={"emails": ["eve@acme.com"]}).status_code == 403
    assert a.post(f"/api/meetings/{mid}/share", json={"emails": ["eve@acme.com"]}).status_code == 200
    assert eve.get(f"/api/meetings/{mid}").status_code == 200
    assert a.post(f"/api/meetings/{mid}/share", json={"emails": ["x@gmail.com"]}).status_code == 403  # policy

    # search + grounded Q&A
    hits = a.get("/api/search", params={"q": "vendor API keys"}).json()
    assert hits and hits[0]["meeting_id"] == mid
    ans = a.post("/api/ask", json={"question": "When is the launch?", "meeting_id": mid}).json()
    assert [c["meeting_id"] for c in ans["citations"]] == [mid]
    assert "m999" not in ans["answer"]
    cross = a.post("/api/ask", json={"question": "When is the launch?"}).json()
    assert all(c["meeting_id"] == mid for c in cross["citations"])

    # identical re-upload reuses the transcript: no second paid STT call
    r2 = upload(a, wav, participants="ravi@acme.com")
    drain(db)
    paid_stt = db.scalar(select(func.count()).select_from(AIUsage).where(
        AIUsage.meeting_id == r2.json()["id"], AIUsage.task == "stt", AIUsage.local_cache_hit.is_(False)))
    assert paid_stt == 0
    # ... and the identical extraction prompt is served from the local LLM cache
    assert db.scalar(select(AIUsage.local_cache_hit).where(AIUsage.meeting_id == r2.json()["id"],
                                                           AIUsage.task == "extract"))

    # my action items
    items = a.get("/api/action-items").json()
    assert any(i["task"].startswith("Email the vendor") for i in items)


def test_escalates_when_cheap_model_output_fails_validation(wav, db):
    stt.fake_segments = TRANSCRIPT[:2] + [dict(TRANSCRIPT[2], text="We will keep reviewing the launch plan next week.")]
    calls = []

    def responder(system, user, schema):
        calls.append(1)
        good = notes_responder(system, user, schema)
        if len(calls) == 1:  # first (cheap) pass: mostly invented refs
            good["decisions"] = [{"text": "A", "refs": [77]}, {"text": "B", "refs": [78]}, {"text": "C", "refs": [79]}]
        return good

    ai.fake_responder = responder
    a = login("anita@acme.com")
    mid = upload(a, wav, title="Escalation check").json()["id"]
    drain(db)
    m = db.get(Meeting, mid)
    db.refresh(m)
    assert m.status == "ready" and m.notes_meta["escalated"] is True
    assert db.scalar(select(func.count()).select_from(AIUsage).where(AIUsage.meeting_id == mid,
                                                                     AIUsage.task == "extract_escalate")) == 1


def test_retention_purges_audio_and_transcripts(wav, db):
    stt.fake_segments = TRANSCRIPT
    ai.fake_responder = notes_responder
    a = login("anita@acme.com")
    mid = upload(a, wav, title="Old meeting").json()["id"]
    drain(db)
    pol = a.get("/api/admin/policy").json()
    assert a.put("/api/admin/policy", json=pol | {"audio_retention_days": 0, "transcript_retention_days": 30}).status_code == 200
    db.execute(update(Meeting).where(Meeting.id == mid).values(created_at=now() - timedelta(days=31)))
    db.commit()
    path = db.get(Meeting, mid).audio_path
    worker.retention(db)
    db.expire_all()
    m = db.get(Meeting, mid)
    assert m.audio_path is None and not Path(path).exists()
    assert m.transcript_purged and db.scalar(select(func.count()).select_from(Segment).where(Segment.meeting_id == mid)) == 0
    assert m.notes  # notes survive; raw transcript does not
    a.put("/api/admin/policy", json=pol)


def test_zero_day_audio_and_no_leftover_copies(wav, db, monkeypatch):
    stt.fake_segments = TRANSCRIPT
    ai.fake_responder = notes_responder
    a = login("anita@acme.com")
    pol = a.get("/api/admin/policy").json()
    a.put("/api/admin/policy", json=pol | {"audio_retention_days": 0})
    try:
        mid = upload(a, wav, title="Zero-day audio").json()["id"]
        drain(db)
        db.expire_all()
        assert db.get(Meeting, mid).audio_path is None  # deleted as soon as notes were ready
        assert a.get(f"/api/meetings/{mid}").json()["has_audio"] is False

        calls = []

        def boom(path, language=None):
            calls.append(Path(path))
            assert Path(path).exists()  # the compressed copy exists while the provider is called
            raise stt.STTError("provider down")
        monkeypatch.setattr(stt, "transcribe", boom)
        upload(a, wav, title="STT fails")  # same file as before: change its hash so dedupe misses
        db.execute(update(Meeting).where(Meeting.title == "STT fails").values(audio_sha256="f" * 64))
        db.commit()
        drain(db)
        assert calls and not any(c.exists() for c in calls)  # compressed copy removed despite the failure
    finally:
        a.put("/api/admin/policy", json=pol)


def test_security_guards(wav):
    a = login("anita@acme.com")
    assert a.post("/api/ask", json={"question": "hi"}, headers={"x-requested-with": ""}).status_code == 403  # CSRF
    with open(wav, "rb") as f:  # consent is mandatory
        r = a.post("/api/meetings", files={"file": ("a.wav", f, "audio/wav")}, data={"consent": "false"})
    assert r.status_code == 422
    member = login("ravi@acme.com")
    assert member.get("/api/admin/policy").status_code == 403
    assert member.get("/api/admin/usage").status_code == 403
    assert a.put("/api/admin/policy", json={"auto_join": "always"}).status_code == 422
    usage = a.get("/api/admin/usage").json()
    assert usage["total_cost_usd"] >= 0 and usage["by_model"]
    assert any(e["action"] == "policy_update" for e in a.get("/api/admin/audit").json())
    r = a.get("/api/me")
    assert r.headers["x-frame-options"] == "DENY" and "content-security-policy" in r.headers
