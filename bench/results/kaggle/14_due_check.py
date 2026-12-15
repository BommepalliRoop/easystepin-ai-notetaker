"""Qwen3-32B's own task dates from runs 08, 09 and 13, through the old date check (b7872ad) and notes.validate as it is
now, scored against the answer keys. Run from the project root: .venv/bin/python bench/results/kaggle/14_due_check.py"""
import json, re, subprocess, sys
from datetime import date, timedelta
sys.path[:0] = ["backend", "bench"]
from app import notes as N
import make_text_cases as M

old_src = subprocess.run(["git", "show", "b7872ad:backend/app/notes.py"], capture_output=True, text=True, check=True).stdout
old_ns = {"re": re, "date": date, "timedelta": timedelta, "_DAYS": N._DAYS}
exec(re.search(r"def _fix_weekday.*?\n    return None\n", old_src, re.S).group(0), old_ns)
DAY = M.DAY

def checked(fix, due, said):  # as validate did then
    try:
        d = date.fromisoformat(due)
    except (TypeError, ValueError):
        return None
    if not DAY - timedelta(days=1) <= d <= DAY + timedelta(days=400):
        return None
    f = fix(d, said, DAY)
    return f.isoformat() if f else None

def now(due, said):
    task = {"task": "Do it", "owner": None, "due": due, "due_text": said, "refs": [0]}
    return N.validate({"action_items": [task]}, {0: "ok"}, set(), {}, [], DAY, False)[0]["action_items"][0]["due"]

lang = M.TELUGU[3] + M.HINDI[3] + M.TENGLISH[3]
keys = {**{m: lang for m in (9, 10, 11)}, **{m: M.long_meeting(n)[3] for m, n in zip((12, 13, 14, 15), (5, 30, 60, 180))},
        **{m: M.long_meeting(n)[3] for m, n in zip((1, 2, 3, 4), (5, 30, 60, 180))}}
r09 = [(c["meeting_id"], t, d, s) for c in json.load(open("bench/results/kaggle/08_09_model_replies_extract.json"))["calls"]
       for _, t, d, s in c["actions"]]
r13 = [(r["meeting_id"], a["task"], a.get("due"), a.get("due_text"))
       for r in json.load(open("bench/results/kaggle/13_model_replies_cache.json"))["replies"] for a in r["reply"]["action_items"]]
for run, rows in (("08-09", r09), ("13", r13)):
    score = {"qwen": 0, "old": 0, "new": 0, "n": 0}
    for m, task, due, said in rows:
        best = max(keys[m], key=lambda k: N.support(k[0], task))
        if N.support(best[0], task) < 0.5:
            continue  # not a task in the key (the dashboard line)
        want = M.due(best[2])
        got = {"qwen": due, "old": checked(old_ns["_fix_weekday"], due, said), "new": now(due, said)}
        score["n"] += 1
        for k, v in got.items():
            score[k] += v == want
        if got["new"] != want or got["old"] != want:
            print(f"  run {run} meeting {m}: {task[:34]:34} said {said!r:16} want {want}  qwen {due}  old {got['old']}  new {got['new']}")
    print(f"run {run}: {score['n']} dated tasks; right as Qwen gave them {score['qwen']}, after the old check {score['old']}, "
          f"after the new {score['new']}")
