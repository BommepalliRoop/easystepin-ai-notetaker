"""Benchmark harness: accuracy + tokens + cost per meeting, optimised pipeline vs a naive baseline.

    python bench/run_bench.py --cases bench/samples [--baseline] [--out bench/results]

Case layout: <name>.<wav|mp3|m4a|mp4|ogg> + <name>.ref.json with
    {"date", "title", "participants":[{name,email}], "segments":[{speaker,start,end,text}],
     "speaker_names":{"S1":"Aman"}, "action_items":[{task,owner,due}], "decisions":[str],
     "same_words":{"ऑफिस":"office"},   (optional: one word, two scripts; applied to every provider)
     "terms":["EasyStepIn"]}           (optional: company terms, as an admin would enter them)

Uses the providers configured in the environment (.env). With STT_PROVIDER=fake the reference transcript is
fed in (WER is then not measured) - useful to test the harness and the LLM stage in isolation.
All numbers in the report are measured from the ai_usage table, except where marked "computed".
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".mp4", ".ogg", ".webm", ".flac"}


# ------------------------------------------------------------------ metrics

def norm_words(t: str) -> list[str]:
    from app.text import words
    return words(re.sub(r"(?<=\w)['\u2019](?=\w)", "", t))  # "don't" stays one word


def wer(ref: str, hyp: str, same: dict | None = None) -> float:
    """`same` lists words the reference writes in one script and a provider may write in another: both are right."""
    same = {k.lower(): v.lower() for k, v in (same or {}).items()}
    r, h = ([same.get(w, w) for w in norm_words(t)] for t in (ref, hyp))
    prev = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        cur = [i] + [0] * len(h)
        for j, hw in enumerate(h, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rw != hw))
        prev = cur
    return prev[-1] / max(1, len(r))


def speaker_accuracy(ref_segs, hyp_segs, step=0.25) -> float:
    """Time-weighted share of reference speech attributed to the right speaker, after mapping each
    hypothesis label to the reference speaker it overlaps most (one-to-one, greedy)."""
    def at(segs, t):
        return next((s["speaker"] for s in segs if s["start"] <= t < s["end"]), None)
    pairs = {}
    samples = 0
    for s in ref_segs:
        t = s["start"]
        while t < s["end"]:
            samples += 1
            h = at(hyp_segs, t)
            if h:
                pairs[(h, s["speaker"])] = pairs.get((h, s["speaker"]), 0) + 1
            t += step
    mapping, used_h, used_r = {}, set(), set()
    for (h, r), n in sorted(pairs.items(), key=lambda kv: -kv[1]):
        if h not in used_h and r not in used_r:
            mapping[h] = r
            used_h.add(h), used_r.add(r)
    correct = sum(n for (h, r), n in pairs.items() if mapping.get(h) == r)
    return correct / max(1, samples)


def token_f1(a: str, b: str) -> float:
    x, y = set(norm_words(a)), set(norm_words(b))
    if not x or not y:
        return 0.0
    common = len(x & y)
    if not common:
        return 0.0
    p, r = common / len(x), common / len(y)
    return 2 * p * r / (p + r)


def match(preds: list[str], refs: list[str], thr=0.45) -> tuple[list[tuple[int, int]], dict]:
    cands = sorted(((token_f1(p, r), i, j) for i, p in enumerate(preds) for j, r in enumerate(refs)), reverse=True)
    pairs, ui, uj = [], set(), set()
    for f, i, j in cands:
        if f >= thr and i not in ui and j not in uj:
            pairs.append((i, j))
            ui.add(i), uj.add(j)
    tp = len(pairs)
    p = tp / len(preds) if preds else (1.0 if not refs else 0.0)
    r = tp / len(refs) if refs else 1.0
    return pairs, {"precision": round(p, 3), "recall": round(r, 3),
                   "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0, "pred": len(preds), "ref": len(refs)}


def first(n: str | None) -> str:
    return (n or "").strip().split(" ")[0].lower()


def score_notes(notes: dict, ref: dict, names: dict) -> dict:
    ai_pred = [a["task"] for a in notes.get("action_items", [])]
    pairs, ai = match(ai_pred, [a["task"] for a in ref["action_items"]])
    owners = [first(names.get(notes["action_items"][i].get("owner"), notes["action_items"][i].get("owner")))
              == first(ref["action_items"][j]["owner"]) for i, j in pairs]
    dues = [(notes["action_items"][i].get("due") or None) == ref["action_items"][j].get("due") for i, j in pairs]
    _, dec = match([d["text"] if isinstance(d, dict) else d for d in notes.get("decisions", [])], ref["decisions"])
    return {"action_items": ai, "owner_accuracy": round(sum(owners) / len(owners), 3) if owners else None,
            "due_accuracy": round(sum(dues) / len(dues), 3) if dues else None, "decisions": dec}


def add_noise(src: Path, dest: Path, snr_db: float):
    """Pink noise (an office, a fan, a road) mixed in this many dB below the recording's own level."""
    from app import stt
    _, level = stt.measure(src)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-filter_complex",
                    f"anoisesrc=color=pink:seed=1:amplitude=0.5:r=48000,volume={level - snr_db + 20.2}dB[n];"  # -20.2 dB as made
                    "[0:a][n]amix=inputs=2:duration=first:normalize=0",
                    "-ac", "1", "-ar", "16000", str(dest)], check=True)


