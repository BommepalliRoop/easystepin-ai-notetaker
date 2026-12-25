# Where the work stands (25 December 2026)

## Start here on another computer

Everything is on GitHub; nothing is kept only on the first Mac, except the two things below.

1. Clone the repository. The newest work is on `main`, and on any branch in "Branches" below that isn't merged yet.
2. Set up as in `README.md`, "Try it in two minutes" (Python 3.12, Node 24, ffmpeg), then run the tests:
   `.venv/bin/python -m pytest -q`. `scripts/demo.py` starts the app with made-up meetings.
3. Read `CLAUDE.md` for the rules, then "Next steps" below.

Not in git:
- **`.env`**, which holds the real keys. The owner copies it privately, never through GitHub: the repository is public.
- **The result of Kaggle run 17**, which stays in the owner's Kaggle account.

## The goal

Run the notetaker on a model the company hosts itself, instead of a paid AI API, and measure whether it is good
enough. The model is **Qwen3-32B** (32 billion parameters, 4-bit, `qwen3:32b-q4_K_M`) in **Ollama**, on a **Kaggle
notebook with 2× NVIDIA Tesla T4** (15 GB each). The app can also use any hosted provider; that is chosen in `.env` or
in the Admin page's "AI provider" tab.

## Kaggle setup

| | |
|---|---|
| GPUs | 2× Tesla T4, 15,360 MiB each |
| Ollama | 0.40.22, `127.0.0.1:11434` only, not exposed |
| Model | `qwen3:32b-q4_K_M`, 18.8 GiB, all 65 layers on the GPUs |
| Model folder | `/tmp/ollama_models`: **gone when the session stops**, so a new session downloads the model again |
| Start command | in `bench/results/kaggle/README.md`, "Setup found" |

How the app talks to it (`.env.example` has the same lines):

```
OPENAI_BASE_URL=http://127.0.0.1:11434/v1
OPENAI_API_KEY=ollama
LLM_EXTRACT=openai:qwen3:32b-q4_K_M
OPENAI_EXTRA_BODY={"reasoning_effort": "none"}
```

`reasoning_effort: "none"` is required: without it Qwen3 spends its whole output limit thinking and writes no notes.
From run 07 on, the app itself ran inside the notebook (`bench/run_bench.py`, with its own Postgres), and results were
copied back through the notebook console. Run 17 waits in Kaggle's queue; no session was running on 17 December.

## What was measured

All 16 runs are written up in `bench/results/kaggle/README.md`, with their raw files beside it.

- **Speed:** about 11 tokens a second for one request. With 2 or more at once, about 15 a second in total.
- **Time per meeting:** about 75 s for 5 minutes, 15.5 minutes for 3 hours. The first call after 5 idle minutes adds
  about 2 minutes to load the model.
- **Window:** fully on the GPUs up to a 16,384-token window. At 32,768 one layer goes to the CPU and writing drops to
  3.4 tokens a second. Long meetings are split into parts of about 4,096 tokens, so this doesn't limit them.
- **Capacity estimate:** one pair of T4s keeps up with about 100 hours of meetings a day (about 100 people with an
  hour each) in an 8-hour day, with notes waiting at busy times.
- **Notes quality (run 13, 5 to 180 minutes, with the fixes):** every task, owner and speaker name right. Dates all right
  after the date fix in run 14.

**Verdict:** good enough for testing and demos, not for production. Kaggle loses the model every session and has time
limits, and it can't safely be reached from outside. Production needs a GPU server of the company's own or a
hosted provider.

## Tried on the development Mac (15 December)

The whole app ran on the development Mac (Apple M3, 16 GB) with **Qwen3-8B** in the Ollama app, picked under Admin,
AI provider, "Self-hosted server". The made-up meeting `bench/samples/portal_planning.wav` (2.9 minutes) went through
upload, transcription (AssemblyAI, about a cent) and notes. It was uploaded without its date, so its deadlines count
from 15 December.

- Settings, in a local launcher rather than `.env`: `OWN_AI_SERVERS=http://127.0.0.1:11434/v1`,
  `OPENAI_EXTRA_BODY={"reasoning_effort": "none"}` and `MAP_REDUCE_THRESHOLD_TOKENS=8000`. The Ollama app's window was
  4,096 tokens, so the app used a copy of the model with a 16,384-token window: `ollama create qwen3-8b-16k` from a
  Modelfile holding `FROM qwen3:8b` and `PARAMETER num_ctx 16384`. The copy downloads nothing.
