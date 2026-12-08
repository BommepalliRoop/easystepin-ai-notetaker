"""Generate a synthetic 3-speaker meeting (macOS `say` voices) with an exact reference transcript,
reference action items and decisions. Usage: python bench/make_sample.py [out_dir]

Synthetic speech is cleaner than real meetings, so it is a plumbing/regression case, not an accuracy
claim. Real accuracy numbers must come from real recordings (e.g. the AMI meeting corpus).
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

VOICES = {"S1": "Aman", "S2": "Flo (English (US))", "S3": "Daniel (English (UK))"}
NAMES = {"S1": "Aman", "S2": "Flo", "S3": "Daniel"}
SCRIPT = [
    ("S1", "Good morning everyone, I'm Aman. Let's do a quick review of the mobile app release.", 0.6),
    ("S2", "Hi, Flo here. The new onboarding flow is done, but the payment screen still crashes on older Android phones.", 0.6),
    ("S3", "This is Daniel. I looked at the crash yesterday. It's a memory issue in the image cache.", 0.6),
    ("S1", "Okay. Daniel, can you fix the crash before Thursday?", 0.5),
    ("S3", "Yes, I'll fix the payment screen crash by Thursday.", 0.7),
    ("S2", "Should we still release on the 20th, or wait a week?", 0.6),
    ("S1", "Let's decide now. We will move the release to the 27th of December, so QA gets a full week.", 0.6),
    ("S2", "Agreed. I'll update the release notes and inform the support team tomorrow.", 4.0),
    ("S3", "One more thing. We still don't know if the marketing team needs new screenshots.", 0.6),
    ("S1", "Good point. I'll check with marketing and share an answer by Monday. Thanks everyone.", 0.0),
]
REFERENCE = {
    "date": "2026-12-08T10:00:00+05:30",
    "title": "Mobile app release review",
    "participants": [{"name": "Aman", "email": "aman@example.com"}, {"name": "Flo", "email": "flo@example.com"},
                     {"name": "Daniel", "email": "daniel@example.com"}],
    "action_items": [
        {"task": "Fix the payment screen crash on older Android phones", "owner": "Daniel", "due": "2026-12-10"},
        {"task": "Update the release notes and inform the support team", "owner": "Flo", "due": "2026-12-09"},
        {"task": "Check with marketing whether new screenshots are needed and share an answer", "owner": "Aman",
         "due": "2026-12-14"},
    ],
    "decisions": ["Move the release to the 27th of December so QA gets a full week"],
}


def dur(p) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                 str(p)], capture_output=True, text=True, check=True).stdout)


def main(out_dir="bench/samples"):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp())
    parts, segs, t = [], [], 0.0
    for i, (spk, text, gap) in enumerate(SCRIPT):
        aiff = tmp / f"{i}.aiff"
        subprocess.run(["say", "-v", VOICES[spk], "-o", str(aiff), text], check=True)
        wav = tmp / f"{i}.wav"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(aiff), "-ar", "16000", "-ac", "1", str(wav)],
                       check=True)
        d = dur(wav)
        segs.append({"speaker": spk, "start": round(t, 3), "end": round(t + d, 3), "text": text})
        parts.append(wav)
        t += d
        if gap:
            sil = tmp / f"{i}_gap.wav"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            f"anullsrc=r=16000:cl=mono:d={gap}", str(sil)], check=True)
            parts.append(sil)
            t += gap
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in parts))
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c:a", "pcm_s16le", str(out / "release_review.wav")], check=True)
    ref = REFERENCE | {"speaker_names": NAMES, "segments": segs}
    (out / "release_review.ref.json").write_text(json.dumps(ref, indent=2))
    print(f"wrote {out / 'release_review.wav'} ({t:.1f}s) and reference")


if __name__ == "__main__":
    main(*sys.argv[1:])
