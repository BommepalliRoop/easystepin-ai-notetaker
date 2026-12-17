"""Local run with the real .env (Microsoft sign-in etc.): embedded Postgres + API + worker, no Docker.

    .venv/Scripts/python.exe scripts/run_local.py     # then open http://localhost:8000

Unlike demo.py this reads .env, so sign-in, STT and LLM use the real settings there. Data is kept in
~/.cache/easystepin-notes-local. Local helper only: not part of the app.
"""
import os
import shutil
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path.home() / ".cache/easystepin-notes-local"
sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT)  # so ".env" is found

import pgserver  # noqa: E402

DATA.mkdir(parents=True, exist_ok=True)
pg = pgserver.get_server(str(DATA / "pg"), cleanup_mode="stop")
os.environ["DATABASE_URL"] = pg.get_uri().replace("postgresql://", "postgresql+psycopg://")
os.environ["STORAGE_DIR"] = str(DATA / "audio")

import uvicorn  # noqa: E402

from app import worker  # noqa: E402
from app.main import app  # noqa: E402

if __name__ == "__main__":
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg is required")
    threading.Thread(target=worker.main, daemon=True).start()
    print("\nEasyStepIn Notes: http://localhost:8000\n")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