- Time: transcription 12 s; notes 2 minutes 7 s, at about 9 tokens a second.
- Right: both decisions, and nothing made up; the rejected idea (hiring) and the joke (a trip to Hawaii) are neither
  tasks nor decisions; the corrected deadline (Wednesday, not Tuesday) won; the open question is there.
- Wrong: one task's owner (under "Still wrong"); made-up dates in two key points that repeated tasks (fixed the same
  day, see below); the joke shows among the key points as a real offer. Qwen got two of the three task dates wrong: the
  date check corrected one and left the other as said ("by Friday the 18th").

This shows the whole app works with a model running on the same machine. One 3-minute meeting with an 8B model says
nothing about the 32B's quality.

## Fixed in the notes (runs 12–16 on branch `self-hosted-llm`, then 15 and 16 December)

- Long meetings: speaker names first-wins and `S1=Roop` tags, line references kept inside their part, at most
  5 open questions.
- Dates: "today", "tomorrow" and a bare weekday are worked out from the meeting date. Since 15 December also "the day
  after tomorrow".
- Deadlines with a time (16 December): "Monday at 11:30 AM", "by 5 pm tomorrow", "end of day Friday", "tonight" and
  "कल शाम 5 बजे तक" get their day's date too. The time is left out only if the line the task cites names a day with the
  same date, because the model may change the day when it translates: "రేపు సాయంత్రం 5 గంటలకల్లా" (tomorrow) became
  "Friday at 5 PM". A part of the day ("Friday evening") is left out also if the line names no day: Qwen3-32B cited
  such a line for 3 of the 10 deadlines in run 13's 3-hour meeting, and its words were right. Tried with Qwen3-8B on
  the Mac, on 4 made-up meetings (English, Hindi, Telugu, mixed), twice each: of 40 such deadlines 34 are right, 6
  have no date and none is wrong. Before, 21 were right, 18 had no date, nearly all beside a weekday, and 1 was wrong.
  Its replies are in `bench/results/mac/`, and `deadline_check.py` there scores them again. Not tried with Qwen3-32B:
  none of its saved replies has a time in a deadline.
- The time beside the date (16 December): "Due 14 Dec 2026, 11:30 AM" on the page, in emails and in the Word and text
  exports. Before, a deadline with a date showed only the date. The time is shown as the AI wrote it. If its words don't
  give that date themselves ("by 5 pm", "next Friday at 5 pm"), all of them are shown, in quotes. A date picked by hand
  drops the time. Of the 34 dated deadlines above, 32 now show one, 4 of them as all the words. The plain-text copy of
  an email also gives the words of a deadline without a date now; only the designed one did.
- Hindi and Telugu deadlines (15 December): "सोमवार तक" (by Monday), "రేపు" (tomorrow) and mixed ones like
  "Thursday లోపు" get their date too. In any language, the words now count even when the model's own date is
  impossible; before, the deadline was dropped without reading them. In Qwen3-32B's saved replies all 29 dated tasks of
  runs 08–09 are now right (28 before), and run 13 stays at 22 of 22. Telugu words are covered by our own tests only:
  every saved reply gave Telugu deadlines in English. So did Qwen3-8B on the Mac, for 22 deadlines in made-up Hindi,
  Telugu and mixed meetings: it got 5 right itself, and all 22 were right after the date check, old or new.
- Decisions: a decision that only repeats a task is dropped (run 15), and one that only states a deadline (run 16)
  moves to the key points (15 December).
- Key points (15 December): one that only repeats a task is dropped too: the task keeps the owner and the checked
  date. In the Mac test, Qwen3-8B wrote "by Wednesday, January 14th" in the key point of a task due Wednesday
  16 December. In the saved Kaggle notes, 21 of 212 key points went this way, all of them repeats
  (`15_decision_repeats_check.py` lists them), and one had a made-up date too.
- Short tasks (15 December): "Fix the login bug" or "Buy SSO" could make the app drop a real decision from the same
  line. Such a task now drops nothing, so a key point that repeats it stays, and its date is checked only against
  the lines it cites.

