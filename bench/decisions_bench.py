"""Does a model write down decisions nobody made, or lose real ones? The decisions rule in its old and new wording.

    python bench/decisions_bench.py ask OUT.jsonl [--arms old new] [--cases none made NAME ...] [--times 1]
    python bench/decisions_bench.py show OUT.jsonl ...

ask: sends single notes requests exactly as the app does (a long meeting part by part) and adds each raw reply to OUT;
what OUT already holds isn't asked again. The server, its extra settings and the model come from OPENAI_BASE_URL,
OPENAI_EXTRA_BODY and LLM_EXTRACT, as in the app.
show: puts the saved replies through the app's checks, then lists the real decisions lost and all else left as one.
Every meeting is made up: make_text_cases.py and bench/samples. "none" is every case where nothing is decided.
"""
import argparse
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "bench")]
os.environ.setdefault("ENV_FILE", "/dev/null")
import make_text_cases as made  # noqa: E402
from app import ai, notes  # noqa: E402

OLD = """\
  option that was merely discussed is NOT a decision. Report where things stood at the END of the meeting: when a
  decision, date, owner or number is corrected or withdrawn later, give only the final version and cite the correction.
"""
NEW = """\
  option that was merely discussed is NOT a decision, and neither is a report of how work is going ("the warehouse
  ships on time"). Many meetings, and many parts of a long one, decide nothing: then return an empty list. Report where
  things stood at the END of the meeting: when a decision, date, owner or number is corrected or withdrawn later, give
  only the final version and cite the correction.
"""
# a real decision -> words that any wording of it has
WORDS = {"move the quarterly review to the fourteenth of January": "quarterly review",
         "keep the current pricing for existing customers": "pricing",
         "use the new design for the mobile app": "design",
         "stop the weekly status email and use the dashboard instead": "status email",
         "New prices take effect from the 1st of January": "price|pricing",
         "Do not take a stall at the trade fair this year": "fair|stall",
         "Launch the website on the 22nd of December": "22|twenty.second",
         "Move the release to next Tuesday so testing gets time": "tuesday",
         "Hold the customer day at the hotel": "hotel",
         "Do not record the talks this year": "record",
         "Keep the office closed on Monday": "clos",
         "Keep the phone line on for emergencies": "phone",
         "Move to the new office on the 1st of January": "january|1st",
         "Buy a single sign on product instead of building one": "buy|purchas",
         "Launch the customer portal on the 22nd of January instead of the 15th": "22|twenty.second",
         "Move the release to the 27th of December so QA gets a full week": "27|twenty.seventh"}
DECISIONS = r'"decisions":.*?(?="action_items")'  # in a reply, for the log
WHEN = datetime.fromisoformat(f"{made.DAY}T10:00:00+05:30")


def system(arm: str) -> str:
    now = OLD if OLD in notes.SYSTEM else NEW
    assert now in notes.SYSTEM, "the decisions rule in notes.SYSTEM is neither wording"
    return notes.SYSTEM.replace(now, {"old": OLD, "new": NEW}[arm])


def add(cases: dict, name: str, title, people: dict, segs, when: datetime, decisions, spoken: str, out_lang: str):
    """One case per request the app would make for this meeting."""
    rows = [(i, t.speaker, t.start, t.text) for i, t in enumerate(notes.merge_turns(segs))]
    listed = [{"name": n, "email": f"{n.lower()}@example.com"} for n in people.values()]
    head, lines = notes.header(title, when, listed, out_lang), notes.compact(rows, {}).split("\n")
    parts, cur = [], []
    for ln in lines:  # split as notes.extract does, at the Kaggle runs' MAP_REDUCE_THRESHOLD_TOKENS=8192
        cur.append(ln)
        if notes.est_tokens("\n".join(cur)) > 4096:
            parts, cur = [*parts, cur], []
    parts = [lines] if notes.est_tokens("\n".join(lines)) <= 8192 else parts + [cur] * bool(cur)
    for n, part in enumerate(parts, 1):
        split, text = len(parts) > 1, "\n".join(part)
        cases[f"{name} part {n}" if split else name] = SimpleNamespace(
            user=head + f"(PART {n} OF {len(parts)})\n" * split + text, people=listed, day=when.date(),
            text={i: t for i, _, _, t in rows}, who={i: s for i, s, _, _ in rows},
            part={int(ln.split("|", 1)[0]) for ln in part} if split else None,
            same=out_lang in ("auto", spoken), real=[d for d in decisions if not split or d in text])


