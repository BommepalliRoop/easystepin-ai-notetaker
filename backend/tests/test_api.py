"""End-to-end: upload -> worker -> notes, plus access control, Q&A grounding, dedupe, escalation, retention."""
import json
import re
import shutil
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from authlib.integrations.base_client import MismatchingStateError, OAuthError
from joserfc.errors import BadSignatureError

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update

from app import ai, search, security, stt, worker
from app.config import WEB, settings
from app.main import app
from app.models import AIUsage, AuditLog, Job, Meeting, Org, Segment, User, engine, now
from conftest import chat, fake_service, login, send

TRANSCRIPT = [
    {"speaker": "S1", "start": 0.0, "end": 4.0, "text": "Hi everyone, I'm Anita. Let's review the Q1 launch plan."},
    {"speaker": "S2", "start": 4.5, "end": 9.0, "text": "The payment gateway integration is still blocked on the vendor."},
    {"speaker": "S1", "start": 9.5, "end": 14.0, "text": "Okay, we agreed to move the launch to the 15th of January."},
    {"speaker": "S2", "start": 14.5, "end": 18.0, "text": "I'll email the vendor about the API keys by Friday."},
]


DUE = (date.today() + timedelta(days=(3 - date.today().weekday()) % 7 + 1)).isoformat()  # the next Friday, as said: never past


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
        "action_items": [{"task": "Email the vendor about the API keys", "owner": "S2", "due": DUE,
                          "due_text": "by Friday", "refs": [3]}],
        "open_questions": [],
        "speaker_names": [{"tag": "S1", "name": "Anita", "evidence_ref": 0}],
    }


def drain(db):
    while worker.run_once(db):
        pass


def upload(c, wav: Path, **form):
    return send(c, wav.read_bytes(), **form)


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
    assert next(r for r in a.get("/api/meetings").json() if r["id"] == mid)["speakers"] == [["S1", "Anita"]]
    assert m["notes"]["action_items"][0]["owner"] == "S2" and m["notes"]["action_items"][0]["due"] == DUE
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

    # running the organisation does not mean reading its meetings
    private = upload(ravi, wav, title="Not for the admin").json()["id"]
    assert a.get("/api/me").json()["role"] == "admin"
    assert a.get(f"/api/meetings/{private}").status_code == 404 and a.delete(f"/api/meetings/{private}").status_code == 404
    assert ravi.delete(f"/api/meetings/{private}").status_code == 200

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

        def boom(path, language=None, **_):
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
    assert upload(a, wav, consent=False).status_code == 422  # consent is mandatory
    member = login("ravi@acme.com")
    assert member.get("/api/admin/policy").status_code == 403
    assert member.get("/api/admin/usage").status_code == 403
    assert a.put("/api/admin/policy", json={"auto_join": "always"}).status_code == 422
    usage = a.get("/api/admin/usage").json()
    assert usage["total_cost_usd"] >= 0 and usage["by_model"]
    days = [d["day"] for d in usage["daily"]]  # every day of the period, oldest first, quiet days at 0
    assert len(days) == 30 and days == sorted(days) and len(set(days)) == 30
    assert abs(sum(d["cost_usd"] for d in usage["daily"]) - usage["total_cost_usd"]) < 0.001  # no spending falls outside the chart
    assert any(e["action"] == "policy_update" for e in a.get("/api/admin/audit").json())
    r = a.get("/api/me")
    assert r.headers["x-frame-options"] == "DENY" and "content-security-policy" in r.headers


def test_meeting_date_is_the_office_day_and_bad_input_is_refused(wav, db):
    seen = []
    stt.fake_segments = TRANSCRIPT
    ai.fake_responder = lambda s, u, sc: seen.append(u) or notes_responder(s, u, sc)
    a = login("anita@acme.com")
    r = upload(a, wav, title="Late call", started_at="2026-12-09T20:00:00Z")  # 01:30 the next day in India
    assert r.status_code == 200, r.text
    db.execute(update(Meeting).where(Meeting.id == r.json()["id"]).values(audio_sha256="d" * 64))
    db.commit()
    drain(db)
    assert "DATE: 2026-12-10 (Thursday)" in seen[0]
    for when in ("last week", "9999-12-31T23:59:59Z", "0001-01-01T00:00:00+14:00"):  # the last two can't be read back
        assert upload(a, wav, started_at=when).status_code == 422, when
        assert a.post("/api/calendar/events", json={"title": "x", "start": when}).status_code == 422, when
    for url in ("/api/meetings?offset=-1", "/api/meetings?limit=-1", "/api/admin/usage?days=-1", "/api/admin/audit?limit=-1"):
        assert a.get(url).status_code == 422, url
    pol = a.get("/api/admin/policy").json()
    assert a.put("/api/admin/policy", json=pol | {"consent_message": "x" * 501}).status_code == 422


