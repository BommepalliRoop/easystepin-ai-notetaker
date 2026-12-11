"""Throughput of our own code under concurrent load, with the AI providers replaced by instant fakes.

    .venv/bin/python bench/load_test.py --meetings 50 --workers 4 --users 20

Real: HTTP API, uploads, ffmpeg, Postgres queue, grounding validation, indexing, search, access control.
NOT included: provider time (speech-to-text, LLM), real embeddings, and network. So this measures our overhead and
reliability, not the end-to-end processing time judges will see; bench/run_bench.py measures that.
"""
import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def env(tmp: str) -> str:
    import pgserver
    pg = pgserver.get_server(f"{tmp}/pg", cleanup_mode="stop")
    os.environ.update({
        "ENV_FILE": os.devnull,  # never read the real .env
        "DATABASE_URL": pg.get_uri().replace("postgresql://", "postgresql+psycopg://"),
        "STT_PROVIDER": "fake", "EMBED_MODEL": "fake", "LLM_EXTRACT": "fake:fake", "LLM_ESCALATE": "fake:fake",
        "LLM_QA": "fake:fake", "DEV_LOGIN": "true", "STORAGE_DIR": f"{tmp}/audio", "SMTP_HOST": "",
        "SECRET_KEY": "load-test-only-secret-key-load-test-only"})
    return pg


def serve(role: str):
    """Child process: the real API or worker with fake providers."""
    from app import ai, stt, worker
    ref = json.loads((ROOT / "bench/samples/release_review.ref.json").read_text())
    stt.fake_segments = ref["segments"]
    ai.fake_responder = lambda s, u, sc: {
        "title": "Load test", "language": "en", "summary": "The payment screen crashes on older phones.",
        "key_points": [], "open_questions": [], "speaker_names": [],
        "decisions": [{"text": "Move the release to the 27th", "refs": [6]}],
        "action_items": []}
    if role == "worker":
        return worker.main()
    import uvicorn
    from app.main import app
    uvicorn.run(app, host="127.0.0.1", port=8123, log_level="error")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--meetings", type=int, default=50)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--serve")
    a = ap.parse_args()
    if a.serve:
        return serve(a.serve)
    import httpx
    with tempfile.TemporaryDirectory(prefix="esn-load-") as tmp:
        pg = env(tmp)
        procs = [subprocess.Popen([sys.executable, __file__, "--serve", r]) for r in ["api"] + ["worker"] * a.workers]
        try:
            base = "http://127.0.0.1:8123"
            for _ in range(100):
                try:
                    httpx.get(f"{base}/healthz").raise_for_status()
                    break
                except httpx.HTTPError:
                    time.sleep(0.2)
            users = []
            for i in range(a.users):
                c = httpx.Client(base_url=base, headers={"x-requested-with": "esn"}, timeout=60)
                c.post("/auth/dev-login", json={"email": f"u{i}@load.test"}).raise_for_status()
                users.append(c)
            wav = (ROOT / "bench/samples/release_review.wav").read_bytes()

            def upload(i):
                # trailing bytes make every file unique, so the duplicate-recording shortcut does not flatter the result
                data, key, c = wav + i.to_bytes(4, "little"), uuid.uuid4().hex, users[i % a.users]
                for at in range(0, len(data), 4 << 20):
                    c.put(f"/api/uploads/{key}?at={at}", content=data[at:at + (4 << 20)]).raise_for_status()
                c.post("/api/meetings", json={"upload": key, "filename": "m.wav", "size": len(data), "title": f"Load {i}",
                                              "consent": True}).raise_for_status()
            t0 = time.monotonic()
            with ThreadPoolExecutor(a.users) as pool:
                list(pool.map(upload, range(a.meetings)))

                # Browse while the queue is busy.
                def browse(i):
                    c, path = users[i % a.users], ("/api/meetings", "/api/search?q=payment", "/api/action-items")[i % 3]
                    t = time.monotonic()
                    ok = c.get(path).status_code == 200
                    return (time.monotonic() - t) * 1000, ok
                hits = []
                while True:
                    hits += pool.map(browse, range(a.users * 3))
                    states = [m["status"] for c in users for m in c.get("/api/meetings", params={"limit": 200}).json()]
                    if len(states) == a.meetings and all(s in ("ready", "failed") for s in states):
                        break
                    if time.monotonic() - t0 > 600:
                        break
                    time.sleep(0.2)
            took = time.monotonic() - t0
            lat = sorted(x for x, _ in hits)
            out = {"date": date.today().isoformat(), "machine": f"{platform.machine()} {os.cpu_count()} cores",
                   "providers": "fake (no STT, LLM or embedding time included)", "meetings": a.meetings,
                   "workers": a.workers, "concurrent_users": a.users, "processed_ok": states.count("ready"),
                   "failed": states.count("failed"), "seconds": round(took, 1),
                   "meetings_per_minute": round(a.meetings / took * 60), "api_requests": len(hits),
                   "api_errors": sum(not ok for _, ok in hits), "api_p50_ms": round(statistics.median(lat)),
                   "api_p95_ms": round(lat[int(len(lat) * .95) - 1])}
            print(json.dumps(out, indent=2))
            dest = ROOT / "bench/results"
            dest.mkdir(exist_ok=True)
            (dest / f"load-{a.meetings}x{a.workers}.json").write_text(json.dumps(out, indent=2) + "\n")
        finally:
            for p in procs:
                p.terminate()
            for p in procs:
                p.wait(10)
            pg.cleanup()


if __name__ == "__main__":
    main()
