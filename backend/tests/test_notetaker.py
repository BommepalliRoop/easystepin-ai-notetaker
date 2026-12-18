"""One meeting = one notetaker, however many attendees turn recording on."""
import io
import itertools
import json
import os
import re
import shutil
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import docx
import httpx
import pytest
from sqlalchemy import delete, func, select, text, update

from app import ai, integrations, notes, search, stt, worker
from app.models import AIUsage, CalendarEvent, Job, Meeting, MeetingAccess, Org, Segment, SessionLocal, User, now
from app.pricing import stt_cost
from app.security import encrypt
from conftest import login

ids = itertools.count(1)


@pytest.fixture
def cal(monkeypatch):
    """Fake calendars and Recall.ai. cal.events[email] is that person's calendar."""
    class Cal:
        events, created, moved, cancelled = {}, [], [], []

        def sync(self, email):
            with SessionLocal()() as db:
                worker.sync_user_calendar(db, db.scalar(select(User).where(User.email == email)))
    c = Cal()
    c.events, c.created, c.moved, c.cancelled = {}, [], [], []

    def create(url, msg, join_at=None):
        time.sleep(0.05)  # widen the race window
        c.created.append(url)
        return f"bot{next(ids)}"
    from app.config import settings
    monkeypatch.setattr(settings(), "recall_api_key", "KEY-recall")  # the fake below counts as set up
    monkeypatch.setattr(integrations, "_token", lambda idp, token: (token, None))
    monkeypatch.setattr(integrations, "list_events", lambda idp, access, days=7: c.events.get(access, []))
    monkeypatch.setattr(integrations, "create_bot", create)
    monkeypatch.setattr(integrations, "move_bot", lambda b, url, msg, at: c.moved.append((b, at)) or b)
    monkeypatch.setattr(integrations, "cancel_bot", c.cancelled.append)
    return c


def team(domain, n, policy="all"):
    emails = [f"p{i}@{domain}" for i in range(n)]
    clients = {e: login(e) for e in emails}
    with SessionLocal()() as db:
        org = db.scalar(select(Org).where(Org.domain == domain))
        org.policy = {**org.policy, "auto_join": policy}
        for u in db.scalars(select(User).where(User.org_id == org.id)):
            u.refresh_token_enc = encrypt(u.email)
        db.commit()
    return emails, clients


def event(who, start, attendees, n):
    # every invitee's Zoom link carries a different passcode parameter
    return {"external_id": f"ev-{who}", "title": "Sprint planning", "start": start, "end": start + timedelta(hours=1),
            "join_url": f"https://us02web.zoom.us/j/{n}?pwd={who}", "attendees": [{"name": "", "email": a} for a in attendees]}


def meetings(db, domain):
    return db.scalars(select(Meeting).join(Org, Org.id == Meeting.org_id).where(Org.domain == domain)).all()


def test_ten_attendees_late_joiner_reschedule_and_cancel(cal, db):
    emails, clients = team("ten.com", 11)
    ten, late = emails[:10], emails[10]
    start = (now() + timedelta(days=1)).replace(microsecond=0)
    cal.events = {e: [event(e, start, ten, 111)] for e in ten}
    with ThreadPoolExecutor(10) as pool:
        list(pool.map(cal.sync, ten))
    assert len(cal.created) == 1
    [m] = meetings(db, "ten.com")
    assert all(clients[e].get(f"/api/meetings/{m.id}").status_code == 200 for e in ten)
    assert clients[late].get(f"/api/meetings/{m.id}").status_code == 404

    # invited later: same record, no second bot
    cal.events = {e: [event(e, start, emails, 111)] for e in emails}
    for e in emails:
        cal.sync(e)
    cal.sync(late)
    assert len(cal.created) == 1 and clients[late].get(f"/api/meetings/{m.id}").status_code == 200

    # moved by two hours: the same bot moves once
    later = start + timedelta(hours=2)
    cal.events = {e: [event(e, later, emails, 111)] for e in emails}
    for e in emails:
        cal.sync(e)
    db.expire_all()
    [m] = meetings(db, "ten.com")
    assert len(cal.created) == 1 and [at for _, at in cal.moved] == [later] and m.started_at == later

    # the bot stays while anyone still wants it, and goes when the last person drops out
    for e in emails[:-1]:
        cal.events[e] = []
        cal.sync(e)
    assert cal.cancelled == []
    cal.events[late] = []
    cal.sync(late)
    assert len(cal.cancelled) == 1
    db.expire_all()
    assert meetings(db, "ten.com") == []


def test_reschedule_seen_first_by_a_new_attendee_leaves_one_bot(cal, db):
    (a, b), _ = team("race.com", 2)
    start = (now() + timedelta(days=1)).replace(microsecond=0)
    cal.events = {a: [event(a, start, [a, b], 222)]}
    cal.sync(a)
    cal.events = {e: [event(e, start + timedelta(hours=3), [a, b], 222)] for e in (a, b)}
    cal.sync(b)  # has not seen the old time, so books the new one
    cal.sync(a)
    assert len(cal.created) - len(cal.cancelled) == 1 and len(meetings(db, "race.com")) == 1


def test_one_odd_invitation_does_not_stop_anyones_calendar(cal, db):
    """Anyone can send one. A title of over 300 letters ended the sync for that person and everyone after them."""
    (a, b), clients = team("odd.com", 2)
    start = now() + timedelta(hours=2)
    unfit, endless, long, untitled = (event(a, start, [a], n) | {"external_id": f"odd-{n}"} | odd for n, odd in [
        (800, {"external_id": "x" * 301}), (801, {"end": datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)}),
        (802, {"title": "x" * 400}), (803, {"title": None})])
    cal.events |= {a: [unfit, endless, long, untitled], b: [event(b, start, [b], 804)]}
    worker.sync_calendars(db)
    worker.sync_calendars(db)  # the second time reads back what the first one kept
    titles = lambda who: {e["title"] for e in clients[who].get("/api/calendar").json()}
    assert (titles(a), titles(b)) == ({"x" * 300, "Meeting"}, {"Sprint planning"})
    cal.events[a] = [long]  # the untitled one was cancelled
    worker.sync_calendars(db)
    assert titles(a) == {"x" * 300}


def test_recurring_calls_on_one_link_get_one_record_each(cal, db):
    (a,), _ = team("weekly.com", 1)
    start = (now() + timedelta(days=1)).replace(microsecond=0)
    second = event(a, start + timedelta(days=1), [a], 333) | {"external_id": "second"}
    cal.events = {a: [event(a, start, [a], 333), second]}
    cal.sync(a)
    cal.sync(a)
    assert len(cal.created) == 2


