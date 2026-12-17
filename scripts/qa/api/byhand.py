"""By-hand API checks against the test copy. Prints every check; FAIL = not what a careful person would expect."""
import glob
import os
import json
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx

B = "http://127.0.0.1:8200"
MAIL = os.path.expanduser("~/.cache/easystepin-qa/mail/*.eml")
bad = []


def ok(name, good, extra=""):
    print(("ok   " if good else "FAIL ") + name + (f"   [{str(extra)[:260]}]" if extra != "" else ""))
    if not good:
        bad.append(name)


def who(email):
    c = httpx.Client(base_url=B, headers={"x-requested-with": "esn"}, timeout=60, limits=httpx.Limits(max_keepalive_connections=0))
    r = c.post("/auth/dev-login", json={"email": email})
    assert r.status_code == 200, r.text
    return c


aman, priya, daniel, meera, olga, boris = (who(e) for e in (
    "aman@alpha.test", "priya@alpha.test", "daniel@alpha.test", "meera@alpha.test", "olga@beta.test", "boris@beta.test"))
anon = httpx.Client(base_url=B, headers={"x-requested-with": "esn"}, timeout=60, limits=httpx.Limits(max_keepalive_connections=0))


def upload(c, data=None, **details):
    """Upload the sound of meeting 77 again (or other bytes) and make a meeting from it."""
    data = SOUND if data is None else data
    key = uuid.uuid4().hex
    r = c.put(f"/api/uploads/{key}?at=0", content=data, headers={"content-type": "application/octet-stream"})
    if r.status_code != 200:
        return r
    return c.post("/api/meetings", json={"upload": key, "filename": "standup.wav", "size": len(data), "consent": True} | details)


SOUND = aman.get("/api/meetings/77/audio").content


def ready(c, mid):
    for _ in range(80):
        m = c.get(f"/api/meetings/{mid}").json()
        if m.get("status") in ("ready", "failed"):
            return m
        time.sleep(0.25)
    return m


def section(t):
    print(f"\n--- {t}")


section("titles, names and tasks")
r = priya.patch("/api/meetings/2", json={"title": "   "})
ok("a title of spaces keeps the old title", r.status_code == 200 and priya.get("/api/meetings/2").json()["title"].strip(), r.status_code)
r = priya.patch("/api/meetings/2", json={"title": "x" * 301})
ok("a title over 300 characters is refused", r.status_code == 422, r.text)
for t in ("A\u0000B", "A\ud800B"):
    r = priya.request("PATCH", "/api/meetings/2", content=json.dumps({"title": t}), headers={"content-type": "application/json"})
    ok(f"a title with {json.dumps(t)} is refused, not a server error", r.status_code == 422, f"{r.status_code} {r.text}")
r = priya.patch("/api/meetings/2", json={"speaker_map": {"S1": "A" * 500, "<b>": "x", "S2": "  "}})
m = priya.get("/api/meetings/2").json()
ok("speaker names are cut and empty ones dropped", r.status_code == 200 and all(len(v) <= 100 for v in m["speaker_map"].values()), m["speaker_map"].keys())
m = priya.get("/api/meetings/1").json()
items = m["notes"]["action_items"]
for due in ("2026-02-30", "tomorrow", "0000-00-00", "99999-01-01", "2026-12-20T10:00"):
    r = priya.patch("/api/meetings/1/action-items/0", json={"was": items[0]["task"], "due": due})
    ok(f"a due date of {due!r} is refused", r.status_code == 422, r.status_code)
for due in ("0001-01-01", "9999-12-31"):
    r = priya.patch("/api/meetings/1/action-items/0", json={"was": items[0]["task"], "due": due})
    ok(f"due {due}: the meeting, its email, exports and My tasks still open", r.status_code == 200 and all(
        priya.get(p).status_code == 200 for p in ("/api/meetings/1", "/api/meetings/1/export.md", "/api/meetings/1/export.docx", "/api/action-items")))
