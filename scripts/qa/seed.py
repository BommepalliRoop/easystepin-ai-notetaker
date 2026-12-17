"""Made-up people, meetings and calendar events for the test copy: two companies and every state a meeting can be in."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import func, select

from app import search
from app.models import (AIUsage, CalendarEvent, Meeting, MeetingAccess, Org, Segment, SessionLocal, User, now)
from app.security import encrypt

ROOT = Path(__file__).resolve().parents[2]
PEOPLE = [("aman@alpha.test", "Aman Verma"), ("priya@alpha.test", "Priya Sharma"), ("daniel@alpha.test", "Daniel Roy"),
          ("meera@alpha.test", "Meera Iyer"), ("left@alpha.test", "Lena Left"), ("olga@beta.test", "Olga Novak"),
          ("boris@beta.test", "Boris Beta")]
HOSTILE = "<img src=x onerror=\"document.title='XSS'\"><script>document.title='XSS'</script>"


def login(base, email, name=""):
    c = httpx.Client(base_url=base, headers={"x-requested-with": "esn"}, timeout=60)
    c.post("/auth/dev-login", json={"email": email, "name": name}).raise_for_status()
    return c


def upload(c, path: Path, **details):
    import uuid
    data, key = path.read_bytes(), uuid.uuid4().hex
    for at in range(0, len(data), 4 << 20):
        c.put(f"/api/uploads/{key}?at={at}", content=data[at:at + (4 << 20)]).raise_for_status()
    r = c.post("/api/meetings", json={"upload": key, "filename": path.name, "size": len(data), "consent": True, **details})
    r.raise_for_status()
    return r.json()["id"]


def iso(**ago):
    return (now() - timedelta(**ago)).isoformat()


def notes(title, summary, tasks=(), decisions=(), points=(), questions=(), lang="en"):
    return {"title": title, "language": lang, "summary": summary,
            "action_items": [{"task": t, "owner": o, "due": d, "due_text": dt, "refs": r, **x} for t, o, d, dt, r, x in tasks],
            "decisions": [{"text": t, "refs": r} for t, r in decisions], "key_points": [{"text": t, "refs": r} for t, r in points],
            "open_questions": [{"text": t, "refs": r} for t, r in questions]}


def day(n):
    return (datetime.now().date() + timedelta(days=n)).isoformat()


def fill(base):
    db = SessionLocal()()
    if db.scalar(select(func.count()).select_from(User)):
        return
    clients = {e: login(base, e, n) for e, n in PEOPLE}
    users = {u.email: u for u in db.scalars(select(User))}
    users["left@alpha.test"].active = False
    alpha, beta = (db.scalar(select(Org).where(Org.domain == d)) for d in ("alpha.test", "beta.test"))
    alpha.name, beta.name = "Alpha Works", "Beta Traders"
    db.commit()

    def mk(owner, title, when, segs=(), n=None, status="ready", access=None, names=None, **kw):
        u = users[owner]
        m = Meeting(org_id=u.org_id, owner_id=u.id, title=title, started_at=when, status=status, notes=n, speaker_map=names or {},
                    duration_s=kw.pop("duration_s", segs[-1][3] if segs else 0), language=kw.pop("language", "en"),
                    consent=kw.pop("consent", {"method": "uploader_attestation", "by": owner, "at": iso(days=1)}), **kw)
        db.add(m)
        db.flush()
        for email, role in {owner: "owner", **(access or {})}.items():
            db.add(MeetingAccess(meeting_id=m.id, email=email, role=role))
        for i, (who, text, a, b) in enumerate(segs):
            db.add(Segment(meeting_id=m.id, idx=i, speaker=who, start=a, end=b, text=text))
        db.flush()
        if segs or n:
            search.index_meeting(db, m)
        db.commit()
        return m

    t = now()
    A, P, D, M = "aman@alpha.test", "priya@alpha.test", "daniel@alpha.test", "meera@alpha.test"

    # a three-hour meeting with eight speakers
    said = ["We still need the numbers from the March pilot before anybody signs anything.",
            "The warehouse team can start on the new labels once the printer has been replaced.",
            "I spoke to the customer this morning, and they are happy with the second version of the form.",
            "Let's not change the price list until the finance team has checked the tax codes.",
            "The test server was down for about twenty minutes, and nobody was told until the afternoon."]
    long = [(f"S{i % 8 + 1}", said[i % 5] + (" " + said[(i * 3) % 5] if i % 4 == 0 else ""), i * 9.0, i * 9.0 + 8) for i in range(1200)]
    mk(A, "Quarterly operations review with the warehouse, finance, support and product teams, including the March pilot, the label "
          "printer, the price list, the tax codes and everything else that was left open after the last two reviews in October",
       t - timedelta(days=2), long,
       notes("Quarterly operations review", "Eight teams went through the March pilot, the label printer and the price list. " * 6,
             [(f"Send the {w} figures to finance and copy the support team", f"S{i % 8 + 1}", day(i - 4), "by Friday", [i * 30], {})
              for i, w in enumerate(["March", "April", "May", "June", "July", "August", "September", "October", "November", "December"])],
             [(f"Keep supplier number {i} until the end of the quarter.", [i * 40]) for i in range(8)],
             [(f"Point {i}: the pilot needs a second round of checks before the next release.", [i * 25]) for i in range(15)],
             [("Who signs the new printer contract?", [12]), ("Do we need a second warehouse?", [60])]),
       access={P: "editor", D: "viewer"},
       names={"S1": "Aman", "S2": "Priya", "S3": "Daniel", "S4": "Meera", "S5": "Lakshmi Venkataramanan-Subrahmanyam", "S6": "Tom"})

    # Hindi, Telugu and English
    mk(P, "హైదరాబాద్ टीम की साप्ताहिक बैठक", t - timedelta(days=1, hours=3),
       [("S1", "नमस्ते सब लोग, आज हम नए पोर्टल के बारे में बात करेंगे।", 0, 6),
        ("S2", "నేను రేపు సాయంత్రం 5 గంటలకల్లా రిపోర్ట్ పంపిస్తాను.", 7, 13),
        ("S1", "ठीक है, और payment gateway का काम Friday तक पूरा कर दो।", 14, 20),
        ("S2", "సరే, నేను చేస్తాను. Testing కూడా అప్పుడే అయిపోతుంది.", 21, 27)],
       notes("హైదరాబాద్ टीम की साप्ताहिक बैठक", "टीम ने नए पोर्टल और payment gateway पर चर्चा की। రిపోర్ట్ రేపు వస్తుంది.",
             [("రిపోర్ట్ పంపించడం", "S2", day(1), "రేపు సాయంత్రం 5 గంటలకల్లా", [1], {"due_time": "5:00 PM"}),
              ("Payment gateway का काम पूरा करना", "S2", day(3), "Friday तक", [2], {})],
             [("नया पोर्टल पहले Hyderabad में शुरू होगा।", [0])], [("Testing भी Friday तक हो जाएगी।", [3])], lang="hi"),
       access={A: "viewer"}, names={"S1": "प्रिया", "S2": "రవి"}, language="hi")

    # text that would run as code if it weren't escaped
    mk(M, HOSTILE, t - timedelta(days=1), [("S1", f"Please open {HOSTILE} now", 0, 5), ("S2", "javascript:alert(1) =cmd|'/c calc'!A1", 6, 9)],
       notes(HOSTILE, f"Summary {HOSTILE}", [(f"Task {HOSTILE}", HOSTILE, None, HOSTILE, [0], {}), ("=1+1", "S2", day(-3), "", [1], {})],
             [(f"Decision {HOSTILE}", [0])], [(f"Point {HOSTILE}", [1])], [(f"Question {HOSTILE}", [0])]),
       access={A: "viewer", P: "viewer"}, names={"S1": HOSTILE[:100], "S2": "\"><b>bold</b>"})

    # one long word, so a line can't break
    mk(A, "W" * 120, t - timedelta(days=3), [("S1", "x" * 400, 0, 9)],
       notes("W" * 120, "y" * 500, [("z" * 300, "S1", day(5), "in five days", [0], {"confidence": "low"})], [("q" * 300, [0])]),
       names={"S1": "N" * 100})

    # nothing in it
    mk(A, "Silent recording", t - timedelta(days=4), (), notes("Silent recording", "No speech was detected in this recording."), duration_s=65)

    # every state on the way to notes, and what can go wrong
    mk(A, "Customer call that failed", t - timedelta(days=1, hours=1), (), None, "failed",
       error="The speech-to-text service couldn't process this recording.",
       progress={"steps": [["preparing", iso(hours=25)], ["transcribing", iso(hours=24.9)]], "audio_s": 900, "speech_s": 720})
    mk(A, "Notes failed but the transcript is there", t - timedelta(days=1, hours=2), [("S1", "We can read this anyway.", 0, 4)], None, "failed",
       error="The transcript is ready, but the AI service couldn't write the notes.",
       progress={"steps": [["preparing", iso(hours=26)], ["transcribing", iso(hours=25.9)], ["notes", iso(hours=25.8)]], "audio_s": 61, "speech_s": 60})
    mk(A, "Waiting in line.m4a", t - timedelta(minutes=8), (), None, "queued", progress={"steps": [], "file": "Waiting in line.m4a"})
    mk(A, "Being transcribed", t - timedelta(minutes=9), (), None, "processing",
       progress={"steps": [["preparing", iso(minutes=2)], ["transcribing", iso(minutes=1)]], "audio_s": 1800, "speech_s": 1500})
    bot = {"source": "bot", "consent": {"method": "bot_chat_announcement", "by": A, "at": iso(hours=1), "text": "x"}}
    mk(A, "Teams call being recorded", t - timedelta(minutes=5), (), None, "recording", platform="teams", bot_id="bot-live",
       meeting_url="https://teams.microsoft.com/l/meetup-join/live", progress={"steps": [["recording", iso(minutes=4)]]}, **bot)
    mk(A, "Tomorrow's customer demo", t + timedelta(days=1), (), None, "scheduled", platform="zoom", bot_id="bot-tomorrow",
       meeting_url="https://zoom.us/j/99887766", **bot)
    mk(A, "Old meeting without its transcript", t - timedelta(days=400), (),
       notes("Old meeting", "The transcript was deleted, the notes were kept.", [("Order new chairs", "Tom", day(-390), "next week", [3], {})],
             [("Move the office in May.", [4])]), transcript_purged=True, duration_s=1800, access={P: "viewer"})
    mk(A, "Guests without an invite", t - timedelta(days=5), [("S1", "Welcome, everybody.", 0, 3), ("S2", "Thanks for having us.", 4, 7)],
       notes("Guests without an invite", "Two people joined who weren't invited."), platform="zoom", source="bot",
       consent=bot["consent"], participants=[{"email": P, "name": "Priya Sharma"}, {"name": "Daniel Roy", "uninvited": True, "email": ""},
                                             {"name": "Somebody Else", "uninvited": True, "email": ""}],
       notes_meta={"email_error": "The notes weren't emailed. Sending failed three times. Use Share to send them again.",
                   "validation": {"dropped": 2, "low_support": 1}, "stt_confidence": 0.5}, access={P: "viewer"})

    # the second meeting of a series shows what is still open from the first
    for back in (8, 1):
        mk(A, "Weekly product sync", t - timedelta(days=back, hours=5), [("S1", "Same time next week.", 0, 4)],
           notes("Weekly product sync", "A short round of updates.", [("Update the roadmap page", "Priya Sharma", day(-1 if back == 8 else 4), "", [0], {}),
                                                                      ("Book the demo room", "Aman Verma", day(2), "", [0], {"due_time": "11:30 AM"})]),
           access={P: "viewer"}, names={"S1": "Aman"})

    # enough to need "Show older meetings"
    for i in range(60):
        mk(A, f"Daily stand-up {60 - i}", t - timedelta(days=10 + i), [("S1", "Nothing is blocked today.", 0, 30)],
           notes("Daily stand-up", "Nothing is blocked."), names={"S1": "Aman"})

    # the other company
    mk("olga@beta.test", "Beta secret merger plan", t - timedelta(days=1), [("S1", "The merger with Gamma is confidential.", 0, 5)],
       notes("Beta secret merger plan", "Olga plans a merger with Gamma.", [("Call Gamma's lawyer", "S1", day(2), "", [0], {})],
             [("Merge with Gamma in June.", [0])]), access={"boris@beta.test": "viewer"}, names={"S1": "Olga"})

    for i in range(30):
        db.add(AIUsage(org_id=alpha.id, task=["stt", "extract", "qa"][i % 3], provider=["deepgram", "anthropic", "anthropic"][i % 3],
                       model=["nova-3", "claude-haiku-5-5", "claude-sonnet-5-5"][i % 3], input_tokens=9000, output_tokens=900, audio_seconds=1800 if i % 3 == 0 else 0,
                       latency_ms=4200, cost_usd=0.03 * (i % 7), created_at=t - timedelta(days=i)))
    db.commit()

    # one real upload through the whole pipeline
    upload(clients[A], ROOT / "bench/samples/release_review.wav", participants=f"{P}, {D}", started_at=iso(hours=3))
    db.close()


def events_of(provider, access, days=7):
    t = now().replace(minute=0, second=0, microsecond=0)
    ev = lambda i, title, start, mins, url, n=3: {"external_id": f"ev{i}", "title": title, "start": start, "end": start + timedelta(minutes=mins),  # noqa: E731
                                                  "join_url": url, "attendees": [{"name": f"Guest {k}", "email": f"guest{k}@alpha.test"} for k in range(n)]}
    return [ev(1, "Design review", t + timedelta(hours=1), 30, "https://teams.microsoft.com/l/meetup-join/design"),
            ev(2, "Supplier call with a long title that goes on for a while, because people write these", t + timedelta(hours=2), 60, "https://us02web.zoom.us/j/8123456789", 14),
            ev(3, "Lunch", t + timedelta(hours=3), 60, None), ev(4, "Budget", t + timedelta(days=1), 45, "https://meet.google.com/abc-defg-hij"),
            ev(5, "Planning", t + timedelta(days=3), 90, "https://teams.microsoft.com/l/meetup-join/plan")]


def connect_calendar():
    db = SessionLocal()()
    for email, idp in (("aman@alpha.test", "microsoft"),):
        u = db.scalar(select(User).where(User.email == email))
        u.refresh_token_enc, u.idp = encrypt("stand-in"), idp
        from app import worker
        db.commit()
        worker.sync_user_calendar(db, u)
    db.close()