# ------------------------------------------------------------------ naive baseline (for before/after)

BASE_SYS = "You are a helpful assistant that analyses meeting transcripts."
BASE_TASKS = {
    "summary": ("Write a summary of this meeting.", {"type": "object", "properties": {"summary": {"type": "string"}},
                                                    "required": ["summary"], "additionalProperties": False}),
    "key_points": ("List the key discussion points.", {"type": "object", "properties": {
        "key_points": {"type": "array", "items": {"type": "string"}}}, "required": ["key_points"],
        "additionalProperties": False}),
    "action_items": ("List all action items with owner name and due date (YYYY-MM-DD or null).", {
        "type": "object", "properties": {"action_items": {"type": "array", "items": {
            "type": "object", "properties": {"task": {"type": "string"}, "owner": {"type": "string"},
                                             "due": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
            "required": ["task", "owner", "due"], "additionalProperties": False}}},
        "required": ["action_items"], "additionalProperties": False}),
    "decisions": ("List the decisions made.", {"type": "object", "properties": {
        "decisions": {"type": "array", "items": {"type": "string"}}}, "required": ["decisions"],
        "additionalProperties": False}),
}


def run_baseline(db, ai, m, segs, model_key):
    """What a straightforward implementation does: one frontier-model call per output, full raw JSON
    transcript each time, no compaction, no prompt caching, no response cache."""
    raw = json.dumps([{"speaker": (m.speaker_map or {}).get(s.speaker, s.speaker), "start": s.start, "end": s.end,
                       "text": s.text} for s in segs], indent=2)
    out = {}
    for name, (instr, schema) in BASE_TASKS.items():
        r = ai.complete(db, f"baseline_{name}", model_key, BASE_SYS,
                        f"Meeting date: {m.started_at.date()}\nTranscript:\n{raw}\n\n{instr}", schema=schema,
                        effort="medium", meeting_id=m.id, use_cache=False, cache_prompt=False)
        out.update(r.data)
    out["decisions"] = [{"text": d} for d in out.get("decisions", [])]
    return out


def dry_responder(ref):
    def respond(system, user, schema):
        props = (schema or {}).get("properties", {})
        acts = [{"task": a["task"], "owner": a["owner"], "due": a["due"], "due_text": None, "refs": [0]}
                for a in ref["action_items"]]
        if "speaker_names" in props:
            return {"title": ref.get("title", ""), "language": "en", "summary": "Dry run.", "key_points": [],
                    "decisions": [{"text": d, "refs": [0]} for d in ref["decisions"]], "action_items": acts,
                    "open_questions": [], "speaker_names": []}
        key = next(iter(props), "summary")
        vals = {"summary": "Dry run.", "key_points": [], "decisions": ref["decisions"],
                "action_items": [{k: a[k] for k in ("task", "owner", "due")} for a in acts]}
        return {key: vals.get(key, [])}
    return respond


# ------------------------------------------------------------------ main

def usage_for(db, AIUsage, select, func, mid, like):
    row = db.execute(select(func.coalesce(func.sum(AIUsage.input_tokens), 0), func.coalesce(func.sum(AIUsage.cache_read_tokens), 0),
                            func.coalesce(func.sum(AIUsage.cache_write_tokens), 0), func.coalesce(func.sum(AIUsage.output_tokens), 0),
                            func.coalesce(func.sum(AIUsage.cost_usd), 0), func.count())
                     .where(AIUsage.meeting_id == mid, AIUsage.task.like(like))).one()
    return {"input": int(row[0]), "cache_read": int(row[1]), "cache_write": int(row[2]), "output": int(row[3]),
            "cost_usd": float(row[4]), "calls": int(row[5])}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default=str(ROOT / "bench/samples"))
    ap.add_argument("--out", default=str(ROOT / "bench/results"))
    ap.add_argument("--baseline", action="store_true", help="also run the naive baseline for before/after")
    ap.add_argument("--baseline-model", default=os.environ.get("BENCH_BASELINE_MODEL", "anthropic:claude-sonnet-5-5"))
    ap.add_argument("--noise", type=float, metavar="DB",
                    help="mix in background noise this many dB below the speech: 20 = quiet office, 10 = busy cafe, 5 = very loud")
    ap.add_argument("--dry-run", action="store_true",
                    help="offline plumbing check: fake STT + fake LLM echoing the reference (numbers are meaningless)")
    args = ap.parse_args()
    if args.dry_run:
        os.environ.update({"STT_PROVIDER": "fake", "LLM_EXTRACT": "fake:fake", "LLM_ESCALATE": "fake:fake",
                           "LLM_QA": "fake:fake", "EMBED_MODEL": "fake"})
        args.baseline_model = "fake:fake"

    tmp = Path(tempfile.mkdtemp(prefix="esn-bench-"))
    if "DATABASE_URL" not in os.environ:
        import pgserver
        srv = pgserver.get_server(str(tmp / "pg"), cleanup_mode="stop")
        os.environ["DATABASE_URL"] = srv.get_uri().replace("postgresql://", "postgresql+psycopg://")
    os.environ.setdefault("STORAGE_DIR", str(tmp / "audio"))
    os.environ.update({"DEV_LOGIN": "false", "ENV": "development", "STT_FALLBACK": "false"})  # only provider settings matter here

    from sqlalchemy import func, select
    from app import ai, worker
    from app.config import settings
    from app.models import AIUsage, Meeting, MeetingAccess, Org, Segment, SessionLocal, User, init_db
    from app.pricing import stt_cost

    s = settings()
    if s.llm_extract.startswith("fake:") and not args.dry_run:
        sys.exit("LLM_EXTRACT is fake: configure a real provider in .env to benchmark the notes stage")
    need = getattr(s, f"{s.stt_provider}_api_key", "ok")  # self-hosted Whisper needs none
    if not need and not args.dry_run:
        sys.exit(f"No key for {s.stt_provider}: set {s.stt_provider.upper()}_API_KEY in .env")
    init_db()
    db = SessionLocal()()
    org = db.scalar(select(Org).where(Org.domain == "bench.local")) or Org(name="Bench", domain="bench.local")
    org.policy = {"auto_share": "off", "processing_mode": "standard"}
    db.add(org)
    db.flush()
    user = db.scalar(select(User).where(User.email == "bench@bench.local")) or User(org_id=org.id, email="bench@bench.local", role="admin")
    db.add(user)
    db.commit()

    results = []
    for audio in sorted(p for p in Path(args.cases).iterdir() if p.suffix.lower() in AUDIO_EXT):
        ref_path = audio.with_name(audio.stem + ".ref.json")
        if not ref_path.exists():
            print(f"skip {audio.name}: no reference")
            continue
        ref = json.loads(ref_path.read_text())
        if args.dry_run:
            ai.fake_responder = dry_responder(ref)
        stem = uuid.uuid4().hex
        dest = worker.storage() / f"{stem}{audio.suffix}"
        if args.noise is None:
            shutil.copy(audio, dest)
        else:
            dest = dest.with_suffix(".wav")
            add_noise(audio, dest, args.noise)
        if s.stt_provider == "fake":
            (worker.storage() / f"{stem}.transcript.json").write_text(json.dumps(ref["segments"]))
        m = Meeting(org_id=org.id, owner_id=user.id, title=ref.get("title", audio.stem), audio_path=str(dest),
                    audio_sha256=uuid.uuid4().hex * 2,  # unique on purpose: the bench must not hit the dedupe path
                    started_at=datetime.fromisoformat(ref["date"]), participants=ref.get("participants", []),
                    consent={"method": "benchmark"},
                    # The notes' checks run when the notes are in the language heard: the made-up Telugu and Hindi
                    # meetings, with English notes, must not be heard as English, the fake speech-to-text's default.
                    language=ref.get("language") if s.stt_provider == "fake" else None)
        # a fixed notes language lets a multilingual meeting be scored against its reference
        org.policy = {**org.policy, "summary_language": ref.get("notes_language", "auto"), "terms": ref.get("terms", [])}
        db.add(m)
        db.flush()
        db.add(MeetingAccess(meeting_id=m.id, email=user.email, role="owner"))
        db.commit()
        t0 = time.monotonic()
        worker.process_meeting(db, m.id)
        elapsed = time.monotonic() - t0
        db.refresh(m)
        segs = db.scalars(select(Segment).where(Segment.meeting_id == m.id).order_by(Segment.idx)).all()
        hyp = [{"speaker": x.speaker, "start": x.start, "end": x.end} for x in segs]
        hours = (m.duration_s or 1) / 3600
        row = {
            "case": audio.name, "duration_min": round(m.duration_s / 60, 2),
            "billed_audio_min": round(m.billed_audio_s / 60, 2), "processing_s": round(elapsed, 1),
            "status": m.status, "stt_confidence": (m.notes_meta or {}).get("stt_confidence"),  # under main.UNCLEAR the page warns
            "wer": None if s.stt_provider == "fake" else round(wer(" ".join(x["text"] for x in ref["segments"]),
                                                                   " ".join(x.text for x in segs), ref.get("same_words")), 4),
            "speaker_accuracy": None if s.stt_provider == "fake" else round(speaker_accuracy(ref["segments"], hyp), 4),
            "speaker_names": m.speaker_map,
            "validation": (m.notes_meta or {}).get("validation"), "escalated": (m.notes_meta or {}).get("escalated"),
            "optimised": score_notes(m.notes or {}, ref, m.speaker_map or {}),
            "stt": usage_for(db, AIUsage, select, func, m.id, "stt"),
            "llm": usage_for(db, AIUsage, select, func, m.id, "extract%"),
        }
        row["cost_usd"] = round(row["stt"]["cost_usd"] + row["llm"]["cost_usd"], 6)
        row["cost_per_meeting_hour"] = round(row["cost_usd"] / hours, 4)
        if args.baseline:
            base_notes = run_baseline(db, ai, m, segs, args.baseline_model)
            db.commit()
            b_llm = usage_for(db, AIUsage, select, func, m.id, "baseline_%")
            u = db.scalar(select(AIUsage).where(AIUsage.meeting_id == m.id, AIUsage.task == "stt"))
            b_stt = stt_cost(f"{u.provider}:{u.model}", m.duration_s)
            row["baseline"] = {"model": args.baseline_model, "scores": score_notes(base_notes, ref, {}),
                               "llm": b_llm, "stt_cost_usd_computed_untrimmed": round(b_stt, 6),
                               "cost_usd": round(b_llm["cost_usd"] + b_stt, 6)}
            row["baseline"]["cost_per_meeting_hour"] = round(row["baseline"]["cost_usd"] / hours, 4)
            row["savings_pct"] = round(100 * (1 - row["cost_usd"] / row["baseline"]["cost_usd"]), 1) \
                if row["baseline"]["cost_usd"] else None
        results.append(row)
        print(json.dumps(row, indent=2, default=str))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    meta = {"when": stamp, "dry_run": args.dry_run, "stt_provider": s.stt_provider, "llm_extract": s.llm_extract, "llm_escalate": s.llm_escalate,
            "trim_silence": s.trim_silence, "noise_db": args.noise, "cases": results}
    (out / f"bench-{stamp}.json").write_text(json.dumps(meta, indent=2, default=str))
    (out / f"bench-{stamp}.md").write_text(report(meta))
    print(f"\nreport: {out / f'bench-{stamp}.md'}")