r = priya.patch("/api/meetings/1/action-items/0", json={"was": items[0]["task"], "due": items[0].get("due")})
r = priya.patch("/api/meetings/1/action-items/0", json={"was": "something else", "done": True})
ok("a task that changed meanwhile: refused, with a reason", r.status_code == 409, r.text)
for i in (-1, 10_000, 2**31, 2**63):
    r = priya.patch(f"/api/meetings/1/action-items/{i}", json={"was": "x", "done": True})
    ok(f"task number {i}: refused", r.status_code in (404, 409, 422), r.status_code)
r = priya.patch("/api/meetings/1/action-items/0", json={"was": items[0]["task"], "task": "   "})
ok("an empty task is refused", r.status_code == 422, r.status_code)

section("uploads")
r = upload(aman, b"this is not sound" * 1000, title="Not sound")
ok("a file without sound is refused with a reason", r.status_code == 422, r.text)
r = upload(aman, b"", title="Empty")
ok("an empty file is refused", r.status_code == 422, f"{r.status_code} {r.text}")
r = upload(aman, consent=False)
ok("no consent: refused", r.status_code == 422, r.text)
r = upload(aman, size=len(SOUND) + 5)
ok("wrong size: refused", r.status_code == 409, r.text)
r = upload(aman, upload="../../../etc/passwd")
ok("a path instead of an upload key: refused", r.status_code == 422, r.status_code)
for name in ("../../evil.html", "a.html", "x" * 400 + ".wav", "nul\u0000.wav", ".wav", "", "a/b/c.wav"):
    r = upload(aman, filename=name, title="")
    got = r.json() if r.status_code < 500 else r.text
    t = aman.get(f"/api/meetings/{got['id']}").json()["title"] if r.status_code == 200 else got
    ok(f"file name {name[:20]!r}", r.status_code in (200, 422), f"{r.status_code} title={str(t)[:60]!r}")
for lang in ("xx", "en-US", "zz; drop", "\u0000"):
    r = upload(aman, language=lang, title="Language " + lang)
    ok(f"language {lang!r}: no server error", r.status_code < 500, f"{r.status_code} {r.text[:120]}")
before = len(priya.get("/api/meetings").json())
for when in ("9999-12-31T23:59:59Z", "0001-01-01T00:00:00+14:00", "0001-01-01T00:00:00Z", "2099-01-01T00:00:00Z"):
    r = upload(aman, title=f"When {when}", started_at=when, participants="priya@alpha.test")
    lists = {n: c.get("/api/meetings").status_code for n, c in (("owner", aman), ("participant", priya))}
    ok(f"a meeting dated {when}: the meeting lists still open", r.status_code < 500 and set(lists.values()) == {200}, f"create {r.status_code}, lists {lists}")
r = aman.get("/api/meetings")
if r.status_code != 200:
    print("     (the list is broken now: stopping the date checks)")

section("sharing")
for e in ("plain", "a@", "@alpha.test", "a b@alpha.test", "a@@alpha.test", "evil@outside.com, x@alpha.test", "evil@outside.com x@alpha.test",
          "evil@outside.com\nBcc: y@alpha.test", "<evil@outside.com>x@alpha.test", "x@alpha.test\u0000", "a" * 330 + "@alpha.test"):
    r = aman.post("/api/meetings/13/share", json={"emails": [e], "send_email": False})
    ok(f"share with {e[:45]!r}: refused", r.status_code in (422, 403), f"{r.status_code} {r.text[:90]}")
