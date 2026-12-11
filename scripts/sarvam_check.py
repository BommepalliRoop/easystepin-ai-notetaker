"""One real call to Sarvam speech-to-text, through the same code the app uses. Costs about Rs 1 per 90 seconds of audio.

    .venv/bin/python scripts/sarvam_check.py            # the made-up Hindi-English sample
    .venv/bin/python scripts/sarvam_check.py call.mp3   # your own file
"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("ENV_FILE", str(ROOT / ".env"))
os.environ.update({"ENV": "development", "DEV_LOGIN": "false"})  # only the speech settings matter here
sys.path.insert(0, str(ROOT / "backend"))
from app import stt  # noqa: E402
from app.config import settings  # noqa: E402
from app.pricing import INR_PER_USD, stt_cost  # noqa: E402

if not settings().sarvam_api_key:
    sys.exit("No Sarvam key yet: put it after SARVAM_API_KEY= in .env, then run this again.")
src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "bench/samples/office_move_hinglish.wav"
with tempfile.TemporaryDirectory() as tmp:
    audio, seconds, _, _ = stt.prepare(src, tmp)
    print(f"Sending {src.name} ({seconds:.0f} s) to Sarvam. The first check is after 15 seconds.")
    t0 = time.monotonic()
    try:
        out = stt.transcribe(audio, provider="sarvam")  # naming the provider turns the fallback off
    except stt.STTError as e:
        sys.exit(f"Sarvam did not work: {e}")
for s in out.segments:
    print(f"{s.start:6.1f}s  {s.speaker}  {s.text}")
cost = stt_cost(out.provider_model, seconds)
print(f"\nLanguage {out.language}, {len({s.speaker for s in out.segments})} speakers, {time.monotonic() - t0:.0f} s, "
      f"about Rs {cost * INR_PER_USD:.2f} before GST")