def test_manual_toggle_and_paste_link_reuse_the_bot_without_leaking_access(cal, db):
    (a, b, outsider), clients = team("manual.com", 3, policy="organizer_opt_in")
    start = now() + timedelta(minutes=10)
    cal.events = {a: [event(a, start, [a, b], 444)], b: [event(b, start, [a, b], 444)],
                  outsider: [event(outsider, start, [], 444)]}
    for e in (a, b, outsider):
        cal.sync(e)
    assert cal.created == []
    def eid(e):
        return db.scalar(select(CalendarEvent.id).join(User, User.id == CalendarEvent.user_id).where(User.email == e))
    for e in (a, b):
        assert clients[e].post(f"/api/calendar/{eid(e)}/record", json={"record": True}).json()["note"] is None
    assert "already booked" in clients[outsider].post(f"/api/calendar/{eid(outsider)}/record", json={"record": True}).json()["note"]
    link = "https://manual.zoom.us/j/444"
    [m] = meetings(db, "manual.com")
    assert clients[b].post("/api/meetings/bot", json={"meeting_url": link}).json()["id"] == m.id
    assert clients[outsider].post("/api/meetings/bot", json={"meeting_url": link}).status_code == 409
    assert len(cal.created) == 1
    assert db.scalar(select(func.count()).select_from(MeetingAccess).where(MeetingAccess.meeting_id == m.id)) == 2
    # one person switching off does not take the notetaker away from the other
    clients[a].post(f"/api/calendar/{eid(a)}/record", json={"record": False})
    assert cal.cancelled == []
    clients[b].post(f"/api/calendar/{eid(b)}/record", json={"record": False})
    assert len(cal.cancelled) == 1


def test_same_meeting_has_same_key():
    k = integrations.meeting_key
    assert k("https://us02web.zoom.us/j/123?pwd=a") == k("https://acme.zoom.us/j/123") == k("https://zoom.us/w/123")
    assert k("https://teams.microsoft.com/l/meetup-join/19%3ameeting_Ab%40thread.v2/0?context=%7b%22Tid%22%7d") == \
        k("https://teams.microsoft.com/l/meetup-join/19:meeting_Ab@thread.v2/0")
    assert k("https://meet.google.com/abc-defg-hij?authuser=1") == k("https://meet.google.com/abc-defg-hij/")
    assert k("https://zoom.us/j/123") != k("https://zoom.us/j/124")


def test_move_too_close_to_the_start_replaces_the_bot(monkeypatch):
    calls = []

    def recall(method, path, **kw):
        calls.append((method, path))
        status = {"PATCH": 400, "DELETE": 405}.get(method)
        if status:
            req = httpx.Request(method, "https://recall.test")
            raise httpx.HTTPStatusError("refused", request=req, response=httpx.Response(status, request=req, text="update_bot_failed"))
        return {"id": "new"}
    monkeypatch.setattr(integrations, "_recall", recall)
    assert integrations.move_bot("old", "https://zoom.us/j/1", "hi", now() + timedelta(minutes=5)) == "new"
    assert calls == [("PATCH", "/bot/old/"), ("DELETE", "/bot/old/"), ("POST", "/bot/old/leave_call/"), ("POST", "/bot/")]


def ready_meeting(db, owner, people, title="Weekly sync", days_ago=1, **kw):
    u = db.scalar(select(User).where(User.email == owner))
    m = Meeting(org_id=u.org_id, owner_id=u.id, title=title, started_at=now() - timedelta(days=days_ago), status="ready",
                participants=[{"name": "", "email": e} for e in people], **kw)
    db.add(m)
    db.flush()
    for e in people:
        worker.grant(db, m, e, "owner" if e == owner else "viewer")
    db.commit()
    return m


def test_uninvited_guest_is_pointed_out_but_gets_no_access(db, monkeypatch):
    (owner, guest), clients = team("guest.com", 2)
    with SessionLocal()() as s:
        s.scalar(select(User).where(User.email == guest)).name = "Ravi Kumar"
        s.commit()
    m = ready_meeting(db, owner, [owner], notes={"summary": "x"})
    worker.note_uninvited(db, m, ["P0", "Ravi Kumar", "Stranger", integrations.BOT_NAME])
    db.commit()
    assert clients[owner].get(f"/api/meetings/{m.id}").json()["uninvited"] == [
        {"name": "Ravi Kumar", "suggest": guest}, {"name": "Stranger", "suggest": None}]
    assert clients[guest].get(f"/api/meetings/{m.id}").status_code == 404  # a display name proves nothing

    while worker.run_once(db):
        pass
    sent = []
    monkeypatch.setattr(integrations, "send_email", lambda to, *a: sent.append(to) or True)
    assert clients[owner].post(f"/api/meetings/{m.id}/share", json={"emails": [guest]}).status_code == 200
    while worker.run_once(db):
        pass
    assert sent == [[guest]]  # the owner is not mailed the same notes again
    assert clients[guest].get(f"/api/meetings/{m.id}").status_code == 200
    assert [u["name"] for u in clients[owner].get(f"/api/meetings/{m.id}").json()["uninvited"]] == ["Stranger"]


def test_open_tasks_carry_over_only_within_the_same_group(db):
    (a, b, c), clients = team("series.com", 3)
    notes = {"action_items": [{"task": "Send budget", "owner": "S1"}, {"task": "Book room", "done": True}]}
    ready_meeting(db, a, [a, b], title="1:1", days_ago=7, notes=notes, speaker_map={"S1": "Bea"})
    again, other = ready_meeting(db, a, [a, b], title="1:1"), ready_meeting(db, a, [a, c], title="1:1")
    prev = clients[a].get(f"/api/meetings/{again.id}").json()["previous"]
    assert prev["open"] == [{"task": "Send budget", "owner": "Bea", "due": None, "due_time": None}]
    assert clients[a].get(f"/api/meetings/{other.id}").json()["previous"] is None
    assert clients[c].get(f"/api/meetings/{other.id}").json()["previous"] is None  # c never saw the a/b meeting


def test_word_export(db):
    (a, b), clients = team("word.com", 2)
    m = ready_meeting(db, a, [a], notes={"summary": "\u0c38\u0c2e\u0c3e\u0c35\u0c47\u0c36\u0c02 done\x0b", "action_items": [
        {"task": "Ship it", "owner": "S1", "due": "2026-12-20", "refs": [0]}], "decisions": [{"text": "Go", "refs": [0]}]},
        speaker_map={"S1": "Asha"})
    db.add(Segment(meeting_id=m.id, idx=0, speaker="S1", start=65, end=70, text="I will ship it"))
    db.commit()
    r = clients[a].get(f"/api/meetings/{m.id}/export.docx")
    d = docx.Document(io.BytesIO(r.content))
    text = "\n".join(p.text for p in d.paragraphs)
    assert "\u0c38\u0c2e\u0c3e\u0c35\u0c47\u0c36\u0c02 done" in text and "Go  [1:05]" in text and "Asha 1:05" in text
    assert [c.text for c in d.tables[0].rows[1].cells] == ["Asha", "Ship it", "2026-12-20", "Open"]
    assert clients[b].get(f"/api/meetings/{m.id}/export.docx").status_code == 404


