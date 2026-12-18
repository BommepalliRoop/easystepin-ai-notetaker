"""Which dates break the meeting list? Each one on its own person's list, so one can't hide another."""
import httpx, uuid, glob, time
B = "http://127.0.0.1:8200"
def who(e):
    c = httpx.Client(base_url=B, headers={"x-requested-with": "esn"}, timeout=60, limits=httpx.Limits(max_keepalive_connections=0))
    assert c.post("/auth/dev-login", json={"email": e}).status_code == 200
    return c
SOUND = who("aman@alpha.test").get("/api/meetings/77/audio").content
for n, when in enumerate(("9999-12-31T23:59:59Z", "9999-12-31T10:00:00Z", "0001-01-01T00:00:00+14:00", "0001-01-01T00:00:00Z", "0020-12-16T10:00:00Z",
                          "0202-12-16T10:00:00Z", "1899-12-16T10:00:00Z", "2099-01-01T00:00:00Z")):
    c = who(f"date{n}@alpha.test"); colleague = who(f"colleague{n}@alpha.test")
    key = uuid.uuid4().hex
    c.put(f"/api/uploads/{key}?at=0", content=SOUND, headers={"content-type": "application/octet-stream"})
    r = c.post("/api/meetings", json={"upload": key, "filename": "a.wav", "size": len(SOUND), "consent": True, "started_at": when, "title": "t", "participants": f"colleague{n}@alpha.test"})
    codes = {p: colleague.get(p).status_code for p in ("/api/meetings", "/api/action-items", "/api/search?q=release", f"/api/meetings/{r.json().get('id')}")}
    print(when, "create", r.status_code, "| the colleague's pages:", codes)