def test_an_address_is_one_plain_address(wav, db, monkeypatch):
    """Two in one went round "no sharing outside the company": the notes were emailed to the first."""
    stt.fake_segments, ai.fake_responder = TRANSCRIPT, notes_responder
    a = login("a@plain.com")
    mid = upload(a, wav, participants="b@plain.com c@plain.com;d@plain.com,\n o'neil+notes@plain.com ").json()["id"]
    on_it = lambda: {x["email"] for x in a.get(f"/api/meetings/{mid}").json()["access"]}
    people = {"a@plain.com", "b@plain.com", "c@plain.com", "d@plain.com", "o'neil+notes@plain.com"}
    assert on_it() == people
    drain(db)
    sent = []
    monkeypatch.setattr(worker.integrations, "send_email", lambda to, *_: sent.append(set(to)) or True)
    share = lambda *emails: a.post(f"/api/meetings/{mid}/share", json={"emails": emails}).status_code
    for bad in ("evil@out.com, x@plain.com", "evil@out.com x@plain.com", "evil@out.com\nBcc: x@plain.com", "<evil@out.com>x@plain.com",
                '"evil@out.com"@plain.com', "x@@plain.com", "@plain.com", "x@plain.com."):
        assert share("b@plain.com", bad) in (403, 422), bad
    assert share() == 422 and share(" ") == 422  # nobody named must not mean everybody
    drain(db)
    assert on_it() == people and not sent
    security.grant(db, db.get(Meeting, mid), "evil@out.com, x@plain.com", "viewer")  # kept from before, or from a calendar
    db.commit()
    worker.share_notes(db, mid)
    assert sent == [people]


def test_details_are_checked_without_the_recording(wav):
    """The form asks first, so a mistyped address isn't found out only after 400 MB were sent."""
    a = login("a@early.com")
    ask = lambda **kw: a.post("/api/meetings", json={"upload": "0" * 32, "size": 1, "consent": True} | kw)
    assert ask(participants="b@early.com").status_code == 409  # nothing wrong but the missing recording
    for bad in ({"participants": "b@early"}, {"participants": "b@gmail.com"}, {"started_at": "0026-12-16T10:00:00Z"}, {"consent": False}):
        assert ask(**bad).status_code == 422, bad


def test_what_the_database_cannot_hold_is_refused_not_a_crash(wav):
    a = login("a@hold.com")
    mid = upload(a, wav).json()["id"]
    policy = a.get("/api/admin/policy").json()
    big, nul, half = 2 ** 63, "a\x00b", '"a\\ud800b"'  # a number too big, a character it has no room for, half a character
    for r in (a.get(f"/api/meetings/{big}"), a.get(f"/api/meetings?offset={big}"), a.get(f"/api/search?q=x&meeting_id={2 ** 40}"),
              a.get("/api/search", params={"q": nul}), a.patch(f"/api/meetings/{mid}", json={"title": nul}),
              a.patch(f"/api/meetings/{mid}", content=f'{{"title": {half}}}', headers={"content-type": "application/json"}),
              a.put("/api/admin/policy", json=policy | {"consent_message": nul * 20}), upload(a, wav, title=nul),
              upload(a, wav, language="\x00")):
        assert r.status_code == 422 and "can't be" in r.json()["detail"], (r.request.url, r.text)
        assert r.headers["x-frame-options"] == "DENY"
    assert a.get(f"/api/meetings/{mid}").json()["title"] == "standup"


def test_unreadable_upload_is_refused_and_not_kept(wav, db):
    a = login("anita@acme.com")
    before = set(worker.storage().iterdir())
    r = send(a, b"just text" * 99, "notes.mp3")
    assert r.status_code == 422 and "sound" in r.json()["detail"]
    assert set(worker.storage().iterdir()) == before