def build() -> dict:
    cases = {}
    for minutes in made.SIZE:
        title, people, lines, _, decisions = made.long_meeting(minutes)
        add(cases, f"{minutes} min", title, people, said(lines, 5), WHEN, [d[0].lower() + d[1:] for d in decisions],
            "en", "en")
    for name, spoken, (title, people, lines, _, decisions) in (
            ("telugu", "te", made.TELUGU), ("hindi", "hi", made.HINDI), ("telugu english", "te", made.TENGLISH),
            ("check-in", "en", made.CHECK_IN), ("ideas", "en", made.IDEAS), ("hindi status", "hi", made.HINDI_STATUS),
            ("quiet", "en", made.QUIET), ("hindi quiet", "hi", made.HINDI_QUIET)):
        add(cases, name, title, people, said(lines, 6), WHEN, decisions, spoken, "en")
    for path in sorted((ROOT / "bench/samples").glob("*.ref.json")):
        ref = json.loads(path.read_text())
        add(cases, path.name.split(".")[0].replace("_", " "), ref["title"],
            {p["name"]: p["name"] for p in ref["participants"]}, [notes.Seg(**s) for s in ref["segments"]],
            datetime.fromisoformat(ref["date"]), ref["decisions"], "en", ref.get("notes_language", "auto"))
    return cases


def said(lines, every: float) -> list:
    return [notes.Seg(s, round(i * every, 1), round((i + 1) * every - 0.5, 1), t) for i, (s, t) in enumerate(lines)]


def read(path) -> list[dict]:
    return [json.loads(ln) for ln in Path(path).read_text().splitlines()] if Path(path).exists() else []


def ask(out: str, arms: list[str], names: list[str], times: int):
    import openai
    cases, model = build(), os.environ["LLM_EXTRACT"].split(":", 1)[1]
    kind = {"none": [c for c in cases if not cases[c].real], "made": [c for c in cases if cases[c].real]}
    client = openai.OpenAI(base_url=os.environ["OPENAI_BASE_URL"], api_key="ollama", timeout=900, max_retries=0)
    have = Counter((r["case"], r["arm"]) for r in read(out))
    for name, arm in [(n, arm) for pick in names for n in kind.get(pick, [pick]) for arm in arms]:
        for _ in range(times - have[name, arm]):  # the same request again: the server has already read it
            t = time.time()
            try:
                text, used = ai._call_openai(client, "own", model, system(arm), cases[name].user, notes.SCHEMA, 8000)
            except ai.LLMError as e:
                print(f"{name} {arm}: {e}", flush=True)
                continue
            row = {"case": name, "arm": arm, "model": model, "seconds": round(time.time() - t),
                   "tokens": [used["input_tokens"] + used["cache_read"], used["output_tokens"]], "reply": text}
            with open(out, "a") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            wrote = "".join(re.findall(DECISIONS, text, re.S))
            print(f"{name:20} {arm} {row['seconds']:4} s {row['tokens']}  {wrote}", flush=True)
    print("done", flush=True)


def checked(c, reply: str) -> tuple[int, list[dict]]:
    """How many decisions the model wrote, and those left after the app's checks."""
    raw = ai.conform(json.loads(reply), notes.SCHEMA)
    wrote = len(raw["decisions"])
    if c.part:
        raw = notes._own_refs(raw, {i: c.text[i] for i in c.part})
    return wrote, notes.validate(raw, c.text, set(c.who.values()), {}, c.people, c.day, c.same, c.who)[0]["decisions"]


def show(paths: list[str]):
    cases, total, lines = build(), defaultdict(Counter), []
    for r in (r for p in paths for r in read(p)):
        c = cases[r["case"]]
        wrote, left = checked(c, r["reply"])
        lost = [d for d in c.real if not any(re.search(WORDS[d], x["text"], re.I) for x in left)]
        other = [x for x in left if not any(re.search(WORDS[d], x["text"], re.I) for d in c.real)]
        n = total["made" if c.real else "none", r["arm"]]
        n.update(replies=1, wrote=wrote > 0, real=len(c.real), lost=len(lost), other=len(other), with_other=bool(other))
        lines += [f"  {r['arm']} | {r['case']} | LOST: {d}" for d in lost]
        lines += [f"  {r['arm']} | {r['case']} | {x['text']} {x['refs']}" for x in other]
    for (kind, arm), n in sorted(total.items(), reverse=True):
        if kind == "none":
            print(f"nothing decided, {arm}: {n['replies']} replies. {n['wrote']} wrote a decision down; after the "
                  f"app's checks {n['with_other']} still show one ({n['other']} in all)")
        else:
            print(f"decisions made, {arm}: {n['replies']} replies. {n['real'] - n['lost']} of {n['real']} real ones "
                  f"kept, {n['other']} others shown")
    print("\nReal decisions lost, and all else left as a decision:", *(sorted(lines) or ["  none"]), sep="\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["ask", "show"])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--arms", nargs="+", default=["old", "new"], choices=["old", "new"])
    ap.add_argument("--cases", nargs="+", default=["none", "made"])
    ap.add_argument("--times", type=int, default=1)
    a = ap.parse_args()
    ask(a.files[0], a.arms, a.cases, a.times) if a.what == "ask" else show(a.files)
