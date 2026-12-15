"""The saved notes of runs 07, 08, 09 and 13 through the checks of 15 December: a date in the notes must be said in the
lines it cites, the transcript check stays on for English notes of an English meeting, and lines in another script
are left out of both checks. Each meeting's lines are numbered as the app numbers them. Run from the project root:
.venv/bin/python bench/results/kaggle/18_checks_replay.py"""
import json, sys
from datetime import date, datetime
sys.path[:0] = ["backend", "bench"]
from app import notes as N
from app.stt import Seg
import make_text_cases as M

K = "bench/results/kaggle/"
samples = {"Mobile app release review": "release_review", "Customer portal planning": "portal_planning",
           "New office move": "office_move_hinglish"}
lang = {c[0]: c for c in (M.TELUGU, M.HINDI, M.TENGLISH)}
people = lambda names: [{"name": n, "email": f"{n.lower()}@example.com"} for n in names]
timed = lambda lines, per_line: [Seg(s, round(i * per_line, 1), round((i + 1) * per_line - 0.5, 1), t)
                                  for i, (s, t) in enumerate(lines)]  # as make_text_cases.py times them

meetings = []  # run, title, saved notes, lines, speaker names, participants, meeting date
for m in json.load(open(K + "07_app_bench_notes.json")):
    ref = json.load(open(f"bench/samples/{samples[m['title']]}.ref.json"))
    meetings.append(("07", m["title"], m["notes_saved"], [Seg(**s) for s in ref["segments"]], ref["speaker_names"],
                     ref["participants"], datetime.fromisoformat(ref["date"]).date()))
for m in json.load(open(K + "08_languages_notes.json")):
    _, names, lines, _, _ = lang[m["title"]]
    meetings.append(("08", m["title"], m["notes_saved"], timed(lines, 6), names, people(names.values()), M.DAY))
long = [("09", m["title"], m["notes_saved"]) for m in json.load(open(K + "09_long_meetings_notes.json"))]
long += [("13", t, n) for _, t, n, _, _ in json.load(open(K + "13_long_meetings_fixed_live_notes.json"))]
meetings += [(run, t, n, timed(M.long_meeting(int(t.split(",")[1].split()[0]))[2], 5), M.PEOPLE,
              people(M.PEOPLE.values()), M.DAY) for run, t, n in long]


def check(saved, segs, names, parts, day, on, script_rule=True):
    merged = N.merge_turns(segs)
    seg_text, seg_speaker = {i: s.text for i, s in enumerate(merged)}, {i: s.speaker for i, s in enumerate(merged)}
    keep = N._other_script
    N._other_script = keep if script_rule else (lambda text, said: False)
    try:
        return N.validate(saved, seg_text, set(seg_speaker.values()), names, parts, day, on, seg_speaker), seg_text
    finally:
        N._other_script = keep


def marked(notes):  # what a person sees: the items left in the notes with "check this"
    return [(k, t) for k, t, it in texts(notes)[1:] if it["confidence"] == "low"]


def texts(notes):
    return [("summary", notes.get("summary") or "", None)] + [
        (k, it.get("task") or it.get("text"), it) for k in N.LIST_KEYS for it in notes[k]]


print("1. Dates in the notes, which must be said in the lines they cite (English notes of the meetings in English or")
print("   in Hindi and English, runs 07, 09 and 13; heard as English)")
found = changed = 0
for run, title, saved, segs, names, parts, day in meetings:
    if run == "08":
        continue
    (out, rep), seg_text = check(saved, segs, names, parts, day, True)
    dates = sum(1 for _, t, _ in texts(saved) for _ in N._DATE.finditer(t))
    found += dates; changed += rep["dates"]
    print(f"run {run} {title[:34]:34} dates {dates}, taken out or marked {rep['dates']}")
    dues = {(d.month, d.day) for a in out["action_items"] if a.get("due") for d in [date.fromisoformat(a["due"])]}
    before = {t for _, t, _ in texts(saved)}
    for k, t, it in texts(out)[1:]:
        said = " ".join(seg_text.get(r + d, "") for r in it["refs"] for d in (-1, 0, 1))
        if t not in before:
            print(f"    taken out: {k}: {t}")
        elif not N._other_script(t, said) and N._unsaid_dates(t, said, dues)[2]:
            print(f"    marked: {k}: {t}  (cites: {' | '.join(seg_text[r][:60] for r in it['refs'])})")
print(f"all: {found} dates, {changed} taken out or marked")

print("\n2. The checks, now on for English notes of a meeting heard as English (runs 07, 09 and 13)")
asked = {False: 0, True: 0}
for run, title, saved, segs, names, parts, day in meetings:
    if run == "08":
        continue
    (was, off), _ = check(saved, segs, names, parts, day, False)
    (out, on), _ = check(saved, segs, names, parts, day, True)
    asked[False] += N.needs_escalation(off); asked[True] += N.needs_escalation(on)
    print(f"run {run} {title[:34]:34} items {on['items']:2}, marked \"check this\" {len(marked(was))} -> "
          f"{len(marked(out)):2}, stronger model asked again: {N.needs_escalation(off)} -> {N.needs_escalation(on)}")
    for k, t in marked(out):
        print(f"    marked: {k}: {t[:100]}")
print(f"all: the stronger model asked again in {asked[False]} meetings with the check off, {asked[True]} with it on")

print("\n3. Meetings in another language, or two, heard as English by mistake: the checks without and with the rule that")
print("   leaves out lines in another script (run 07's Hindi and English meeting and run 08)")
for run, title, saved, segs, names, parts, day in meetings:
    if run == "08" or "office" in title:
        rows = [check(saved, segs, names, parts, day, True, rule)[0] for rule in (False, True)]
        print(f"run {run} {title[:22]:22} items {rows[1][1]['items']:2}; " + "; ".join(
            f"{w}: marked {len(marked(o)):2}, dates {r['dates']}, stronger model asked again {N.needs_escalation(r)}"
            for w, (o, r) in zip(("without", "with"), rows)))