def test_interrupted_upload_continues_where_it_stopped(wav):
    a, other, data, key = login("anita@acme.com"), login("ravi@acme.com"), wav.read_bytes(), uuid.uuid4().hex
    url, new = f"/api/uploads/{key}", {"upload": key, "filename": "a.part", "size": len(data), "consent": True}
    assert a.get(url).json() == {"size": 0}
    assert a.put(f"{url}?at=0", content=data[:1000]).json() == {"size": 1000}
    assert a.put(f"{url}?at=0", content=data[:1000]).json() == {"size": 1000}  # the answer got lost, so it is sent again
    assert a.put(f"{url}?at=5000", content=data[5000:]).json() == {"size": 1000}  # never leaves a hole
    assert a.post("/api/meetings", json=new).status_code == 409  # not complete yet
    assert other.get(url).json() == {"size": 0}  # nobody sees or adds to another person's upload
    other.put(f"{url}?at=0", content=b"x" * 2000)
    assert a.get(url).json() == {"size": 1000}  # the page was closed and opened again
    a.put(f"{url}?at=1000", content=data[1000:])
    with ThreadPoolExecutor(4) as pool:  # the last answer got lost, so it is asked again: still one meeting
        [mid] = {r.json()["id"] for r in pool.map(lambda _: a.post("/api/meetings", json=new), range(4))}
    a.put(f"{url}?at=0", content=b"x" * 2000)  # a finished recording can't be changed any more
    assert a.get(f"/api/meetings/{mid}/audio").content == data


def test_file_is_checked_under_its_own_name(wav, monkeypatch):
    """ffmpeg falls back on the file's extension when the content alone doesn't say what it is."""
    seen, real = [], stt.has_sound
    monkeypatch.setattr(stt, "has_sound", lambda p: seen.append(p.suffix) or real(p))
    a = login("anita@acme.com")
    assert send(a, wav.read_bytes(), "Call.MP3").status_code == 200 and seen == [".mp3"]


def test_too_much_data_is_refused_before_it_is_stored(wav, monkeypatch):
    before = set(worker.storage().iterdir())
    stranger = TestClient(app, headers={"x-requested-with": "esn"})
    assert stranger.put(f"/api/uploads/{uuid.uuid4().hex}?at=0", content=b"x" * 1000).status_code == 401
    assert stranger.post("/api/ask", content=b"x" * (6 << 20)).status_code == 413  # no request is this large
    assert stranger.post("/api/ask", content=iter([b"x"])).status_code == 411  # nor may one hide its size
    a, url = login("anita@acme.com"), f"/api/uploads/{uuid.uuid4().hex}"
    assert a.put("/api/uploads/..%2f..%2fsecret?at=0", content=b"x").status_code in (404, 405, 422)
    assert a.put("/api/uploads/not-a-key?at=0", content=b"x").status_code == 422
    monkeypatch.setattr(settings(), "max_upload_mb", 1)
    assert a.put(f"{url}?at=0", content=b"x" * (2 << 20)).status_code == 413
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 10, 0))
    assert a.put(f"{url}?at=0", content=b"x").status_code == 507  # the database needs room on this disk too
    assert set(worker.storage().iterdir()) == before


@pytest.mark.skipif(not WEB.exists(), reason="the web app isn't built")
def test_web_files_are_kept_by_the_browser_and_odd_addresses_do_no_harm():
    c = TestClient(app)
    page = c.get("/meetings/12")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-cache"
    script = re.search(r'/assets/[^"]+[.]js', page.text)[0]
    assert "max-age=31536000" in c.get(script).headers["cache-control"]  # its name changes whenever it does
    assert c.get("/assets/gone-12345678.js").status_code == 404  # an update removed it: a page would be run as a script
    for odd in ("%00", "a" * 300, "a/" * 2000):
        assert c.get(f"/{odd}").text == page.text, odd
        assert c.get(f"/assets/{odd}").status_code == 404, odd


def test_recording_is_never_served_as_a_web_page(wav):
    a = login("anita@acme.com")
    kind = lambda name: a.get(f"/api/meetings/{send(a, wav.read_bytes(), name).json()['id']}/audio").headers["content-type"]
    assert kind("evil.html") == kind("evil.part") == "application/octet-stream"
    assert kind("New Recording 4.M4A") == "audio/mp4"  # Python in the Docker image does not know this type