def test_a_deadlines_time_goes_wherever_its_date_does(db):
    (a,), clients = team("time.com", 1)
    notes = {"summary": "", "action_items": [
        {"task": "Call the vendor", "due": "2026-12-14", "due_text": "Monday at 11:30 AM", "due_time": "11:30 AM"},
        {"task": "Fix the login page", "due": "2026-12-18", "due_text": "by Friday"},  # saved before times were kept
        {"task": "Send the deck", "due": None, "due_text": "Friday at 5 PM", "due_time": None}]}
    m, later = ready_meeting(db, a, [a], days_ago=7, notes=notes), ready_meeting(db, a, [a])
    c, url = clients[a], f"/api/meetings/{m.id}"
    _, html, plain = integrations.render_notes_email(m, notes, "https://n/1", {})
    for text in (html, plain, c.get(f"{url}/export.md").text):
        assert "due 2026-12-14, 11:30 AM" in text and "deadline as said: “Friday at 5 PM”" in text
        assert "due 2026-12-18" in text and ", None" not in text
    rows = docx.Document(io.BytesIO(c.get(f"{url}/export.docx").content)).tables[0].rows
    assert [r.cells[2].text for r in rows[1:]] == ["2026-12-14, 11:30 AM", "2026-12-18", "As said: “Friday at 5 PM”"]
    assert [t["due_time"] for t in c.get("/api/action-items").json()] == ["11:30 AM", None, None]
    assert c.get(f"/api/meetings/{later.id}").json()["previous"]["open"][0]["due_time"] == "11:30 AM"
    # ticked off, the task keeps its time; a date picked by hand comes without one
    task = {"was": "Call the vendor"}
    assert c.patch(f"{url}/action-items/0", json=task | {"done": True}).json()["due_time"] == "11:30 AM"
    assert c.patch(f"{url}/action-items/0", json=task | {"due": "2026-12-15"}).json()["due_time"] is None


def test_answers_across_meetings_cite_the_exact_line(db, monkeypatch):
    (a, b), clients = team("cite.com", 2)
    m = ready_meeting(db, a, [a], speaker_map={"S1": "Asha"}, notes={"summary": "Budget talk", "decisions": [], "action_items": []})
    said = [f"Filler remark number {i} about the weather and the traffic this morning. " * 3 for i in range(12)]
    said[7] = "We approved the budget of forty lakh for the warehouse."
    db.add_all(Segment(meeting_id=m.id, idx=i, speaker="S1", start=i * 10, end=i * 10 + 9, text=t) for i, t in enumerate(said))
    db.flush()
    search.index_meeting(db, m)
    db.commit()
    seen = {}

    def respond(system, user, schema):
        seen["context"] = user + system
        key = re.search(r"\[(m\d+:\d+)\] Asha: We approved the budget", seen["context"])[1]
        return {"answer": f"Forty lakh [{key}] [m{m.id}:99].", "citations": [key, f"m{m.id}:99"]}  # 99 is invented
    monkeypatch.setattr(ai, "fake_responder", respond)
    r = clients[a].post("/api/ask", json={"question": "What budget was approved for the warehouse?"}).json()
    assert [c["segment"] for c in r["citations"]] == [7] and ":99" not in r["answer"]
    keys = re.findall(r"^\[(m\d+:\w+)\]", seen["context"], re.M)
    assert len(keys) == len(set(keys))  # overlapping passages don't send a line twice
    seen.clear()
    assert clients[b].post("/api/ask", json={"question": "What budget was approved for the warehouse?"}).json()["citations"] == []
    assert not seen  # someone without access never gets as far as the model


def test_email_escapes_what_people_said(db):
    (a,), _ = team("mail.com", 1)
    m = ready_meeting(db, a, [a], title="<script>x</script>")
    task = {"task": "<i>do</i>", "due": "2026-12-14", "due_time": "“<u>by 5 pm</u>”"}
    _, body, plain = integrations.render_notes_email(m, {"summary": "<b>hi</b>", "action_items": [task]}, "https://n/1?a=1&b=2", {})
    assert not any(t in body for t in ("<script", "<b>hi", "<i>do", "<u>by")) and "by 5 pm" in body and "https://n/1?a=1&amp;b=2" in body and "/brand/logo.png" in body


# ------------------------------------------------------------------ failure recovery

def drain(db):
    while worker.run_once(db):
        pass


def webhook(client, monkeypatch, bot_id, event, code=None):
    monkeypatch.setattr(integrations, "verify_svix", lambda *a: True)
    return client.post("/webhooks/recall", json={"event": event, "data": {"bot": {"id": bot_id}, "data": {"code": code}}})


DELETED = []  # bots whose recording was removed at Recall.ai


def bot_meeting(db, owner, wav, monkeypatch, bot_id, **kw):
    u = db.scalar(select(User).where(User.email == owner))
    m = Meeting(**({"org_id": u.org_id, "owner_id": u.id, "title": "Bot call", "source": "bot", "status": "recording",
                    "bot_id": bot_id} | kw))
    db.add(m)
    db.flush()
    worker.grant(db, m, owner, "owner")
    db.commit()
    media = {"audio_mixed": {"data": {"download_url": "https://recall.test/a"}}}
    monkeypatch.setattr(integrations, "bot_details", lambda b: {"recordings": [{"media_shortcuts": media}]})
    monkeypatch.setattr(integrations, "download", lambda url, dest: shutil.copy(wav, dest))
    monkeypatch.setattr(integrations, "delete_bot_media", DELETED.append)
    stt.fake_segments = [{"speaker": "S1", "start": 0, "end": 3, "text": "Hello from the bot."}]
    ai.fake_responder = lambda s, u, sc: {"title": "T", "language": "en", "summary": "S", "key_points": [], "decisions": [],
                                          "action_items": [], "open_questions": [], "speaker_names": []}
    return m


def stt_rows(db, m):
    return db.scalar(select(func.count()).select_from(AIUsage).where(AIUsage.meeting_id == m.id, AIUsage.task == "stt"))


def test_repeated_and_late_webhooks_bill_once(db, wav, monkeypatch):
    (a,), clients = team("dup.com", 1)
    m = bot_meeting(db, a, wav, monkeypatch, "dup-bot")
    for ev, code in (("recording.done", None), ("bot.status_change", "done"), ("bot.done", None)):
        assert webhook(clients[a], monkeypatch, "dup-bot", ev, code).status_code == 200
    drain(db)
    webhook(clients[a], monkeypatch, "dup-bot", "bot.in_call_recording")  # arrives out of order
    webhook(clients[a], monkeypatch, "dup-bot", "bot.fatal")
    drain(db)
    db.refresh(m)
    assert m.status == "ready" and stt_rows(db, m) == 1
    assert DELETED.count("dup-bot") == 1  # the vendor's copy goes once the notes are ready


