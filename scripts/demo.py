"""Offline demo: embedded Postgres + API + worker in one process, no API keys, no Docker.

    .venv/bin/python scripts/demo.py        # then open http://localhost:8000 and sign in as aman@example.com

STT and the LLM are replaced by canned responses for the bundled sample meeting (bench/samples), so the real
pipeline (silence trim, merge, compaction, grounding validation, indexing, search, ACLs) runs end to end.
Numbers on the admin page are therefore NOT real costs. Use real keys in .env for that.
"""
import json
import os
import re
import shutil
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path.home() / ".cache/easystepin-notes-demo"  # not in the project: Postgres can't start from a path with a space
sys.path.insert(0, str(ROOT / "backend"))

import pgserver  # noqa: E402

DATA.mkdir(parents=True, exist_ok=True)
pg = pgserver.get_server(str(DATA / "pg"), cleanup_mode="stop")
os.environ.update({
    "ENV_FILE": os.devnull,  # never read the real .env: no real keys, accounts or mail
    "DATABASE_URL": pg.get_uri().replace("postgresql://", "postgresql+psycopg://"),
    "STT_PROVIDER": "fake", "EMBED_MODEL": "fake", "LLM_EXTRACT": "fake:fake", "LLM_ESCALATE": "fake:fake",
    "LLM_QA": "fake:fake", "DEV_LOGIN": "true", "STORAGE_DIR": str(DATA / "audio"), "SMTP_HOST": "",
    "SECRET_KEY": "demo-only-secret-key-demo-only-secret", "BOOTSTRAP_ADMINS": "aman@example.com",
})

import uvicorn  # noqa: E402

from app import ai, stt, worker  # noqa: E402
from app.main import app  # noqa: E402

REF = json.loads((ROOT / "bench/samples/release_review.ref.json").read_text())
stt.fake_segments = REF["segments"]  # any upload "transcribes" to the sample meeting

NOTES = {
    "title": "Mobile app release review", "language": "en",
    "summary": "The team reviewed the mobile app release. Onboarding is finished, but the payment screen crashes on "
               "older Android phones because of a memory issue in the image cache. The release moves from the 20th "
               "to the 27th of December so QA gets a full week.",
    "key_points": [{"text": "The new onboarding flow is complete.", "refs": [1]},
                   {"text": "The payment screen crash is caused by a memory issue in the image cache.", "refs": [2]}],
    "decisions": [{"text": "Move the release to 27 December so QA gets a full week.", "refs": [6]}],
    "action_items": [
        {"task": "Fix the payment screen crash on older Android phones", "owner": "S3", "due": "2026-12-10",
         "due_text": "by Thursday", "refs": [3, 4]},
        {"task": "Update the release notes and inform the support team", "owner": "S2", "due": "2026-12-09",
         "due_text": "tomorrow", "refs": [7]},
        {"task": "Check with marketing whether new screenshots are needed and share an answer", "owner": "S1",
         "due": "2026-12-14", "due_text": "by Monday", "refs": [8, 9]},
        # Deliberately unsupported: grounding validation should drop it (shows the "removed" note in the UI).
        {"task": "Book the launch party venue", "owner": "S2", "due": None, "due_text": None, "refs": [42]},
    ],
    "open_questions": [{"text": "Does marketing need new screenshots for the store listing?", "refs": [8]}],
    "speaker_names": [{"tag": "S1", "name": "Aman", "evidence_ref": 0}, {"tag": "S2", "name": "Flo", "evidence_ref": 1},
                      {"tag": "S3", "name": "Daniel", "evidence_ref": 2}],
}


def respond(system, user, schema):
    props = (schema or {}).get("properties", {})
    if "speaker_names" in props:
        return NOTES
    if "citations" in props:  # Q&A: one canned answer, citing the first source that mentions the new date
        key = re.search(r"\[(m\d+:\d+)\][^\[]*27th", user + system)
        if not key or not re.search(r"release|date|20th|27th", user[user.rindex("QUESTION:"):], re.I):
            return {"answer": "This offline demo has one prepared answer. Upload the sample, then ask about the release date.", "citations": []}
        return {"answer": f"The release moved from the 20th to the 27th of December so QA gets a full week [{key[1]}].",
                "citations": [key[1]]}
    return json.loads(user[user.index("{"):])  # translate: echo the notes unchanged


ai.fake_responder = respond


def run_worker():
    worker.main()


if __name__ == "__main__":
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg is required: brew install ffmpeg")
    (ROOT / "web/dist").exists() or print("web/dist missing: run `npm --prefix web ci && npm --prefix web run build`")
    threading.Thread(target=run_worker, daemon=True).start()
    print("\nEasyStepIn Notes demo: http://localhost:8000  (sign in as aman@example.com, upload any audio file;"
          f" the sample is at {ROOT / 'bench/samples/release_review.wav'})\n")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