def test_silent_recording_costs_nothing_and_says_so(tmp, db, monkeypatch):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "20", str(tmp / "silent.wav")], check=True)
    monkeypatch.setattr(stt, "transcribe", lambda *a, **k: 1 / 0)
    a = login("anita@acme.com")
    mid = upload(a, tmp / "silent.wav").json()["id"]
    drain(db)
    m = a.get(f"/api/meetings/{mid}").json()
    assert m["status"] == "ready" and "No speech" in m["notes"]["summary"]


def test_failures_are_explained_without_internals(wav, db, monkeypatch):
    a = login("anita@acme.com")
    stt.fake_segments = TRANSCRIPT

    def broken(*_):
        raise ai.LLMError("anthropic 401: invalid x-api-key")
    ai.fake_responder = broken
    mid = upload(a, wav, title="AI down").json()["id"]
    db.execute(update(Meeting).where(Meeting.id == mid).values(audio_sha256="e" * 64))
    db.commit()
    for _ in range(worker.MAX_ATTEMPTS):
        drain(db)
        db.execute(update(Job).values(run_after=now()))  # skip the wait
        db.commit()
    m = a.get(f"/api/meetings/{mid}").json()
    assert m["status"] == "failed" and "transcript" in m["error"] and "401" not in m["error"]
    assert len(m["segments"]) == 4  # already paid for, so it is kept and shown

    ai.fake_responder = notes_responder
    assert a.post(f"/api/meetings/{mid}/reprocess").status_code == 200
    drain(db)
    assert a.get(f"/api/meetings/{mid}").json()["status"] == "ready"
    paid = db.scalar(select(func.count()).select_from(AIUsage).where(AIUsage.meeting_id == mid, AIUsage.task == "stt"))
    assert paid == 1


def test_paid_answers_survive_a_later_failure(wav, db, monkeypatch):
    """Something failing after the AI answered must not erase the bill, or pay for the answer again."""
    asked, index = [], iter([lambda *_: 1 / 0])
    monkeypatch.setattr(worker, "index_meeting", lambda *x: next(index, search.index_meeting)(*x))  # fails once
    stt.fake_segments, ai.fake_responder = TRANSCRIPT, lambda *x: asked.append(1) or notes_responder(*x)
    a = login("anita@acme.com")
    mid = upload(a, wav, title="Saving failed").json()["id"]
    drain(db)
    bills = lambda: db.scalars(select(AIUsage.local_cache_hit).where(AIUsage.meeting_id == mid, AIUsage.task == "extract").order_by(AIUsage.id)).all()
    assert bills() == [False]
    db.execute(update(Job).values(run_after=now()))
    db.commit()
    drain(db)
    assert bills() == [False, True] and len(asked) == 1
    assert a.get(f"/api/meetings/{mid}").json()["status"] == "ready"


def test_ask_explains_an_ai_outage(wav, db):
    stt.fake_segments, ai.fake_responder = TRANSCRIPT, notes_responder
    a = login("anita@acme.com")
    mid = upload(a, wav, title="Outage").json()["id"]
    drain(db)

    def down(*_):
        raise ai.LLMError("anthropic 529: overloaded, request req_123")
    ai.fake_responder = down
    for path, body in (("/api/ask", {"question": "When is the launch?", "meeting_id": mid}), (f"/api/meetings/{mid}/translate", {"lang": "German"})):
        r = a.post(path, json=body)
        assert r.status_code == 502 and "AI service" in r.json()["detail"] and "529" not in r.text


def test_no_database_connection_is_held_while_the_ai_thinks(wav, db):
    stt.fake_segments, ai.fake_responder = TRANSCRIPT, notes_responder
    a = login("anita@acme.com")
    mid = upload(a, wav, title="Slow answer").json()["id"]
    drain(db)
    db.commit()
    held = []
    ai.fake_responder = lambda s, u, sc: held.append(engine().pool.checkedout()) or notes_responder(s, u, sc)
    assert a.post("/api/ask", json={"question": "Is the launch late?", "meeting_id": mid}).status_code == 200
    assert held == [0]


def test_new_names_reach_search_through_the_worker(wav, db):
    """Reading the passages again takes seconds in a long meeting, so saving a name must not wait for it."""
    stt.fake_segments, ai.fake_responder = TRANSCRIPT, notes_responder
    a = login("anita@acme.com")
    mid = upload(a, wav, title="Names").json()["id"]
    drain(db)
    a.patch(f"/api/meetings/{mid}", json={"speaker_map": {"S2": "Venkatesh"}})
    found = lambda: any("Venkatesh" in h["text"] for h in a.get("/api/search", params={"q": "Venkatesh", "meeting_id": mid}).json())
    assert not found()
    drain(db)
    assert found()


