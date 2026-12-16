"""The deadlines Qwen3-8B on the development Mac gave for 8 made-up meetings (15 December, two rounds each, asked as the
app asks), through the date check of commit d8f4fca and the one in notes.validate now. `want` is the day really said.
Run from the project root: .venv/bin/python bench/results/mac/deadline_check.py"""
import json, re, subprocess, sys, types
from collections import Counter
from datetime import date
sys.path.insert(0, "backend")
from app import notes

old = types.ModuleType("app.notes_old")
old.__package__ = "app"
exec(subprocess.run(["git", "show", "d8f4fca:backend/app/notes.py"], capture_output=True, text=True, check=True).stdout,
     old.__dict__)

def checked(check, a, r):
    task = {"task": "Do it", "owner": None, "due": a["due"], "due_text": a["due_text"], "refs": a["refs"]}
    return check.validate({"action_items": [task]}, dict(enumerate(r["lines"])), set(), {}, [],
                          date.fromisoformat(r["day"]), False)[0]["action_items"][0]

replies = json.load(open("bench/results/mac/deadline_replies.json"))
for timed in (True, False):
    rows = [(r, a) for r in replies if r["time"] == timed for a in r["deadlines"]]
    print(f"{len(rows)} deadlines {'with' if timed else 'without'} a time")
    for name, get in (("as the model gave them", lambda a, r: a["due"]),
                      ("after the check in d8f4fca", lambda a, r: checked(old, a, r)["due"]),
                      ("after the check now", lambda a, r: checked(notes, a, r)["due"])):
        n = Counter("no date" if (d := get(a, r)) is None else "right" if d == a["want"] else "wrong" for r, a in rows)
        print(f"  {name:27} {n['right']:2} right, {n['no date']:2} no date, {n['wrong']:2} wrong")
    for r, a in rows:
        if (d := checked(notes, a, r)["due"]) != a["want"]:
            print(f"    {d}, want {a['want']}: {a['due_text']!r} for {r['lines'][a['refs'][0]]!r}")
    times = [(t, " ".join(r["lines"][i] for i in a["refs"])) for r, a in rows
             if (t := checked(notes, a, r)["due_time"])]
    if times:
        said = sum(set(re.findall(r"\d+", t)) <= set(re.findall(r"\d+", line)) for t, line in times)
        print(f"  {len(times)} show a time beside the date, {sum(t[0] == '“' for t, _ in times)} of them all the "
              f"words, in quotes; in {said} every number is in the line cited:", ", ".join(t for t, _ in times))
    n, changed = Counter(), Counter()
    for r, a in rows:  # the date of the words alone, given as their own line
        d = notes._fix_due(None, a["due_text"], date.fromisoformat(r["day"]), a["due_text"])
        n[r["language"]] += 1
        changed[r["language"]] += d is not None and d.isoformat() != a["want"]
    print("  the model's words name another day than was said:", ", ".join(f"{changed[k]} of {n[k]} in {k}" for k in n))