def test_two_workers_never_transcribe_the_same_meeting(db, wav, monkeypatch):
    (a,), _ = team("twice.com", 1)
    m = bot_meeting(db, a, wav, monkeypatch, "twice-bot", status="queued", audio_path=str(wav), audio_sha256="t" * 64)
    real = stt.transcribe
    monkeypatch.setattr(stt, "transcribe", lambda *x, **k: time.sleep(0.3) or real(*x, **k))

    def work(_):
        with SessionLocal()() as s:
            worker.process_meeting(s, m.id)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(work, range(2)))
    assert stt_rows(db, m) == 1


def test_lost_webhook_is_recovered_and_no_show_is_reported(db, wav, monkeypatch):
    (a,), _ = team("lost.com", 1)
    m = bot_meeting(db, a, wav, monkeypatch, "lost-bot", started_at=now() - timedelta(hours=1))
    worker.check_bots(db)
    drain(db)
    db.refresh(m)
    assert m.status == "ready"
    ghost = bot_meeting(db, a, wav, monkeypatch, "ghost-bot", started_at=now() - timedelta(hours=13))
    monkeypatch.setattr(integrations, "bot_details", lambda b: {})
    worker.check_bots(db)
    db.refresh(ghost)
    assert ghost.status == "failed" and "never sent" in ghost.error


def test_progress_shows_the_notetaker_recording_being_fetched(db, wav, monkeypatch):
    (a,), clients = team("fetch.com", 1)
    mid = bot_meeting(db, a, wav, monkeypatch, "slow-bot").id
    ready = integrations.bot_details
    steps = lambda i: [s for s, _ in clients[a].get(f"/api/meetings/{i}").json()["progress"]["steps"]]
    for _ in range(2):  # repeated: still one step
        webhook(clients[a], monkeypatch, "slow-bot", "bot.in_call_recording")
    assert steps(mid) == ["recording"]
    monkeypatch.setattr(integrations, "bot_details", lambda b: {"recordings": [{"status": {"code": "processing"}}]})
    webhook(clients[a], monkeypatch, "slow-bot", "bot.done")  # the call ended; the recording isn't ready yet
    for _ in range(2):  # looked for again a minute later, still one step
        drain(db)
        db.execute(update(Job).values(run_after=now()))
        db.commit()
        assert clients[a].get("/api/meetings").json()[0]["step"] == "fetching" and steps(mid) == ["recording", "fetching"]
    monkeypatch.setattr(integrations, "bot_details", ready)
    drain(db)
    assert steps(mid) == ["preparing", "transcribing", "notes", "ready"]

    turned = bot_meeting(db, a, wav, monkeypatch, "door-bot", status="scheduled").id  # never let in
    monkeypatch.setattr(integrations, "bot_details", lambda b: history("joining_call", "fatal:bot_kicked_from_waiting_room"))
    webhook(clients[a], monkeypatch, "door-bot", "bot.fatal")
    drain(db)
    m = clients[a].get(f"/api/meetings/{turned}").json()
    assert m["status"] == "failed" and steps(turned) == ["fetching"]  # so the page doesn't tick off "Recording"


def test_bot_records_audio_only_and_leaves_an_empty_call(monkeypatch):
    sent = {}
    monkeypatch.setattr(integrations, "_recall", lambda method, path, json: sent.update(json) or {"id": "b1"})
    assert integrations.create_bot("https://zoom.us/j/1", "Recording notice") == "b1"
    assert sent == {"meeting_url": "https://zoom.us/j/1", "bot_name": "EasyStepIn Notes",
                    "chat": {"on_bot_join": {"send_to": "everyone", "message": "Recording notice"}},
                    "recording_config": {"audio_mixed_mp3": {}, "video_mixed_mp4": None, "retention": {"type": "timed", "hours": 168}},
                    "automatic_leave": {"everyone_left_timeout": {"timeout": 60},
                                        "silence_detection": {"timeout": 900, "activate_after": 1200}}}


def history(*codes, recordings=()):
    """What Recall.ai reports about a bot. Each code is "code" or "code:sub_code"."""
    return {"status_changes": [{"code": c.split(":")[0], "sub_code": (c.split(":") + [None])[1]} for c in codes], "recordings": list(recordings)}


@pytest.mark.parametrize("bot, says", [
    (history("joining_call", "in_waiting_room", "call_ended:timeout_exceeded_waiting_room", "done"), "waiting room"),
    (history("joining_call", "fatal:meeting_requires_sign_in"), "signed-in"),
    (history("joining_call", "recording_permission_denied:zoom_local_recording_request_denied_by_host", "done"), "allow"),
    (history("joining_call", "fatal:a_code_added_next_year"), "a_code_added_next_year"),
])
def test_bot_that_never_recorded_says_why(db, wav, monkeypatch, bot, says):
    (a,), clients = team("why.com", 1)
    m = bot_meeting(db, a, wav, monkeypatch, f"why-{next(ids)}")
    monkeypatch.setattr(integrations, "bot_details", lambda b: bot)
    assert webhook(clients[a], monkeypatch, m.bot_id, "bot.done").status_code == 200
    drain(db)
    db.refresh(m)
    assert m.status == "failed" and says in m.error and "Error" not in m.error


def test_call_that_crashed_halfway_keeps_what_was_recorded(db, wav, monkeypatch):
    """Recall.ai sends "fatal" first and "done", with the recording so far, a little later."""
    (a,), clients = team("crash.com", 1)
    m = bot_meeting(db, a, wav, monkeypatch, "crash-bot")
    ready = integrations.bot_details("crash-bot")
    monkeypatch.setattr(integrations, "bot_details", lambda b: history("in_call_recording", "fatal:microsoft_teams_call_dropped"))
    webhook(clients[a], monkeypatch, "crash-bot", "bot.fatal")
    drain(db)
    db.refresh(m)
    assert m.status == "recording"  # not given up on
    monkeypatch.setattr(integrations, "bot_details", lambda b: history("in_call_recording", "fatal", "done") | ready)
    webhook(clients[a], monkeypatch, "crash-bot", "bot.done")
    drain(db)
    db.refresh(m)
    assert m.status == "ready" and stt_rows(db, m) == 1


def test_speakers_get_the_names_the_meeting_showed(db, wav, monkeypatch):
    (a,), clients = team("names.com", 1)
    m = bot_meeting(db, a, wav, monkeypatch, "names-bot", speaker_map={"S3": "Set by hand"})
    stt.fake_segments = [{"speaker": "S1", "start": 0, "end": 10, "text": "Good morning."}, {"speaker": "S2", "start": 10, "end": 20, "text": "Morning."},
                         {"speaker": "S3", "start": 20, "end": 30, "text": "Hello."}, {"speaker": "S4", "start": 30, "end": 31, "text": "Hi."}]
    bot = integrations.bot_details("names-bot")
    bot["recordings"][0]["media_shortcuts"]["participant_events"] = {"data": {"speaker_timeline_download_url": "https://recall.test/t"}}
    monkeypatch.setattr(integrations, "bot_details", lambda b: bot)
    turns = [("Priya  Sharma", 0, 9), ("Rahul", 9, 19), ("EasyStepIn Notes", 19, 20), ("Guest", 20, 30), ("Too Short", 30, 31), (None, 31, 32)]
    monkeypatch.setattr(integrations.httpx, "get", lambda url, **kw: httpx.Response(200, request=httpx.Request("GET", url), json=[
        {"participant": {"id": 1, "name": n}, "start_timestamp": {"relative": s}, "end_timestamp": {"relative": e}} for n, s, e in turns]))
    webhook(clients[a], monkeypatch, "names-bot", "bot.done")
    drain(db)
    db.refresh(m)
    assert m.status == "ready" and m.speaker_map == {"S1": "Priya Sharma", "S2": "Rahul", "S3": "Set by hand"}
    assert m.audio_path.endswith(".mp3")  # browsers go by the file type


