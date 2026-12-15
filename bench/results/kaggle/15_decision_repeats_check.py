"""The saved notes of runs 07, 08, 09 and 13 through validate's last steps, which drop a decision that repeats a task
(run 15) or states a deadline (run 16), and a key point that repeats a task (15 December). Each decision is matched to
the answer key. Run from the project root:
.venv/bin/python bench/results/kaggle/15_decision_repeats_check.py"""
import json, sys
from datetime import date
sys.path[:0] = ["backend", "bench"]
from app import notes as N
import make_text_cases as M

K = "bench/results/kaggle/"
samples = {"Mobile app release review": "release_review", "Customer portal planning": "portal_planning",
           "New office move": "office_move_hinglish"}
lang = {c[0]: c for c in (M.TELUGU, M.HINDI, M.TENGLISH)}
long_key = lambda t: M.long_meeting(int(t.split(",")[1].split()[0]))[4]
meetings = [("07", m["title"], m["notes_saved"], json.load(open(f"bench/samples/{samples[m['title']]}.ref.json"))["decisions"])
            for m in json.load(open(K + "07_app_bench_notes.json"))]
meetings += [("08", m["title"], m["notes_saved"], lang[m["title"]][4]) for m in json.load(open(K + "08_languages_notes.json"))]
meetings += [("09", m["title"], m["notes_saved"], long_key(m["title"])) for m in json.load(open(K + "09_long_meetings_notes.json"))]
meetings += [("13", t, n, long_key(t)) for _, t, n, _, _ in json.load(open(K + "13_long_meetings_fixed_live_notes.json"))]

total = {"before": 0, "after": 0, "dropped": 0, "dropped_real": 0, "repeats": 0, "deadlines": 0}
points = []
for run, title, saved, key in meetings:
    seg = {r: "" for k in N.LIST_KEYS for it in saved[k] for r in it["refs"]}  # every cited line exists
    out, rep = N.validate(saved, seg, set(), {}, [], date(2026, 12, 9), False)
    gone = [d["text"] for d in saved["decisions"] if d["text"] not in {x["text"] for x in out["decisions"]}]
    points += [k["text"] for k in saved["key_points"] if k["text"] not in {x["text"] for x in out["key_points"]}]
    real = [g for g in gone if max(max(N.support(k, g), N.support(g, k)) for k in key) >= 0.5]
    total["before"] += len(saved["decisions"]); total["after"] += len(out["decisions"])
    total["dropped"] += len(gone); total["dropped_real"] += len(real)
    total["repeats"] += rep["repeats"]; total["deadlines"] += rep["deadlines"]
    print(f"run {run} {title[:28]:28} decisions {len(saved['decisions']):2} -> {len(out['decisions']):2}, key {len(key)}"
          + "".join(f"\n    dropped: {g[:80]}" + (" (IN THE KEY)" if g in real else "") for g in gone))
print(f"all: {total['before']} decisions -> {total['after']}; {total['dropped']} dropped ({total['repeats']} repeats, "
      f"{total['deadlines']} deadlines), {total['dropped_real']} of them in the key")
print(f"all: {sum(len(n['key_points']) for _, _, n, _ in meetings)} key points, {len(points)} dropped as repeats:",
      *points, sep="\n    ")