def test_transcribing_again_in_another_language(wav, db):
    """Language detection can get a noisy or mixed recording wrong."""
    a = login("anita@acme.com")
    stt.fake_segments = TRANSCRIPT
    ai.fake_responder = notes_responder
    mid = upload(a, wav, title="Wrong language").json()["id"]
    assert a.post(f"/api/meetings/{mid}/reprocess", json={"language": "hi"}).status_code == 409  # still running
    drain(db)
    a.patch(f"/api/meetings/{mid}", json={"speaker_map": {"S1": "Anita"}})
    stt.fake_segments = [{"speaker": "S1", "start": 0, "end": 3, "text": "\u0928\u092e\u0938\u094d\u0924\u0947"}]
    assert a.post(f"/api/meetings/{mid}/reprocess", json={"language": "hi"}).status_code == 200
    drain(db)
    m = a.get(f"/api/meetings/{mid}").json()
    assert m["status"] == "ready" and m["language"] == "hi" and [s["text"] for s in m["segments"]] == ["\u0928\u092e\u0938\u094d\u0924\u0947"]
    assert "Anita" not in m["speaker_map"].values()  # S1 may be someone else now


def test_company_terms_reach_speech_to_text_and_the_notes(wav, db, monkeypatch):
    a = login("anita@acme.com")
    pol = a.get("/api/admin/policy").json()
    assert pol["terms"] == []
    for bad in (["x" * 51], ["one two three four five six seven"], ["t%d" % i for i in range(51)]):
        assert a.put("/api/admin/policy", json=pol | {"terms": bad}).status_code == 422
    r = a.put("/api/admin/policy", json=pol | {"terms": [" EasyStepIn ", "", "easystepin", "Kafka"]})
    assert r.status_code == 200 and r.json()["terms"] == ["EasyStepIn", "Kafka"]
    heard, read, real = [], [], stt.transcribe
    monkeypatch.setattr(stt, "transcribe", lambda *x, **k: heard.append(k["terms"]) or real(*x, **k))
    stt.fake_segments, stt.fake_confidence = TRANSCRIPT, 0.5
    ai.fake_responder = lambda s, u, sc: read.append(u) or notes_responder(s, u, sc)
    try:
        mid = upload(a, wav, title="Terms").json()["id"]
        db.execute(update(Meeting).where(Meeting.id == mid).values(audio_sha256="a" * 64))
        db.commit()
        drain(db)
    finally:
        a.put("/api/admin/policy", json=pol)
    assert heard == [["EasyStepIn", "Kafka"]] and "KNOWN TERMS: EasyStepIn; Kafka" in read[0]
    assert a.get(f"/api/meetings/{mid}").json()["unclear"] is True  # the recording was hard to hear, so say it


