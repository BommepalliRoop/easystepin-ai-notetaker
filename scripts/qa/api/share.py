import httpx, glob, time, os, email, email.policy
from email.utils import getaddresses
B = "http://127.0.0.1:8200"; MAIL = os.path.expanduser("~/.cache/easystepin-qa/mail/*.eml")
c = httpx.Client(base_url=B, headers={"x-requested-with": "esn"}, timeout=60, limits=httpx.Limits(max_keepalive_connections=0))
assert c.post("/auth/dev-login", json={"email": "priya@alpha.test"}).status_code == 200
print("policy: sharing outside allowed?", httpx.get("http://127.0.0.1:8201/api/admin/policy").json()["share_external"])
for who in (["evil@outside.com"], ["evil@outside.com, x@alpha.test"], []):
    old = set(glob.glob(MAIL))
    r = c.post("/api/meetings/2/share", json={"emails": who})
    time.sleep(4)
    new = set(glob.glob(MAIL)) - old
    print("\nshare with", who, "->", r.status_code, r.text[:100])
    for f in new:
        m = email.message_from_bytes(open(f, "rb").read(), policy=email.policy.default)
        print("   an email went to:", [a for _, a in getaddresses(m.get_all("To", []))], "| subject:", m["Subject"])
