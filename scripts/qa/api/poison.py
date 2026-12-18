import httpx, uuid, time
B = "http://127.0.0.1:8200"
def who(e):
    c = httpx.Client(base_url=B, headers={"x-requested-with": "esn"}, timeout=60, limits=httpx.Limits(max_keepalive_connections=0))
    assert c.post("/auth/dev-login", json={"email": e}).status_code == 200
    return c
SOUND = who("aman@alpha.test").get("/api/meetings/77/audio").content
c = who("olga@beta.test"); key = uuid.uuid4().hex
c.put(f"/api/uploads/{key}?at=0", content=SOUND, headers={"content-type": "application/octet-stream"})
mid = c.post("/api/meetings", json={"upload": key, "filename": "a.wav", "size": len(SOUND), "consent": True, "title": "Beta's normal meeting"}).json()["id"]
for s in (2, 10, 20, 30):
    time.sleep(s if s == 2 else 10); print(f"  another company's normal upload: {c.get(f'/api/meetings/{mid}').json()['status']}")