def test_progress_shows_each_step_while_it_happens(wav, db, monkeypatch):
    """Judges upload ten recordings and wait: the page must say what is happening, not just "processing"."""
    a = login("pia@progress.com")
    db.execute(delete(Job))  # only this test's recordings are in line
    db.commit()
    stt.fake_segments = TRANSCRIPT
    ai.fake_responder = notes_responder
    first, again = [upload(a, wav, title=f"Call {i}").json()["id"] for i in range(2)]
    third = send(a, wav.read_bytes(), "Design review.WAV").json()["id"]
    assert [a.get(f"/api/meetings/{i}").json()["ahead"] for i in (first, third)] == [0, 2]
    assert a.get(f"/api/meetings/{third}").json()["title"] == "Design review"  # ten waiting recordings can be told apart

    seen, real = [], stt.transcribe

    def spy(*args, **kw):  # what the pages show while speech-to-text runs
        m = a.get(f"/api/meetings/{first}").json()
        seen.append((m["progress"]["steps"][-1][0], [r["step"] for r in a.get("/api/meetings").json() if r["id"] == first]))
        return real(*args, **kw)
    monkeypatch.setattr(stt, "transcribe", spy)
    drain(db)
    assert seen == [("transcribing", ["transcribing"])]  # the other two are the same recording

    m = a.get(f"/api/meetings/{first}").json()
    p = m["progress"]
    assert [s for s, _ in p["steps"]] == ["preparing", "transcribing", "notes", "ready"]
    assert [t for _, t in p["steps"]] == sorted(t for _, t in p["steps"]) and m["now"] >= p["steps"][-1][1]
    assert abs(p["audio_s"] - 12) < 0.5 and p["speech_s"] < 10  # 6 s of silence removed
    assert m["ahead"] is None
    r = a.get(f"/api/meetings/{again}").json()["progress"]
    assert r["reused"] and [s for s, _ in r["steps"]] == ["notes", "ready"]
    assert [a.get(f"/api/meetings/{i}").json()["title"] for i in (again, third)] == ["Call 1", "Q1 launch review"]

    assert a.post(f"/api/meetings/{first}/reprocess").status_code == 200  # Process again: the transcript is kept
    drain(db)
    p = a.get(f"/api/meetings/{first}").json()["progress"]
    assert p["kept"] and [s for s, _ in p["steps"]] == ["notes", "ready"]

    tries = []

    def busy(*args, **kw):  # fails once, then works
        tries.append(1)
        if len(tries) == 1:
            raise stt.STTError("busy")
        return real(*args, **kw)
    monkeypatch.setattr(stt, "transcribe", busy)
    monkeypatch.setattr(worker, "MAX_ATTEMPTS", 2)
    retried = upload(a, wav, title="Speech service busy").json()["id"]
    db.execute(update(Meeting).where(Meeting.id == retried).values(audio_sha256="d" * 64))
    db.commit()
    drain(db)
    m = a.get(f"/api/meetings/{retried}").json()
    assert m["status"] == "processing" and m["progress"]["retry_at"] > m["now"] and m["step"] == "retry"  # no timer running on
    db.execute(update(Job).values(run_after=now()))
    db.commit()
    drain(db)
    p = a.get(f"/api/meetings/{retried}").json()["progress"]
    assert "retry_at" not in p and [s for s, _ in p["steps"]][-1] == "ready"
    m = db.get(Meeting, retried)
    m.status = "processing"  # economy mode: the meeting is processing while its batch is polled, for hours
    worker._failed(db, Job(kind="poll_batch", payload={"meeting_id": retried}, attempts=1), "poll failed")
    assert "retry_at" not in m.progress  # nothing on the page is being tried again
    db.rollback()

    def down(*_a, **_k):
        raise stt.STTError("down")
    monkeypatch.setattr(stt, "transcribe", down)
    monkeypatch.setattr(worker, "MAX_ATTEMPTS", 1)
    bad = upload(a, wav, title="Speech service down").json()["id"]
    db.execute(update(Meeting).where(Meeting.id == bad).values(audio_sha256="f" * 64))
    db.commit()
    drain(db)
    m = a.get(f"/api/meetings/{bad}").json()
    assert m["status"] == "failed" and m["progress"]["steps"][-1][0] == "transcribing"

    monkeypatch.setattr(stt, "transcribe", real)
    assert a.post(f"/api/meetings/{bad}/reprocess").status_code == 200
    drain(db)
    steps = a.get(f"/api/meetings/{bad}").json()["progress"]["steps"]
    assert [s for s, _ in steps] == ["preparing", "transcribing", "notes", "ready"]  # a new list, not the old one continued


def test_search_opens_the_line_that_says_it(wav, db):
    long = "We went through the onboarding screens one by one, and everyone liked the new layout. " * 2
    stt.fake_segments = [
        {"speaker": "S1", "start": 0.0, "end": 4.0, "text": "Hi everyone, I'm Anita. Let's review the Q1 launch plan."},
        {"speaker": "S2", "start": 4.5, "end": 30.0, "text": long + "Then the payment crash came up again."},
        {"speaker": "S1", "start": 31.0, "end": 34.0, "text": "I'll email the vendor about the API keys by Friday."},
        {"speaker": "S2", "start": 35.0, "end": 38.0, "text": "रिलीज़ अगले हफ्ते होगी"},
    ]
    ai.fake_responder = notes_responder
    a = login("sana@lines.com", "Sana")
    mid = upload(a, wav).json()["id"]
    drain(db)
    find = lambda q: [h for h in a.get("/api/search", params={"q": q, "meeting_id": mid}).json() if h["seg_from"] >= 0]
    assert a.get("/api/search", params={"q": "  "}).json() == []
    [h] = find("vendor keys")  # one passage holds all three lines
    assert (h["line"], h["line_start"], h["line_text"]) == (2, 31.0, "Anita: I'll email the vendor about the API keys by Friday.")
    for q in ("payment crash", "What did we say about the payment crash?", '"payment crash"'):  # "the" is in every line
        [h] = find(q)  # a long turn starts near the words, or two lines of it would hide them
        assert h["line"] == 1 and h["line_text"].startswith("S2: …") and h["line_text"].endswith("the payment crash came up again.")
    [h] = find("Anita")  # a name is in the line too
    assert h["line"] == 0
    assert [h["line"] for h in find("Who emailed the vendors?")] == [2]  # other forms of the words
    assert [h["line"] for h in find("रिलीज़ कब?")] == [3]