def test_dead_worker_is_detected_but_a_slow_one_is_left_alone(db):
    drain(db)
    old = now() - timedelta(hours=2)
    slow, dead, hopeless = (Job(kind="check_bots", status="running", locked_at=old, attempts=n) for n in (1, 1, 3))
    db.add_all([slow, dead, hopeless])
    db.commit()
    with worker.held(f"job:{slow.id}"):
        worker.reclaim(db)
        assert (slow.status, dead.status, hopeless.status) == ("running", "queued", "failed")
    worker.reclaim(db)
    assert slow.status == "queued"
    for j in (slow, dead):
        db.delete(j)
    db.commit()


def test_a_meeting_that_cannot_be_read_does_not_stop_the_worker(db):
    """An upload dated 9999 did this: the worker died on it at every start, and no company got its notes."""
    (a,), _ = team("unreadable.com", 1)
    drain(db)
    bad, good = ready_meeting(db, a, [a]), ready_meeting(db, a, [a])
    db.execute(text("update meetings set started_at = '10000-01-01 12:00+00' where id = :id"), {"id": bad.id})
    died, third, after = (Job(payload={"meeting_id": m.id}, **kw) for m, kw in [
        (bad, {"kind": "process_meeting", "status": "running", "attempts": 1, "locked_at": now() - timedelta(hours=2)}),
        (bad, {"kind": "share_notes", "attempts": 2}), (good, {"kind": "reindex"})])
    db.add_all([died, third, after])
    db.commit()
    with SessionLocal()() as fresh:  # as after a restart: nothing is remembered from before
        drain(fresh)
    for j in (died, third, after):
        db.refresh(j)
    assert (died.status, third.status, after.status) == ("queued", "failed", "done")
    db.execute(delete(Job).where(Job.id == died.id))
    db.execute(delete(Meeting).where(Meeting.id == bad.id))
    db.commit()


def test_stopped_worker_finishes_its_job_first(db, monkeypatch):
    """Updating the app must not throw away a transcription that is being paid for."""
    done = []

    def job(db):
        worker.stop()  # `docker compose up` asks us to stop in the middle of a job
        done.append(1)
    monkeypatch.setitem(worker.HANDLERS, "retention", job)
    monkeypatch.setattr(worker, "stopping", False)
    db.execute(delete(Job))
    worker.enqueue(db, "retention")
    worker.enqueue(db, "retention", delay_s=-1)
    db.commit()
    worker.main()  # returns instead of being killed
    assert done == [1] and sorted(db.scalars(select(Job.status).where(Job.kind == "retention"))) == ["done", "queued"]
    db.execute(delete(Job))  # main() also queued calendar and notetaker checks, which would call the real services
    db.commit()


def test_periodic_jobs_run_once_however_many_workers(db):
    db.execute(delete(Job))
    db.commit()

    def tick(_):
        with SessionLocal()() as s:
            worker.enqueue_periodic(s, "sync_calendars", 600)
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(tick, range(6)))
    assert db.scalar(select(func.count()).select_from(Job)) == 1
    db.execute(delete(Job))  # running it would ask Microsoft about every calendar the other tests connected
    db.commit()


def test_speech_provider_outage_switches_to_the_other(monkeypatch, wav):
    s = stt.settings()
    monkeypatch.setattr(s, "assemblyai_api_key", "x")
    monkeypatch.setattr(s, "deepgram_api_key", "y")
    monkeypatch.setattr(s, "stt_provider", "assemblyai")

    def down(*a):
        raise httpx.ConnectError("down")
    monkeypatch.setitem(stt.PROVIDERS, "assemblyai", down)
    monkeypatch.setitem(stt.PROVIDERS, "deepgram", lambda *a: stt.Transcript([], "en", "deepgram:nova-3"))
    assert stt.transcribe(wav).provider_model == "deepgram:nova-3"
    monkeypatch.setattr(s, "deepgram_api_key", "")
    monkeypatch.setattr(s, "sarvam_api_key", "z")  # keeps what it is sent unless told otherwise, so never without being chosen
    monkeypatch.setitem(stt.PROVIDERS, "sarvam", lambda *a: pytest.fail("sent to Sarvam"))
    with pytest.raises(stt.STTError):
        stt.transcribe(wav)


@pytest.mark.parametrize("used, key", [("assemblyai-stt-3-7", "assemblyai:assemblyai-stt-3-7"), ("universal-2", "assemblyai:universal-2"),
                                       ("their-next-model", "assemblyai:assemblyai-stt-3-7"), (None, "assemblyai:assemblyai-stt-3-7")])
@pytest.mark.parametrize("terms", [[], ["EasyStepIn", "Priya Byrne-Donoghue"]])
def test_assemblyai_survives_a_blip_and_leaves_nothing_behind(monkeypatch, wav, used, key, terms):
    calls, sent, polls = [], {}, iter([httpx.ConnectError("blip"), httpx.Response(502), httpx.Response(200, json={
        "status": "completed", "language_code": "en", "speech_model_used": used, "confidence": 0.61,
        "utterances": [{"speaker": "B", "start": 500, "end": 1500, "text": " Hi "}]})])

    def handler(req):
        calls.append(f"{req.method} {req.url.path}")
        if req.url.path.endswith("/upload"):
            return httpx.Response(200, json={"upload_url": "https://cdn.test/a"})
        if req.method == "POST":
            sent.update(json.loads(req.content))
            return httpx.Response(200, json={"id": "t1"})
        if req.method == "DELETE":
            return httpx.Response(200, json={})
        r = next(polls)
        if isinstance(r, Exception):
            raise r
        return r
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(stt.time, "sleep", lambda s: None)
    out = stt._assemblyai(wav, None, terms)
    assert [(x.speaker, x.start, x.end, x.text) for x in out.segments] == [("S1", 0.5, 1.5, "Hi")]
    assert calls.count("POST /v2/transcript") == 1 and calls[-1] == "DELETE /v2/transcript/t1"
    # Named models and filler setting: both defaults changed when AssemblyAI replaced Universal-3.5 Pro.
    assert sent == {"audio_url": "https://cdn.test/a", "speaker_labels": True, "disfluencies": False,
                    "speech_models": ["assemblyai-stt-3-7", "universal-2"], "language_detection": True,
                    "language_detection_options": {"on_no_speech_detected": "fallback", "fallback_language": "en"},
                    **({"keyterms_prompt": terms} if terms else {})}
    assert out.provider_model == key + ("+terms" if terms else "") and out.confidence == 0.61
    assert 0.15 < stt_cost(out.provider_model, 3600) == pytest.approx(stt_cost(key, 3600) + (0.05 if terms else 0))  # never as free