def report(meta) -> str:
    rows = meta["cases"]
    L = [f"# Benchmark {meta['when']}", "",
         *(["> **DRY RUN** - fake providers echo the reference; these numbers test the harness only.", ""]
           if meta.get("dry_run") else []),
         f"STT `{meta['stt_provider']}` · extraction `{meta['llm_extract']}` · escalation `{meta['llm_escalate']}` · "
         f"silence trimming {'on' if meta['trim_silence'] else 'off'}"
         + (f" · noise {meta['noise_db']:g} dB below the speech" if meta.get("noise_db") is not None else ""), "",
         "| Case | Min | WER | Speaker acc | Action F1 | Owner acc | Due acc | Decision F1 | Dropped (grounding) | "
         "LLM in / cache-read / out tok | STT $ | LLM $ | $ / meeting-hour | Time s |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        o = r["optimised"]
        L.append(f"| {r['case']} | {r['duration_min']} | {r['wer']} | {r['speaker_accuracy']} | "
                 f"{o['action_items']['f1']} | {o['owner_accuracy']} | {o['due_accuracy']} | {o['decisions']['f1']} | "
                 f"{(r['validation'] or {}).get('dropped')} | {r['llm']['input']} / {r['llm']['cache_read']} / "
                 f"{r['llm']['output']} | {r['stt']['cost_usd']:.5f} | {r['llm']['cost_usd']:.5f} | "
                 f"{r['cost_per_meeting_hour']} | {r['processing_s']} |")
    if rows and "baseline" in rows[0]:
        L += ["", "## Before / after optimisation", "",
              "| Case | Baseline model | Baseline $/h | Optimised $/h | Saving | Baseline action F1 | Optimised action F1 | "
              "Baseline decision F1 | Optimised decision F1 |", "|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            b = r["baseline"]
            L.append(f"| {r['case']} | {b['model']} | {b['cost_per_meeting_hour']} | {r['cost_per_meeting_hour']} | "
                     f"{r['savings_pct']}% | {b['scores']['action_items']['f1']} | {r['optimised']['action_items']['f1']} | "
                     f"{b['scores']['decisions']['f1']} | {r['optimised']['decisions']['f1']} |")
        L += ["", "Baseline STT cost is computed from untrimmed duration × the same per-minute price (not re-billed)."]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