def test_sign_in_trouble_comes_back_as_a_reason(monkeypatch, db):
    said = []

    class Provider:  # Microsoft or Google, answering the way the case needs
        async def authorize_access_token(self, request):
            if isinstance(said[0], Exception):
                raise said[0]
            return said[0]
    monkeypatch.setattr(security, "oauth", lambda: SimpleNamespace(create_client=lambda name: Provider()))
    login("off@trouble.com")
    db.execute(update(User).where(User.email == "off@trouble.com").values(active=False))
    db.commit()
    c = TestClient(app)
    for provider, answer, reason in [
        ("microsoft", OAuthError("access_denied"), "cancelled"), ("microsoft", MismatchingStateError(), "expired"),
        ("google", httpx.ConnectError("down"), "failed"),
        ("microsoft", BadSignatureError(), "failed"), ("google", ValueError("not a token at all"), "failed"),
        ("google", {"userinfo": {"email": "new@trouble.com", "email_verified": False}}, "unverified"),
        ("microsoft", {"userinfo": {"email": "off@trouble.com"}}, "disabled"),
    ]:
        said[:] = [answer]
        assert c.get(f"/auth/callback/{provider}", follow_redirects=False).headers["location"] == f"/?signin={reason}"
    said[:] = [{"userinfo": {"email": "new@trouble.com", "name": "New"}}]
    assert c.get("/auth/callback/microsoft", follow_redirects=False).headers["location"] == "/"
    assert c.get("/api/me").json()["email"] == "new@trouble.com"


def test_an_organisation_can_use_its_own_ai_provider_and_key(wav, db, monkeypatch):
    monkeypatch.setattr(settings(), "deepseek_api_key", "sk-server-key-0000")
    refuse = []

    def deepseek(req, body):
        if refuse:
            return httpx.Response(401, json={"error": {"message": "Authentication Fails, your api key is invalid"}})
        if 'Reply {"ok": true}' in body["messages"][1]["content"]:
            return chat('{"ok": true}')
        return chat(json.dumps(notes_responder("", "", None)))
    seen = fake_service(monkeypatch, deepseek)
    a = login("lead@ownkey.in")  # the first person in an organisation is its admin
    assert login("dev@ownkey.in").get("/api/admin/ai").status_code == 403
    assert a.get("/api/admin/ai").json()["own"] is None

    wrong = [{"provider": "deepseek", "model": "deepseek-flash", "key": "k", "url": "https://evil.example/v1"},
             {"provider": "qwen", "model": "qwen4-max", "key": "k", "url": "https://evil.example/v1"},
             {"provider": "qwen", "model": "qwen4-max", "key": "k", "url": "http://ws.maas.aliyuncs.com/v1"},
             {"provider": "nobody", "model": "m", "key": "k"}, {"provider": "deepseek", "model": "two words", "key": "k"},
             {"provider": "deepseek", "model": "m" * 81, "key": "k"},  # the usage table keeps 80 characters
             {"provider": "qwen", "model": "qwen4-max", "key": "k", "url": "https://["}]
    assert [a.put("/api/admin/ai", json=w).status_code for w in wrong] == [422] * 7 and not seen  # nothing was called

    r = a.put("/api/admin/ai", json={"provider": "deepseek", "model": "deepseek-flash", "key": "sk-org-secret-9876"})
    assert r.status_code == 200, r.text
    assert r.json()["own"] == {"provider": "deepseek", "model": "deepseek-flash", "strong_model": "", "url": "", "hint": "9876"}
    assert seen[-1].headers["authorization"] == "Bearer sk-org-secret-9876"  # the test call
    org = db.get(Org, db.scalar(select(User.org_id).where(User.email == "lead@ownkey.in")))
    kept = json.dumps(org.ai) + json.dumps([x.detail for x in db.scalars(select(AuditLog).where(AuditLog.org_id == org.id))])
    assert "sk-org-secret" not in kept + a.get("/api/admin/ai").text  # stored encrypted, never shown or logged

    stt.fake_segments = TRANSCRIPT
    mid = upload(a, wav).json()["id"]
    drain(db)
    m = a.get(f"/api/meetings/{mid}").json()
    assert m["status"] == "ready" and m["title"] == "Q1 launch review"
    assert {x.headers["authorization"] for x in seen} == {"Bearer sk-org-secret-9876"}  # never the server's key
    assert {(u.provider, u.model) for u in db.scalars(select(AIUsage).where(AIUsage.meeting_id == mid, AIUsage.task.like("extract%")))} == {("deepseek", "deepseek-flash")}
    assert all(x["priced"] for x in a.get("/api/admin/usage").json()["by_model"])

    refuse.append(True)  # the key stops working: the meeting says why, and nothing falls back to the server's key
    mid = upload(a, wav, participants="ravi@ownkey.in").json()["id"]
    drain(db)
    job = next(j for j in db.scalars(select(Job).where(Job.kind == "process_meeting")) if j.payload.get("meeting_id") == mid)
    assert "deepseek 401" in job.last_error and {x.headers["authorization"] for x in seen} == {"Bearer sk-org-secret-9876"}
    db.execute(update(Job).where(Job.id == job.id).values(status="failed"))
    db.commit()

    assert a.delete("/api/admin/ai").json()["own"] is None
    assert ai.models(db, org.id) == ai.models(db, None)  # back to the server's