@pytest.mark.parametrize("language", ["te", None])
def test_language_without_speaker_labels_still_gets_its_words(monkeypatch, wav, language):
    """AssemblyAI refuses a chosen language it has no speaker labels for; with a detected one it leaves them out without a word."""
    sent = []

    def handler(req):
        if req.url.path.endswith("/upload"):
            return httpx.Response(200, json={"upload_url": "https://cdn.test/a"})
        if req.method == "POST":
            sent.append(json.loads(req.content))
            if language and "speaker_labels" in sent[-1]:
                return httpx.Response(400, json={"error": "The following models are not available in this language: speaker_labels"})
            return httpx.Response(200, json={"id": "t1"})
        return httpx.Response(200, json={"status": "completed", "language_code": "te", "speech_model_used": "universal-2", "utterances": None,
                                         "words": [{"text": "\u0c28\u0c2e\u0c38\u0c4d\u0c24\u0c47", "start": 0, "end": 400},
                                                   {"text": "Ravi", "start": 500, "end": 900}]})
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    out = stt._assemblyai(wav, language, ["Kafka"])
    assert [(s.speaker, s.start, s.end, s.text) for s in notes.merge_turns(out.segments)] == [("S1", 0, 0.9, "\u0c28\u0c2e\u0c38\u0c4d\u0c24\u0c47 Ravi")]
    assert len(sent) == (2 if language else 1) and sent[-1]["keyterms_prompt"] == ["Kafka"]  # only the refused feature is dropped


@pytest.fixture
def sarvam(monkeypatch):
    """A stand-in for Sarvam's batch API. Returns the requests it received; `sarvam.status` is what polling answers, in order."""
    class Fake:
        requests, status, busy = [], [], 0
        output = {"language_code": "hi-IN", "transcript": "...", "diarized_transcript": {"entries": [
            {"speaker_id": "SPEAKER_01", "start_time_seconds": 0.5, "end_time_seconds": 1.5, "transcript": " \u0920\u0940\u0915 \u0939\u0948 "},
            {"speaker_id": "SPEAKER_00", "start_time_seconds": 2, "end_time_seconds": 3, "transcript": "Yes"}]}}
    fake = Fake()
    fake.requests, fake.status = [], [httpx.Response(200, json={"job_state": "Completed", "job_details": [
        {"state": "Success", "outputs": [{"file_name": "0.json"}]}]})]

    def handler(req):
        fake.requests.append(req)
        path = req.url.path
        if fake.busy and path == "/speech-to-text/job/v1":
            fake.busy -= 1
            return httpx.Response(429)
        if path.endswith("/status"):
            r = fake.status.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        if path.endswith("/upload-files"):
            return httpx.Response(200, json={"upload_urls": {f: {"file_url": "https://blob.test/in?sig=SIGNED"} for f in json.loads(req.content)["files"]}})
        if path.endswith("/download-files"):
            return httpx.Response(200, json={"download_urls": {"0.json": {"file_url": "https://blob.test/out?sig=SIGNED"}}})
        if path == "/out":
            return httpx.Response(200, json=fake.output)
        return httpx.Response(201 if path == "/in" else 202, json={"job_id": "j1"})
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(stt.time, "sleep", lambda s: None)
    monkeypatch.setattr(stt.settings(), "sarvam_api_key", "test-key")
    return fake


def test_sarvam_survives_a_blip_and_labels_speakers(sarvam, wav):
    sarvam.status[:0] = [httpx.ConnectError("blip"), httpx.Response(429), httpx.Response(200, json={"job_state": "Running"})]
    out = stt._sarvam(wav, None)
    assert [(x.speaker, x.start, x.end, x.text) for x in out.segments] == [("S1", 0.5, 1.5, "\u0920\u0940\u0915 \u0939\u0948"), ("S2", 2, 3, "Yes")]
    assert out.language == "hi" and stt_cost(out.provider_model, 3600) > stt_cost(stt._sarvam_key("hi"), 3600) > 0
    up = next(r for r in sarvam.requests if r.url.path == "/in")
    assert up.headers["content-type"] == "audio/ogg" and up.headers["x-ms-blob-type"] == "BlockBlob"
    for r in sarvam.requests:  # the key goes to Sarvam, never to the file store
        assert ("api-subscription-key" in r.headers) == (r.url.host == "api.sarvam.ai")
    assert sum(r.url.path == "/speech-to-text/job/v1" for r in sarvam.requests) == 1  # paid for once


def test_sarvam_waits_its_turn_when_busy(sarvam, wav):
    """Its limit is shared by every worker, so a full queue must not fail the meeting or hand the audio to someone else."""
    sarvam.busy = 2
    assert len(stt._sarvam(wav, "hi").segments) == 2
    sarvam.busy = 99
    with pytest.raises(httpx.HTTPError, match="429"):
        stt._sarvam(wav, "hi")


def test_sarvam_failures_fall_back_and_leak_nothing(sarvam, wav, monkeypatch):
    s = stt.settings()
    monkeypatch.setattr(s, "stt_provider", "sarvam")
    monkeypatch.setattr(s, "assemblyai_api_key", "x")
    monkeypatch.setitem(stt.PROVIDERS, "assemblyai", lambda *a: stt.Transcript([], "fr", "assemblyai:assemblyai-stt-3-7"))
    assert stt.transcribe(wav, "fr").provider_model.startswith("assemblyai:") and not sarvam.requests  # French: nothing uploaded
    sarvam.status = [httpx.Response(200, json={"job_state": "Completed", "job_details": [{"state": "API Error", "error_message": "bad audio"}]})]
    with pytest.raises(stt.STTError, match="bad audio") as e:  # "Completed" can still hold a failed file
        stt.transcribe(wav, "hi", provider="sarvam")
    sent = json.loads(next(r for r in sarvam.requests if r.url.path == "/speech-to-text/job/v1").content)["job_parameters"]
    assert sent["language_code"] == "hi-IN" and sent["with_diarization"] is True
    assert "test-key" not in str(e.value) and "SIGNED" not in str(e.value)
    monkeypatch.setattr(stt, "duration", lambda p: 7201.0)
    with pytest.raises(stt.STTError, match="2 hours"):
        stt._sarvam(wav, "hi")