## Still wrong

- Deadline words the date check can't read: Hindi and Telugu in Latin letters ("somvar"), and English days in Hindi or
  Telugu letters ("फ्राइडे"). The model's own date is then kept unchecked. If the model gives the words but no date,
  none is worked out; none of the 64 tasks in the saved replies did that.
- A deadline with a time depends on the line it cites. If that line names no day, "Friday at 5 PM" keeps the model's
  own date if it is a Friday and otherwise gets none, and "5 pm tomorrow" keeps the model's date unchecked. If it names
  only another day, that goes for "Friday evening" too; none of the 63 deadlines in Qwen3-32B's saved notes cites such
  a line.
- The time beside a date isn't compared with the line cited, and no time zone is worked out. In the Mac test every
  number in it was in the line, but 3 of the 32 say only "afternoon", "morning" or "tonight" where a clock time was
  said. "By 10 tomorrow", with no am or pm, isn't read as a time, so only the date shows. A task counts as overdue from
  the next day, whatever its time. Notes made before this change show no time until "Process again" is pressed, and
  that replaces any tasks edited or ticked off.
- Qwen3-8B may change the day itself when it puts a Hindi or Telugu deadline into English: 7 of 24 in the test above, 5
  of them in the Telugu meeting. Most of these get no date, and the page shows the changed words as if they were said.
  Qwen3-32B's words named the right day in all 29 deadlines of runs 08–09.
- A weekday said on that same weekday is always taken as next week's: "Wednesday evening" in a Wednesday meeting gets
  the date a week later, even if that same evening was meant. None of the 64 saved deadlines is like that.
- Made-up decisions (2 in run 13's 3-hour meeting) and made-up open questions (capped, not stopped). A new wording of
  the decisions rule is written but **not in the app**, because it isn't measured yet. The old and new wordings are `OLD`
  and `NEW` in `bench/decisions_bench.py`. Kaggle run 17 compares them; see "Next steps".
- The grounding check when the notes language is fixed (fixed on 15 December, branch
  `claude/compassionate-goldberg-h5ucis`): it and the date check now stay on when the fixed language is the one
  speech-to-text heard, such as English notes for an English meeting. Still off when they differ (English notes of a
  Hindi meeting). With Whisper (`openai_compat`) they were always off, because it names the language in full
  ("english") and the app compares codes ("en"); since 25 December the app's ten languages are turned into codes.
  Replayed on the saved English notes of runs 07, 09 and 13 (run 18 in `bench/results/kaggle/README.md`): 0 to 7 items
  a meeting are now marked "check this", mostly key points that sum up many lines and a few that cite the wrong lines,
  and none of the 11 meetings asks the stronger model again. Lines in another script, such as Hindi between English
  lines, are left out of both checks: they share no words with English notes. Without that, run 07's Hindi and English
  meeting, heard as English, would have 2 of 6 items marked and ask the stronger model again, and run 08's Hindi and
  Telugu meetings every item. Hindi written in Latin letters is still compared, and would be marked.
- A stated deadline that the model didn't make a task (fixed on 15 December, branch
  `claude/compassionate-goldberg-h5ucis`): it was dropped from the decisions and then was nowhere in the notes. Now
  it moves to the key points. Replayed on the saved notes of runs 07, 08, 09 and 13: the decisions are unchanged, and
  run 13's 3-hour meeting now has "The dashboard needs to be completed by Friday." as a key point. Not yet tried on
  a new run.
- The 3-hour meeting was run live only twice; repeated runs would show how stable it is.
- Notes emailed through Microsoft Graph (fixed on 15 December, branch `claude/compassionate-goldberg-h5ucis`): when
  Microsoft refuses `Mail.Send` (for example for someone who signed in before it was added), the notes now go by SMTP
  straight away. If SMTP isn't set up either, or sending fails three times, the meeting's owner sees "The notes weren't
  emailed" and why on the meeting, with a Share button to send them again. Tested with a fake Microsoft and SMTP only,
  not against a real mailbox.