r = aman.post("/api/meetings/13/share", json={"emails": ["outside@elsewhere.com"], "send_email": False})
ok("share outside the company: refused by policy", r.status_code == 403, r.text)
acc = aman.get("/api/meetings/13").json()["access"]
ok("only real addresses are on the list", all(a["email"].count("@") == 1 and " " not in a["email"] for a in acc), [a["email"][:60] for a in acc])
r = aman.post("/api/meetings/13/share", json={"emails": ["aman@alpha.test"], "role": "viewer", "send_email": False})
ok("sharing with yourself keeps you the owner", aman.get("/api/meetings/13").json()["role"] == "owner")
r = aman.delete("/api/meetings/13/access/aman@alpha.test")
ok("the owner can't remove themself", aman.get("/api/meetings/13").json().get("role") == "owner")
r = aman.post("/api/meetings/13/share", json={"emails": [], "send_email": True})
ok("sharing with nobody doesn't email everybody", r.status_code == 422, f"{r.status_code} {r.text[:100]}")

section("the notetaker")
for url in ("http://zoom.us/j/123", "https://evil.com/?zoom.us/j/123", "https://zoom.us.evil.com/j/123456789", "javascript:alert(1)//zoom.us",
            "https://evil.com/teams.microsoft.com/l/meetup-join/1", "https://user:pw@evil.com/zoom.us/j/1", "https://zoom.us/"):
    r = aman.post("/api/meetings/bot", json={"meeting_url": url})
    ok(f"send the notetaker to {url[:60]}: refused", r.status_code == 422, f"{r.status_code} {r.text[:80]}")
r = aman.post("/api/meetings/bot", json={"meeting_url": "https://zoom.us/j/99988877766", "participants": ["evil@outside.com"], "title": "Bot with an outsider"})
ok("the notetaker form: people outside the company are refused, as on every other form", r.status_code in (403, 422), f"{r.status_code} {r.text[:100]}")

section("search, ask, translate")
for q in ("%", "_", "\\", "'", '"', "''; drop table meetings;--", "a" * 5000, "\u0000", "😀", "&|!():*<->", "रिपोर्ट", "the", "   "):
    r = aman.get("/api/search", params={"q": q})
    ok(f"search {q[:26]!r}", r.status_code in (200, 422), f"{r.status_code} {len(r.json()) if r.status_code == 200 else r.text[:80]}")
for q in ("", "a", "x" * 1001, "\u0000\u0000", "What did we decide?"):
    r = aman.post("/api/ask", json={"question": q, "meeting_id": 77})
    ok(f"ask {q[:20]!r}", r.status_code in (200, 422), f"{r.status_code} {r.text[:90]}")
r = aman.post("/api/ask", json={"question": "What did we decide?", "meeting_id": 76})
ok("ask about another company's meeting: not found", r.status_code == 404, r.text)
r = aman.post("/api/ask", json={"question": "What is the Beta secret merger plan?"})
ok("ask across meetings never uses another company's", "merger" not in json.dumps(r.json().get("sources", r.json().get("citations", []))).lower(), r.text[:160])
for lang in ("", "x", "hi", "y" * 21, "\u0000\u0000"):
    r = aman.post("/api/meetings/77/translate", json={"lang": lang})
    ok(f"translate to {lang[:8]!r}", r.status_code in (200, 422), f"{r.status_code} {r.text[:70]}")
r = aman.post("/api/meetings/6/translate", json={"lang": "hi"})
ok("translate a failed meeting: says why not", r.status_code == 409, r.text)

section("calendar")
r = aman.get("/api/calendar"); evs = r.json()
ok("calendar opens", r.status_code == 200, len(evs))
far = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
for body in ({"title": "x", "start": far, "minutes": 4}, {"title": "x", "start": far, "minutes": 601}, {"title": "x" * 301, "start": far},
             {"title": "x", "start": "soon"}, {"title": "x", "start": far, "attendees": ["nobody"]}, {"title": "x", "start": "9999-12-31T23:59:00Z"}):
    r = aman.post("/api/calendar/events", json=body)
    ok(f"schedule {json.dumps(body)[:70]}: refused, no server error", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:100]}")
r = olga.post("/api/calendar/events", json={"title": "x", "start": far})
ok("schedule without a connected calendar: says so", r.status_code == 409, r.text)
if evs:
    r = priya.post(f"/api/calendar/{evs[0]['id']}/record", json={"record": False})
    ok("someone else's calendar event: not found", r.status_code == 404, r.status_code)