def test_failed_download_does_not_reveal_the_recording_link(monkeypatch, tmp_path):
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(403))) as c:
        monkeypatch.setattr(httpx, "stream", c.stream)
        with pytest.raises(Exception, match="403") as e:
            integrations.download("https://s3.test/rec.mp4?X-Amz-Signature=SECRET", tmp_path / "rec.mp4")
    assert "SECRET" not in str(e.value)


def test_benchmark_accepts_a_word_in_either_script_but_still_counts_mistakes(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "bench"))
    from run_bench import wer
    same = {"ऑफिस": "office"}
    assert wer("नए ऑफिस में", "नए office में") == pytest.approx(1 / 3)
    assert wer("नए ऑफिस में", "नए office में", same) == wer("नए ऑफिस में", "नए ऑफिस में", same) == 0
    assert wer("नए ऑफिस में", "नए official में", same) == pytest.approx(1 / 3)


def test_deepgram_is_told_not_to_keep_the_audio(monkeypatch, wav):
    seen = {}

    def post(url, params, **kw):
        seen.update(params)
        return httpx.Response(200, json={"results": {"utterances": [{"speaker": 0, "start": 0, "end": 1, "transcript": "Hi"}]}})
    monkeypatch.setattr(httpx, "post", post)
    assert stt._deepgram(wav, None).segments[0].text == "Hi" and seen["mip_opt_out"] == "true"
    assert seen["diarize_model"] == "latest" and "diarize" not in seen  # the old switch stays on the old model; both together are refused
    assert "keyterm" not in seen
    out = stt._deepgram(wav, None, [f"Project Number {i} Codename" for i in range(50)] + ["\u0930\u093f\u0932\u0940\u091c\u093c" * 8])
    assert 20 < len(seen["keyterm"]) <= 50 and seen["redact_usage"] == "true"  # over 500 tokens in all, Deepgram refuses the recording
    assert stt_cost(out.provider_model, 60) == pytest.approx(0.0065)


def test_meeting_scheduled_in_the_app_shares_the_bot_an_attendee_already_booked(cal, db, monkeypatch):
    """The invite reaches an attendee's calendar, and syncs there, before our own request has finished."""
    (a, b), clients = team("inapp.com", 2)
    start = now() + timedelta(hours=3)
    ev = event(a, start, [a, b], 777)

    def create_event(*_):
        cal.events = {b: [ev]}
        cal.sync(b)
        return {"external_id": "made-in-app", "join_url": ev["join_url"]}
    monkeypatch.setattr(integrations, "create_event", create_event)
    r = clients[a].post("/api/calendar/events", json={"title": "Plan", "start": start.isoformat(), "attendees": [b]})
    assert r.status_code == 200, r.text
    assert len(cal.created) == 1 and len(meetings(db, "inapp.com")) == 1


def test_admin_sees_retention_purges(db):
    (a,), clients = team("purge.com", 1)  # the first user of an organisation may not be an admin
    u = db.scalar(select(User).where(User.email == a))
    u.role = "admin"
    m = ready_meeting(db, a, [a])
    m.created_at = now() - timedelta(days=4000)
    db.commit()
    worker.retention(db)
    rows = [x for x in clients[a].get("/api/admin/audit").json() if x["action"] == "retention_purge"]
    assert len(rows) == 1 and rows[0]["detail"] == {"meetings": 1}


def test_meeting_is_not_lost_when_its_job_is_claimed_before_the_lock_is_free(db, wav, monkeypatch):
    drain(db)
    (a,), _ = team("race.com", 1)
    m = bot_meeting(db, a, wav, monkeypatch, "race-bot", status="queued", audio_path=str(wav), audio_sha256="r" * 64)
    with worker.held(f"meeting:{m.id}"):  # the worker that downloaded the recording has not let go yet
        worker.process_meeting(db, m.id)
        db.commit()
    db.execute(update(Job).values(run_after=now()))  # skip the wait
    db.commit()
    drain(db)
    db.refresh(m)
    assert m.status == "ready" and stt_rows(db, m) == 1


def test_bot_that_no_longer_exists_is_reported_instead_of_checked_for_ever(db, wav, monkeypatch):
    (a,), _ = team("gone.com", 1)
    m = bot_meeting(db, a, wav, monkeypatch, "gone-bot", status="scheduled", started_at=now() - timedelta(hours=13))

    def missing(bot_id):
        req = httpx.Request("GET", "https://recall.test")
        raise httpx.HTTPStatusError("404", request=req, response=httpx.Response(404, request=req))
    monkeypatch.setattr(integrations, "bot_details", missing)
    worker.check_bots(db)
    db.refresh(m)
    assert m.status == "failed"


def test_deleting_a_bot_meeting_deletes_the_vendors_copy(db, wav, monkeypatch):
    (a,), clients = team("delbot.com", 1)
    m = bot_meeting(db, a, wav, monkeypatch, "delbot", status="ready")
    assert clients[a].delete(f"/api/meetings/{m.id}").status_code == 200
    db.execute(update(Job).values(run_after=now()))  # skip the wait
    db.commit()
    drain(db)
    assert DELETED.count("delbot") == 1


def _refused(error, status=400):
    def post(url, **kw):
        return httpx.Response(status, json={"error": error}, request=httpx.Request("POST", url))
    return post


def test_revoked_calendar_is_reported_instead_of_silently_never_joining(db, monkeypatch):
    (a,), clients = team("revoked.com", 1)
    u = db.scalar(select(User).where(User.email == a))
    u.idp = "microsoft"
    db.commit()
    mail = []
    monkeypatch.setattr(integrations, "send_email", lambda to, *a: mail.append(to) or True)

    # An outage or a wrong client secret is not the person's problem: stay connected and try again later.
    monkeypatch.setattr(integrations.httpx, "post", _refused("invalid_client", 401))
    worker.sync_calendars(db)
    assert clients[a].get("/api/me").json()["calendar_connected"] and not mail
    assert clients[a].post("/api/calendar/sync").status_code == 502

    monkeypatch.setattr(integrations.httpx, "post", _refused("invalid_grant"))
    worker.sync_calendars(db)
    worker.sync_calendars(db)
    me = clients[a].get("/api/me").json()
    assert not me["calendar_connected"] and me["calendar_lost"]
    assert mail.count([a]) == 1  # told once, not at every sync
    assert clients[a].post("/api/calendar/sync").status_code == 409


def tasks_meeting(db, *people):
    items = [{"task": f"Task {i}", "owner": "S2", "due": None, "due_text": None, "refs": [i]} for i in range(6)]
    return ready_meeting(db, people[0], people, speaker_map={"S1": "Lead", "S2": "P1"},
                         notes={"summary": "", "decisions": [], "key_points": [], "open_questions": [],
                                "action_items": [*items, {"task": "Lead's own", "owner": "S1", "due": None, "refs": [0]}]})


