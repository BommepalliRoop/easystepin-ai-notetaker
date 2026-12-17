import httpx, glob, os, time, email, email.policy, zipfile, io, re
B = "http://127.0.0.1:8200"
c = httpx.Client(base_url=B, headers={"x-requested-with": "esn"}, timeout=60, limits=httpx.Limits(max_keepalive_connections=0))
c.post("/auth/dev-login", json={"email": "meera@alpha.test"})
old = set(glob.glob(os.path.expanduser("~/.cache/easystepin-qa/mail/*.eml")))
print("share:", c.post("/api/meetings/3/share", json={"emails": ["priya@alpha.test"]}).status_code); time.sleep(4)
for f in set(glob.glob(os.path.expanduser("~/.cache/easystepin-qa/mail/*.eml"))) - old:
    m = email.message_from_bytes(open(f, "rb").read(), policy=email.policy.default)
    h = m.get_body(("html",)).get_content()
    tags = sorted(set(re.findall(r"<\s*([a-zA-Z/]\w*)", h)))
    print("subject:", m["Subject"][:90]); print("tags in the email:", tags); print("script or handler got in:", bool(re.search(r"<script|<img[^>]+onerror|javascript:", h, re.I)), "| links:", sorted(set(re.findall(r'href="([^"]+)"', h))))
r = c.get("/api/meetings/3/export.md"); print("markdown:", r.status_code, r.headers["content-type"], "| nosniff:", r.headers.get("x-content-type-options")); print(r.text[:500])
r = c.get("/api/meetings/3/export.docx"); z = zipfile.ZipFile(io.BytesIO(r.content)); x = z.read("word/document.xml").decode(); print("word:", r.status_code, "| raw script tag in it:", "<script" in x, "| formulas or fields:", bool(re.search("instrText|w:fldSimple", x)))