def test_an_ai_key_is_not_kept_where_it_cannot_be_locked(monkeypatch):
    a = login("lead@nofernet.in")
    monkeypatch.setattr(settings(), "fernet_key", "")
    security._fernet.cache_clear()
    try:
        r = a.put("/api/admin/ai", json={"provider": "deepseek", "model": "deepseek-flash", "key": "sk-1234"})
        assert r.status_code == 409 and "FERNET_KEY" in r.json()["detail"]
    finally:
        monkeypatch.undo()
        security._fernet.cache_clear()


def test_an_organisation_can_use_its_own_claude_key(wav, db, monkeypatch):
    import anthropic
    import httpx2  # what this SDK sends with
    seen = []

    def claude(req):
        seen.append(req)
        body = json.loads(req.content)
        said = body["messages"][0]["content"][-1]["text"]
        out = {"ok": True} if 'Reply {"ok": true}' in said else notes_responder(body["system"][0]["text"], said, None)
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "stop_reason": "end_turn",
            "stop_sequence": None, "content": [{"type": "text", "text": json.dumps(out)}],
            "usage": {"input_tokens": 100, "output_tokens": 10, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}})
    http = httpx2.Client(transport=httpx2.MockTransport(claude))
    monkeypatch.setattr(ai, "_anthropic", lambda key="": anthropic.Anthropic(api_key=key or None, max_retries=0, http_client=http))
    a = login("lead@ownclaude.in")
    r = a.put("/api/admin/ai", json={"provider": "anthropic", "model": "claude-haiku-5-5", "key": "sk-ant-org-4321"})
    assert r.status_code == 200, r.text
    stt.fake_segments = TRANSCRIPT
    mid = upload(a, wav).json()["id"]
    drain(db)
    assert a.get(f"/api/meetings/{mid}").json()["status"] == "ready"
    assert len(seen) == 2 and {x.headers["authorization"] for x in seen} == {"Bearer sk-ant-org-4321"}  # the check, then the notes

    # It moves to another provider while a half-price Claude batch is pending: that batch is never read with the server's key
    fake_service(monkeypatch, lambda req, body: chat('{"ok": true}'))
    assert a.put("/api/admin/ai", json={"provider": "deepseek", "model": "deepseek-flash", "key": "sk-ds-1"}).status_code == 200
    org = db.scalar(select(User.org_id).where(User.email == "lead@ownclaude.in"))
    assert ai.batch_results(db, "msgbatch_1", "anthropic:claude-haiku-5-5", "extract", org_id=org) == {} and len(seen) == 2