- Dates in the notes (checked since 15 December, branch `claude/compassionate-goldberg-h5ucis`). The made-up dates
  of the Mac test ("by Wednesday, January 14th") were in key points that repeated a task, which are now dropped, and
  all 22 calendar dates left in the summaries and key points, in the saved Kaggle notes and the Mac test, were right.
  Now a date in the summary, a key point, a decision, a task or an open question must also be said in the lines it
  cites, or be a task's checked deadline. If it isn't, a date after a weekday is taken out ("by Wednesday", as said),
  and any other is marked "check this". Replayed on the saved notes of runs 07, 09 and 13 (run 18): of 29 dates,
  none taken out and 1 marked, a right date on a decision that cites the wrong lines ("The quarterly review will be
  moved to January 14."). Still wrong: English month names and number words only, and off when the notes language
  differs from the spoken one.
- Transcription can merge two voices into one speaker. In the Mac test, AssemblyAI heard 3 of the 4 voices and put
  Karen's lines under Samantha, so Karen's task went to Samantha.
- Recordings fetched from Teams, Meet and Zoom (fixed on 15 December, branch `claude/compassionate-goldberg-h5ucis`).
  Someone who stopped recording and started again made several parts, and only the longest was used, so the rest of
  the meeting was missing from the notes. Now every part is joined in order, and speakers in later parts get their
  names at the right moments. A download that broke off stayed on disk, another copy at each retry; now it is
  deleted. A recording is no longer fetched into the last 1 GB of disk: the meeting waits, and says so after
  12 hours. Teams recordings are taken only from the meeting's calendar time, so another meeting on the same link is
  never joined in. A Zoom meeting that everyone left and started again has its second call joined in, on a scheduled
  meeting's own link: its recording is now fetched once the booked time is over, as Teams' is, so a meeting that ends
  early gets its notes a little later. In a personal room the next call may be another meeting, so it is left out,
  and the recording is fetched as soon as it is ready. Each part's length
  is measured when the parts are joined, so names in later parts no longer drift with the services' own times. Tested
  with fake services only. Still wrong: a part that someone starts recording after the calendar end time is left out,
  and so is a second call in a Zoom personal room.

## The whole app tested (16 and 17 December)

A browser clicked through every page and form, and scripts attacked the API, on a separate copy with made-up data. How
to repeat it: `scripts/qa/README.md`.

**Nobody got in.** All 13 meeting routes refuse strangers, colleagues who weren't invited and other companies. Forged
cookies, requests from other sites, unsigned webhooks and 19 pretend Microsoft and Google sign-ins were refused. Typed
HTML and scripts never ran. None of the 74 libraries has a known weakness.

**Found and fixed, server:**
- One meeting that can't be read stopped the worker for every company.
- One odd calendar invitation (a very long title, an impossible date) stopped calendar sync.
- Two addresses typed as one got past the rule against sharing outside the company.
- Two people naming speakers at once lost one of the names.
- Values the database can't hold gave a server error on 18 routes. Now they are refused with a reason.
- Look-alike meeting links (`zoom.us.example.com`) counted as Zoom links.
- A failed sign-in ended on a page of raw text. It now returns to the sign-in page with the reason.

**Found and fixed, web app:**
- Sign out could fail without saying so, and an ended session wasn't always noticed.
- The upload form sent the whole recording before it said that a field was wrong.
- A late translation could replace the page shown, and saving one speaker's name could undo another's.
- Four pages were too wide on a phone, long names pushed Sign out off the screen, and list boxes were too small in Safari.
- Every page now has its own tab title, and errors stay in sight.

**Checked after the fixes:** 154 tests pass; 280 page views in many sizes with no errors and none too wide; the forms in
Chrome's and Safari's engines; the API attack scripts again; 3,605 random requests without a server error (18 routes
failed before).

**Not covered:** a real server with its proxy and HTTPS; real Microsoft, Google and Zoom accounts; load; Firefox; a real phone;
an outside tester.

**Left for the owner to decide:** the gaps in `docs/SECURITY.md`; overlapping timeline markers in 3-hour meetings; Hindi
and Telugu notes aren't marked as such for screen readers; the audit page shows only the latest 200 entries.

## Branches

| Branch | What | State |
|---|---|---|
| `self-hosted-llm` | Any AI provider, or a self-hosted AI server an admin picks from `OWN_AI_SERVERS`; Qwen3-32B benchmarks, the notes fixes above, home page, shortcuts, dark mode | Merged into `main` (pull request #1), 124 tests pass |
| `teams-recordings` | Teams meetings without Recall.ai: Teams' own recording and transcript, through Microsoft Graph | 2 commits, 125 tests pass, in `main` through `meeting-recordings` |
| `claude/meet-recordings-a9613c` | The same for Google Meet, through the Meet REST API and Drive | 2 commits, 125 tests pass, in `main` through `meeting-recordings` |
| `claude/zoom-recordings-2b1dac` | The same for Zoom cloud recordings, through a Server-to-Server OAuth app | 2 commits, 125 tests pass, in `main` through `meeting-recordings` |
| `meeting-recordings` | The three above merged together, on top of `self-hosted-llm`, and notes emailed from the sender's own Microsoft mailbox (`Mail.Send`) | Merged into `main` (pull request #2), 132 tests pass, the web app builds |
| `claude/compassionate-goldberg-h5ucis` | Notes that Microsoft won't send go by SMTP, and the owner is told when they can't go at all; dates in the notes checked against what was said; the checks kept on for English notes of an English meeting, and off for lines in another script; a stated deadline kept as a key point; merged with `main`'s 15 December key point fix; recordings stopped and started again joined, also a Zoom meeting started again, broken downloads deleted, a nearly full disk never filled | Merged into `main` (pull request #3), 141 tests pass, the web app builds |
| `app-testing-fixes` | The fixes and test scripts of 16 and 17 December, and the benchmark for made-up decisions | Merged into `main` (pull request #4), 154 tests pass, the web app builds |
| `claude/compassionate-goldberg-h5ucis`, again from 25 December | Whisper's language names turned into codes, so the notes' checks stay on with Whisper | Not merged, 155 tests pass |

The three recording branches are cut from `self-hosted-llm`; `meeting-recordings` combines them. Why they exist:
the owner didn't want to depend on Recall.ai, a paid bot service. Instead, the meeting platform records the meeting
itself and the app downloads the recording afterwards. The limits:
- someone has to record, by hand or with the platform's auto-record option;
- only the organiser's recording can be fetched;
- an admin must approve the new permissions.

None of the three has been tried against a real account yet. Microsoft's app registration ("MeetSovi AI", first named
"EasyStepIn AI Notetaker") is made, its keys are in `.env`, and it lists every permission the app asks for. Admin
consent was asked for on 14 December; on the 15th the two `.Read.All` ones still showed "Not granted". Google and Zoom
have no keys yet. Their research and merge notes are in `docs/handover/`.

**Merging them:** done, first in `meeting-recordings`, then both pull requests into `main`. In the merge:
- `download()` takes a `headers` dict.
- All three book a meeting with no bot the same way, with the consent `platform_recording_notice`.
- Teams' check, and "Process again", fetch only Teams meetings; a test covers this, as Meet and Zoom have checks of their own.

The handover notes in `docs/handover/` were written before the merge.

## Next steps

1. Read Kaggle run 17. It has been queued since 16 December in the owner's private notebook `notebook084f3fa349`; don't
   start a second one. Version 1 is a trial without a GPU and should end as failed, "no GPU here". Version 2 is the real
   run: about 1.5 hours, it stops by itself and leaves `run17.jsonl` in its output. Save that file in
   `bench/results/kaggle/`, read it with `python bench/decisions_bench.py show <file>`, and apply the pass mark in the
   README there, "Decisions nobody made (run 17)". Only if it passes does `NEW` go into `backend/app/notes.py`.
2. Microsoft: once the admin has approved the permissions and turned on recording and transcription in the Teams meeting
   policy, try one real recorded Teams meeting. To try it before a server exists, run the app locally with
   `BASE_URL=http://localhost:8000` and add `http://localhost:8000/auth/callback/microsoft` as a second redirect.
   Google and Zoom: make their apps and add the keys.
3. Put the app online at `notes.easystepin.com`. A server costs money, so the owner approves it first. The local `.env`
   has the server keys (`SECRET_KEY`, `FERNET_KEY`, `POSTGRES_PASSWORD`), and the app's production start-up checks pass
   with it. It has no AI key: an admin picks the AI under Admin, AI provider.
4. Decide where the model runs for real use: a GPU server of the company's own, or a hosted provider.
5. Work through "Still wrong" above.