def test_two_people_editing_tasks_at_once_keep_both_changes(db):
    (a, b), clients = team("tasks.com", 2)
    m = tasks_meeting(db, a, b)

    def tick(i):
        return clients[a].patch(f"/api/meetings/{m.id}/action-items/{i}", json={"was": f"Task {i}", "done": True}).status_code
    with ThreadPoolExecutor(6) as pool:
        assert set(pool.map(tick, range(6))) == {200}
    db.refresh(m)
    assert [x.get("done") for x in m.notes["action_items"]] == [True] * 6 + [None]


def test_people_naming_speakers_at_once_keep_every_name(db):
    (a,), clients = team("names.com", 1)
    m = ready_meeting(db, a, [a], speaker_map={"S9": "Wrong"})

    def call(tag):
        return clients[a].patch(f"/api/meetings/{m.id}", json={"speaker_map": {tag: f" Person {tag} "}}).status_code
    with ThreadPoolExecutor(6) as pool:
        assert set(pool.map(call, [f"S{i}" for i in range(1, 7)])) == {200}
    assert clients[a].patch(f"/api/meetings/{m.id}", json={"title": "Plan", "speaker_map": {"S9": " "}}).status_code == 200  # blank = no name
    db.refresh(m)
    assert m.title == "Plan" and m.speaker_map == {f"S{i}": f"Person S{i}" for i in range(1, 7)}


def test_who_may_change_a_task_and_what_is_kept(db):
    (a, b), clients = team("taskrules.com", 2)
    m = tasks_meeting(db, a, b)
    url = f"/api/meetings/{m.id}/action-items"

    # p1 only has view access: may finish their own task, nothing else.
    assert clients[b].patch(f"{url}/0", json={"was": "Task 0", "done": True}).status_code == 200
    assert clients[b].patch(f"{url}/0", json={"was": "Task 0", "task": "Something easier"}).status_code == 403
    assert clients[b].patch(f"{url}/6", json={"was": "Lead's own", "done": True}).status_code == 403
    assert clients[b].get(f"/api/meetings/{m.id}").json()["my_tasks"] == list(range(6))
    assert [t["can_tick"] for t in clients[b].get("/api/action-items").json() if t["task"] == "Lead's own"] == [False]

    r = clients[a].patch(f"{url}/1", json={"was": "Task 1", "task": "Call the vendor", "owner": "S1", "due": "2026-12-20"})
    assert r.status_code == 200 and r.json()["refs"] == [1]  # still linked to where it was said
    while worker.run_once(db):  # the worker updates the search
        pass
    hits = clients[a].get("/api/search", params={"q": "vendor"}).json()
    assert [h["meeting_id"] for h in hits] == [m.id]
    assert clients[a].patch(f"{url}/1", json={"was": "Call the vendor", "due": None}).json()["due"] is None

    assert clients[a].patch(f"{url}/2", json={"was": "Task 1", "done": True}).status_code == 409  # list changed meanwhile
    assert clients[a].patch(f"{url}/99", json={"was": "x", "done": True}).status_code == 409
    for bad in ({"due": "Friday"}, {"task": " "}, {"task": None}, {"done": None}):
        assert clients[a].patch(f"{url}/2", json={"was": "Task 2", **bad}).status_code == 422
    assert login("x@elsewhere.com").patch(f"{url}/2", json={"was": "Task 2", "done": True}).status_code == 404


def test_files_nobody_owns_are_swept_but_nothing_else_is_touched(db, wav):
    """A crash between saving a file and saving its record leaves a recording that no retention rule would ever find."""
    (a,), _ = team("sweep.com", 1)
    d, old = worker.storage(), time.time() - 2 * 86400

    def put(name, when=old):
        (d / name).write_bytes(b"x")
        os.utime(d / name, (when, when))
        return d / name
    mine = put(f"{uuid.uuid4().hex}.wav")
    ready_meeting(db, a, [a], audio_path=str(mine))
    gone = [put(f"{uuid.uuid4().hex}.mp3"), put(f"12_{uuid.uuid4().hex}.mp3"), put(f"{uuid.uuid4().hex}.stt.ogg")]
    kept = [mine, put(f"{uuid.uuid4().hex}.wav", time.time()), put("holiday.mp3"), put("2026.wav"), put("a" * 40)]  # the last looks like a Git object
    worker.retention(db)
    assert not any(f.exists() for f in gone) and all(f.exists() for f in kept)


def test_no_free_notetaker_is_explained_and_tried_again(cal, db, monkeypatch):
    (a,), clients = team("busy.com", 1)

    def full(*_, **__):
        req = httpx.Request("POST", "https://recall.test")
        raise httpx.HTTPStatusError("507", request=req, response=httpx.Response(507, request=req))
    monkeypatch.setattr(integrations, "create_bot", full)
    r = clients[a].post("/api/meetings/bot", json={"meeting_url": "https://zoom.us/j/5551234"})
    assert r.status_code == 503 and "30 seconds" in r.json()["detail"]
    db.execute(delete(Job))
    cal.events = {a: [event(a, now() + timedelta(minutes=2), [a], 4242)]}
    cal.sync(a)
    job = db.scalar(select(Job).where(Job.kind == "sync_calendars", Job.status == "queued"))
    assert job and job.run_after < now() + timedelta(seconds=40)  # the meeting is about to start: don't wait 10 minutes
    assert not meetings(db, "busy.com")  # no record without a notetaker
    db.delete(job)  # or, after a pause of 30 seconds, it runs in the middle of another test
    db.commit()


def test_notetaker_not_set_up_says_so(monkeypatch):
    """No Recall.ai key: say the notetaker isn't set up, not 'try again in a minute' (it never would work)."""
    from app.config import settings
    monkeypatch.setattr(settings(), "recall_api_key", "")
    c = login("lead@nokey.test")
    assert c.get("/api/me").json()["notetaker_ready"] is False
    r = c.post("/api/meetings/bot", json={"meeting_url": "https://zoom.us/j/123456789"})
    assert r.status_code == 503 and "isn't set up" in r.json()["detail"], r.text
    with SessionLocal()() as db:  # nothing half-made is left behind
        assert not db.scalar(select(Meeting).where(Meeting.meeting_url == "https://zoom.us/j/123456789"))
    monkeypatch.setattr(settings(), "recall_api_key", "KEY-recall")
    assert c.get("/api/me").json()["notetaker_ready"] is True


def test_calendar_waits_for_the_notetaker_key(cal, monkeypatch):
    """Sync with no key books nothing and logs nothing; the first sync after the key is added books the bot."""
    from app.config import settings
    monkeypatch.setattr(settings(), "recall_api_key", "")
    (lead,), _ = team("waits.test", 1)
    cal.events["p0@waits.test"] = [{"external_id": "w1", "title": "Plan", "start": now() + timedelta(hours=2),
                                    "end": now() + timedelta(hours=3), "attendees": [],
                                    "join_url": "https://zoom.us/j/555000111"}]
    cal.sync(lead)
    assert cal.created == []
    monkeypatch.setattr(settings(), "recall_api_key", "KEY-recall")
    cal.sync(lead)
    assert cal.created == ["https://zoom.us/j/555000111"]