section("administration")
pol = aman.get("/api/admin/policy").json()
for k, v in (("audio_retention_days", -1), ("transcript_retention_days", 0), ("transcript_retention_days", 99999), ("consent_message", "short"),
             ("consent_message", "x" * 501), ("auto_join", "always"), ("summary_language", "x"), ("terms", ["x" * 51]), ("terms", ["a"] * 51 + ["b"])):
    r = aman.put("/api/admin/policy", json=pol | {k: v})
    ok(f"policy {k}={str(v)[:20]}", r.status_code == 422 or (k == "terms" and r.status_code == 200 and len(v) > 50), f"{r.status_code} {r.text[:90]}")
r = aman.request("PUT", "/api/admin/policy", content=json.dumps(pol | {"consent_message": "A note taker is here\u0000 and it records."}), headers={"content-type": "application/json"})
ok("policy text with a NUL: refused, not a server error", r.status_code == 422, r.status_code)
aman.put("/api/admin/policy", json=pol)
for c, n in ((priya, "member"), (anon, "nobody")):
    for p in ("policy", "ai", "users", "usage", "audit"):
        r = c.get(f"/api/admin/{p}")
        ok(f"admin/{p} as {n}", r.status_code == (403 if c is priya else 401), r.status_code)
us = {u["email"]: u for u in aman.get("/api/admin/users").json()}
ok("an admin sees only their own company's people", not any("beta" in e for e in us), list(us))
r = aman.patch(f"/api/admin/users/{us['aman@alpha.test']['id']}", json={"role": "member"})
ok("an admin can't demote themself", r.status_code == 409, r.text)
theirs = {u["email"]: u for u in olga.get("/api/admin/users").json()}
r = aman.patch(f"/api/admin/users/{theirs['boris@beta.test']['id']}", json={"active": False})
ok("another company's person: not found", r.status_code == 404, r.status_code)
for d in (0, -5, 366, 10**9, 2**63):
    r = aman.get("/api/admin/usage", params={"days": d})
    ok(f"usage for {d} days", r.status_code in (200, 422), r.status_code)
for n in (0, 10**9, 2**63):
    r = aman.get("/api/admin/audit", params={"limit": n})
    ok(f"audit log, {n} lines", r.status_code in (200, 422), r.status_code)

section("an AI model with a long name")
long = "hf.co/unsloth/DeepSeek-R1-0528-Qwen3-8B-GGUF:DeepSeek-R1-0528-Qwen3-8B-UD-Q4_K_XL"
r = aman.put("/api/admin/ai", json={"provider": "own", "model": long, "url": "http://127.0.0.1:8299/v1", "key": "made-up-key-1234"})
ok(f"a model name of {len(long)} characters is accepted or refused clearly", r.status_code in (200, 422), f"{r.status_code} {r.text[:120]}")
if r.status_code == 200:
    r = aman.post("/api/meetings/77/translate", json={"lang": "te"})
    ok("and AI calls work with it", r.status_code == 200, f"{r.status_code} {r.text[:120]}")
    r = upload(aman, title="Long model name")
    m = ready(aman, r.json()["id"])
    ok("and a meeting gets its notes", m["status"] == "ready", f"{m['status']} {m.get('error')}")
aman.delete("/api/admin/ai")

section("numbers too large for the database")
for path in (f"/api/meetings/{2**31}", f"/api/meetings/{2**63}", f"/api/meetings/{10**30}", f"/api/meetings?offset={2**63}", f"/api/search?q=x&meeting_id={2**40}"):
    r = aman.get(path)
    ok(f"GET {path[:60]}", 400 <= r.status_code < 500 or r.status_code == 200, r.status_code)

print(f"\n{len(bad)} not as expected:")
for b in bad:
    print(" -", b)
