"""Apply notes._own_refs to the tasks Qwen cited wrongly in run 09 (lines as read from the Kaggle cache).
Run from the project root: .venv/bin/python bench/results/kaggle/12_wrong_refs_check.py"""
import sys
from datetime import date
sys.path[:0] = ["backend", "bench"]
from app import notes as N
import make_text_cases as M

def meeting(minutes):
    _, people, lines, *_ = M.long_meeting(minutes)
    from app.stt import Seg  # as the worker does: back-to-back lines of one speaker become one, then numbered
    segs = N.merge_turns([Seg(s, i * 5.0, (i + 1) * 5.0 - 0.5, t) for i, (s, t) in enumerate(lines)])
    rows = [(i, g.speaker, g.start, g.text) for i, g in enumerate(segs)]
    body, parts, cur = N.compact(rows, {}).split("\n"), [], []
    for ln in body:
        cur.append(ln)
        if N.est_tokens("\n".join(cur)) > 8192 // 2:
            parts.append(cur); cur = []
    parts += [cur] if cur else []
    ids = [[int(ln.split("|", 1)[0]) for ln in p] for p in parts]
    return rows, ids

m14, m15 = meeting(60), meeting(180)
print("check 15/344:", m15[0][344][1], m15[0][344][3][:50], "| 14/311:", m14[0][311][3][:50], "| parts", [(i[0], i[-1]) for i in m15[1]])
cases = [  # meeting, part (1-based), task, owner Qwen gave, refs Qwen gave
    (m14, 2, "Book the venue for the team offsite tomorrow", "Ravi", [506, 507]),
    (m15, 3, "Prepare the hiring plan for the support team", "Priya", [1162]),
    (m15, 5, "Review data export permissions", "S3", [178, 179]),
    (m15, 5, "Check backup restore on the staging server", "S4", [280, 281]),
    (m15, 5, "Complete the dashboard", "S1", [344]),
]
people = [{"name": n} for n in ("Roop", "Ravi", "Priya", "Meena")]
for (rows, ids), p, task, owner, refs in cases:
    seg_text = {i: t for i, _, _, t in rows}
    seg_speaker = {i: s for i, s, _, _ in rows}
    part = {i: seg_text[i] for i in ids[p - 1]}
    out = N._own_refs({"action_items": [{"task": task, "owner": owner, "due": None, "due_text": None, "refs": refs}]}, part)
    notes, rep = N.validate(out, seg_text, {"S1", "S2", "S3", "S4"}, {}, people, date(2026, 12, 9), False, seg_speaker)
    a = (notes["action_items"] or [{}])[0]
    print(f"part {p} ({ids[p-1][0]}-{ids[p-1][-1]}) {task[:30]:30} refs {refs} -> {a.get('refs')} owner {owner} -> {a.get('owner')}",
          [seg_speaker[r] + ': ' + seg_text[r][:45] for r in a.get("refs", [])])
