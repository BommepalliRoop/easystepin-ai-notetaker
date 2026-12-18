# Qwen3-32B on Kaggle (Ollama, 2× T4): first measurements, 2026-12-13

Runs 01–06 sent the app's real notes request to a self-hosted model. The request (the app's instructions, schema and
limits) was built on a laptop from the app's code and sent from the notebook's console to Ollama. The replies were
scored on the laptop with the app's own checks (`notes.validate`).

Run 07 ran the app itself in Kaggle: `bench/run_bench.py` from branch `self-hosted-llm` (b7872ad), with its own
Postgres. See "The app's benchmark in Kaggle" below.

Runs 08–11 used the same setup:
- 08: Telugu, Hindi and Telugu-English meetings.
- 09: meetings of 5 to 180 minutes.
- 10: window sizes of 4K to 32K.
- 11: several requests at once.
- 12: fixes for what went wrong in run 09, tested on run 09's own replies.
- 13: the fixes run live on the four long meetings, in a new session. The same replies were then sent through the old code.
- 14: deadlines said as one day, worked out from the meeting date; checked on the replies of runs 08, 09 and 13.
- 15: decisions that repeat a task, dropped; checked on the saved notes of runs 07, 08, 09 and 13.
- 16: decisions that state a deadline, dropped; checked the same way.

All meeting data is made up (`bench/make_text_cases.py`).

## Setup found (not changed)

| | |
|---|---|
| Ollama | 0.40.22, running, `127.0.0.1:11434` only (not exposed) |
| Settings | `OLLAMA_CONTEXT_LENGTH=4096`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MODELS=/tmp/ollama_models`, `CUDA_VISIBLE_DEVICES=0,1` |
| Model | `qwen3:32b-q4_K_M`, 20,201,253,829 bytes (18.8 GiB), 100% on GPU when loaded. Trained window 40,960 tokens |
| GPUs | 2× Tesla T4, 15,360 MiB each. Loaded with a 4,096 window: 10,387 + 10,337 MiB used, about 9.7 GiB free |
| Keep-alive | Ollama unloads the model after 5 idle minutes; the next call loads it again |

The model sits in `/tmp`, which goes when the Kaggle session stops. The next session will need to download it again.

**Ollama was restarted once, before run 07.** It was found dead (a defunct process) after a stuck console command was
cancelled. It was most likely started from the notebook's kernel, so the cancel probably reached it too. It was
started again with the settings above, the same model folder and nothing downloaded:

```
!OLLAMA_MODELS=/tmp/ollama_models OLLAMA_HOST=127.0.0.1:11434 OLLAMA_CONTEXT_LENGTH=4096 OLLAMA_NUM_PARALLEL=1 CUDA_VISIBLE_DEVICES=0,1 setsid nohup ollama serve > /kaggle/working/ollama.log 2>&1 < /dev/null &
```

It is now detached from the kernel, so a cancel no longer stops it. Running your own start cell again would fail,
because the port is taken.

## Runs

The test meeting has 4 lines and is held on Wednesday 9 December 2026:
1. Roop: "We need to complete the dashboard by Friday."
2. Ravi: "I will complete the backend APIs by Thursday."
3. Priya: "I will test the application on Friday."
4. Roop: "We agreed to release on Monday."

| # | Request | Wall time | Prompt / cached tokens | Output tokens | Thursday, Friday became | Owners | Made-up open question |
|---|---|---|---|---|---|---|---|
| 01 | `/v1`, model not loaded | 77.2 s | 1,006 / 0 | 468 | 12-08, 12-09 | right | yes |
| 02 | `/v1`, again | 37.7 s | 1,006 / 1,005 | 419 | 12-08, 12-09 | right | no |
| 03 | `/api/chat`, `think: false` | 40.9 s | 1,006 / (cached) | 452 | 12-15, 12-16 | right | yes |
| 04 | `/v1` without `reasoning_effort`, `max_tokens` 200 | 19.9 s | 1,000 / 994 | 200, all thinking | (no notes written) | | |
| 05 | `/v1` with 400 more lines, `max_tokens` 30 | 7.8 s | **2,050** of about 9,480 sent | 30 | | | |

The right dates are 12-10 and 12-11.

"Owners right" means:
- Ravi owns the APIs and Priya owns the testing.
- Roop's "we need" line has no owner. The app's prompt keeps only tasks someone took on, so the model listed it as a key point.

Ollama's own timings for run 03:
- Generation: 452 tokens in 40.79 s, **11.08 tokens/s** (your own test gave 11.39).
- Model load: 1.3 ms, because it was already loaded.
- Reading the prompt: 0.11 s, because the prompt was already cached. Cold reading speed is not measured yet.

## What this shows

1. **The integration works** with these settings and the code changes made alongside these results:
   - `OPENAI_BASE_URL=http://127.0.0.1:11434/v1`
   - `LLM_*=openai:qwen3:32b-q4_K_M`
   - `OPENAI_EXTRA_BODY={"reasoning_effort": "none"}`

   Ollama accepted the strict JSON schema and returned valid notes. It also returned usage counts, cache hits included, and honoured `max_tokens` (run 04 stopped at exactly 200).
2. **Thinking must be switched off.** Without `reasoning_effort: "none"`, Qwen3 spent all 200 tokens thinking and wrote no notes (run 04). With it, no reasoning came back (runs 01–03). At 11 tokens/s, thinking would add minutes to every meeting.
3. **Every date was wrong: 6 of 6.** "Thursday" and "Friday" never landed on a Thursday or a Friday, and two were earlier than the meeting itself, so the tasks would show as overdue at once. The app's checks let all six through.
   - **Fixed:** a deadline said as a weekday now has to fall on that weekday. A bare "Friday" moves to the first Friday after the meeting. "Next Friday" and other longer phrases keep no date and show the words as said.
   - Only English day names are covered so far.
4. **The made-up owner from your first test did not come back** in 3 runs with the app's prompt. The rule that stops it (a line saying "we" makes nobody the owner) is proven by a unit test only. **Later, in run 09, it came back once:** in the 180-minute meeting, through a wrong line reference. See "What went wrong in the notes".
5. **Made-up open questions came up in 2 runs of 3**, for example "What is the exact release time on Monday?". They share enough words with the cited line to pass the app's support check. Not fixed yet.
6. **Ollama cuts a prompt that is too long for its window, without an error** (run 05).
   - Only 2,050 of about 9,480 tokens were read, and the app's instructions at the start were lost.
   - The reply still looked like normal notes, so a long meeting would get notes from its last few minutes with no warning.
   - **Fixed, for a server of your own:** when it reports reading under half of what was sent (by bytes ÷ 4), the call fails with what to change.
   - Commercial services refuse an over-long prompt with an error. Some count Indic scripts in far fewer tokens, so they are not checked.
   - A smaller cut still gets through. The window setting below is what prevents it.
7. **Speed:**
   - A short meeting's notes take about 40 s once the model is loaded.
   - The first call after loading took 77 s.
   - Nearly all of the time is writing output, at 11 tokens/s. Notes for a long meeting (1,500+ output tokens) need over 2 minutes of writing alone.
8. **Qwen3 needs far more tokens than the app planned for, above all for Telugu** (run 06). Same 3 KB of meeting lines:

   | | Telugu | Hindi | Hinglish | English |
   |---|---|---|---|---|
   | Qwen3 tokens | 1,838 | 1,371 | 1,323 | 1,190 |
   | The app's plan (bytes ÷ 4) | 755 | 771 | 755 | 760 |

   - The app splits long meetings with that plan, so a Telugu meeting could overflow the window even at the setting it recommends.
   - **Fixed:** text outside ASCII is now planned at 0.7 tokens a byte, above the 0.65 measured for Telugu. A unit test holds the measured texts.
   - English stays at bytes ÷ 4: the app's English instructions matched it (1,006 counted, 995 planned).
   - English meeting lines still cost Qwen up to 1.6×, because it splits numbers into single digits. Half the window leaves room for that only with a window of 16,384 or more.

## The app's benchmark in Kaggle (run 07)

The run used the 3 sample meetings in `bench/samples`. The transcripts were given, not heard (`STT_PROVIDER=fake`), so
only the notes stage was tested. Settings were those in finding 1, plus `MAP_REDUCE_THRESHOLD_TOKENS=1500` for the
4,096 window. Each meeting fitted in one call (at most 706 planned tokens), so splitting was not tested.

| Meeting | Length | Tasks found | Owners | Dates, model | Dates, after the app's checks | Decisions, by meaning | Time |
|---|---|---|---|---|---|---|---|
| New office move (Hinglish) | 0.53 min | 2 of 2 | 2 of 2 | 2 of 2 | 2 of 2 | 1 of 1 | 87.6 s, model loading included |
| Customer portal planning | 2.95 min | 3 of 3 | 3 of 3 | 0 of 3 | 2 of 3, 1 left blank | 2 of 2 | 86.3 s |
| Mobile app release review | 0.95 min | 3 of 3 | 3 of 3 | 0 of 3 | 2 of 3 | 1 of 1 | 62.0 s |

Output was 441, 867 and 633 tokens. The second and third calls read 865 prompt tokens from Ollama's cache: the start
of the prompt the meetings share.

1. **Tasks and owners were all right.** No task was made up, none was missed, and no owner was wrong.
2. **The model's dates were wrong 6 times out of 8.** For example, "Monday" became the meeting's own Thursday, and "Friday
   the eighteenth" became 18 January.
   - The weekday rule added with these results fixed 4 of them.
   - It left "Friday the eighteenth" with no date, so the page shows the words as said.
   - **One wrong date got through:** "tomorrow" became the meeting day (12-08 for a meeting on 12-08). *Fixed, see
     run 14: "tomorrow" is now the day after the meeting.*
3. **The report's decision scores are too low.** It shows decision F1 of 1.0, 0.5 and 0.0. All 4 decisions were right
   by meaning, checked by hand against the references in `bench/samples`. The scorer matches by shared words (45% or more), and Qwen
   words decisions at length: "The mobile app release will be delayed to December 27th to allow more time for QA."
   The other columns are not affected.
   - The details Qwen added were all said in the meetings: the vendor's security review, the clash with the customer
     conference, and QA's extra time. None was made up.
4. **The cost columns are not real costs.** "STT $" is the price set for the stand-in speech-to-text, and no speech was
   transcribed. "LLM $" is 0 because a model on your own GPU has no price per token: its cost is the GPU's time.
5. **No open question was made up.** Both that came back were raised in the meetings: the new-password question and
   whether marketing needs new screenshots. The second is also Aman's task to find out.

The three meetings took 3.9 minutes to process. The first includes loading the model again after the restart.

### Running it again

These are the console commands used, in order. Ollama must already be running as above.

```
!python3 --version; rm -rf /kaggle/working/app; git clone -q -b self-hosted-llm https://github.com/BommepalliRoop/easystepin-ai-notetaker.git /kaggle/working/app
!pip install -q 'fastapi>=0.115' 'sqlalchemy>=2.0' 'alembic>=1.13' 'psycopg[binary]>=3.2' 'pgvector>=0.3' 'pydantic-settings>=2.4' 'authlib>=1.3' 'itsdangerous>=2.2' 'httpx>=0.27' 'anthropic>=0.60' 'openai>=1.50' 'cryptography>=43' 'python-docx>=1.1'
!(apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq postgresql-16 postgresql-16-pgvector); pg_ctlcluster 16 main start; su postgres -c "psql -qc \"ALTER USER postgres PASSWORD 'bench'\" -c 'CREATE DATABASE bench'"; su postgres -c "psql -d bench -c 'CREATE EXTENSION IF NOT EXISTS vector'"
```

`pip install pgserver` has no build for Kaggle's Python 3.13, so Postgres came from apt. It listens on 127.0.0.1 only,
and "bench" is a throwaway local password.

The run itself is a script started from Python, detached and with no terminal input:

```
open('/kaggle/working/run_bench.sh', 'w').write('''cd /kaggle/working/app
export ENV_FILE=/dev/null DATABASE_URL=postgresql+psycopg://postgres:bench@127.0.0.1:5432/bench STT_PROVIDER=fake EMBED_MODEL=fake
export OPENAI_BASE_URL=http://127.0.0.1:11434/v1 OPENAI_API_KEY=ollama
export OPENAI_EXTRA_BODY='{"reasoning_effort": "none"}'
export LLM_EXTRACT=openai:qwen3:32b-q4_K_M LLM_ESCALATE=openai:qwen3:32b-q4_K_M LLM_QA=openai:qwen3:32b-q4_K_M MAP_REDUCE_THRESHOLD_TOKENS=1500
mkdir -p /kaggle/working/bench
exec timeout 2400 python3 -u bench/run_bench.py --out /kaggle/working/bench
''')
import subprocess
P = subprocess.Popen(['bash', '/kaggle/working/run_bench.sh'], stdout=open('/kaggle/working/bench.log', 'w'),
                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
```

`P.poll()` gives `None` while it runs and 0 when done. The report is then in `/kaggle/working/bench/`.

Two simpler forms did not work, and the cause was not found:
- `!... timeout ... python3 bench/run_bench.py` run in the console hung for over 10 minutes, with nothing written.
- `!... setsid nohup ... &` returned at once. Once it never created its log; another time the log held only a cut-off
  "Fatal Python error:".

The same dry run finished in under 30 s once its input came from `/dev/null`.

## Ollama restarts for runs 08–11

Each restart stopped only the Ollama started for run 07 and started it again detached, with the same model folder and
nothing downloaded. Only the window and the number of requests served at once (`OLLAMA_NUM_PARALLEL`) changed:

| Runs | Window | At once |
|---|---|---|
| 08–10 | 16,384 | 1 |
| 11 (1, 2, 4 at once) | 4,096 | 4 |
| 11 (8 at once) | 4,096 | 8, with `OLLAMA_FLASH_ATTENTION=1` and `OLLAMA_KV_CACHE_TYPE=q8_0` |
| Left running afterwards | 16,384 | 1 |

Your own setup had 4,096 and 1. Ollama is still running, detached, so your own start cell would fail on the taken port.
To return to your setup, stop it and start it with `serve(4096, 1)`, shown below.

### Running runs 08–11 again

The code is branch `self-hosted-llm` at b7872ad, plus `bench/make_text_cases.py` and `bench/ollama_bench.py`. Those two
scripts were copied into `/kaggle/working/app/bench/` as zlib + base64 text, sha256 `f39ce033…ab34`. Postgres and the
app's packages are set up as in "Running it again" above. In the notebook's console:

```python
import os, json, subprocess, time, httpx

def serve(ctx, par, **extra):   # Ollama, detached; it reads the model from /tmp, downloads nothing
    return subprocess.Popen(['ollama', 'serve'], env={**os.environ, 'OLLAMA_MODELS': '/tmp/ollama_models',
        'OLLAMA_HOST': '127.0.0.1:11434', 'OLLAMA_CONTEXT_LENGTH': str(ctx), 'OLLAMA_NUM_PARALLEL': str(par),
        'CUDA_VISIBLE_DEVICES': '0,1', **extra}, stdout=open(f'/kaggle/working/ollama_{ctx}_{par}.log', 'w'),
        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)

def bg(name, args, **env):      # a script from the app folder, detached, logging to /kaggle/working/<name>.log
    return subprocess.Popen(['python3', '-u', *args], cwd='/kaggle/working/app', env={**os.environ,
        'ENV_FILE': '/dev/null', 'DATABASE_URL': 'postgresql+psycopg://postgres:bench@127.0.0.1:5432/bench',
        'STT_PROVIDER': 'fake', 'EMBED_MODEL': 'fake', 'OPENAI_BASE_URL': 'http://127.0.0.1:11434/v1',
        'OPENAI_API_KEY': 'ollama', 'OPENAI_EXTRA_BODY': '{"reasoning_effort": "none"}',
        'LLM_EXTRACT': 'openai:qwen3:32b-q4_K_M', 'LLM_ESCALATE': 'openai:qwen3:32b-q4_K_M',
        'LLM_QA': 'openai:qwen3:32b-q4_K_M', 'MAP_REDUCE_THRESHOLD_TOKENS': '8192', **env},
        stdout=open(f'/kaggle/working/{name}.log', 'w'), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        start_new_session=True)

bg('cases', ['bench/make_text_cases.py', '/kaggle/working/cases'])          # makes the audio too, slowly on Kaggle's CPU
O = serve(16384, 1)                                                          # runs 08–10
R = bg('lang', ['bench/run_bench.py', '--cases', '/kaggle/working/cases/languages', '--out', '/kaggle/working/out_lang'])
R = bg('long', ['bench/run_bench.py', '--cases', '/kaggle/working/cases/long', '--out', '/kaggle/working/out_long'])
R = bg('sweep', ['bench/ollama_bench.py', 'sweep', '/kaggle/working/cases/long/meeting_180_min.ref.json'])
O.terminate(); O.wait(); O = serve(4096, 4)                                  # run 11
R = bg('conc4', ['bench/ollama_bench.py', 'concurrent', '/kaggle/working/cases/mix', '--n', '1', '2', '4'])
O.terminate(); O.wait(); O = serve(4096, 8, OLLAMA_FLASH_ATTENTION='1', OLLAMA_KV_CACHE_TYPE='q8_0')
R = bg('conc8', ['bench/ollama_bench.py', 'concurrent', '/kaggle/working/cases/mix', '--n', '1', '1', '8'])
```

Some notes on these steps:
- **Run them one at a time.** Wait until `R.poll()` is no longer `None` before the next.
- **`/kaggle/working/cases/mix`** holds copies of the 7 short `*.ref.json` files: the three in `cases/languages`, the
  three in `bench/samples` and `cases/long/meeting_005_min.ref.json`.
- **`serve` fails if another Ollama already holds port 11434,** such as one started by your own cell. Stop that one
  first: `O.terminate()` stops only the Ollama that `serve` started.

## Telugu, Hindi and Telugu-English (run 08)

There are three meetings of 13 lines each, held on Wednesday 9 December 2026, with notes asked for in English. The
transcripts were given; the audio is noise.

| Meeting | Tasks | Owners | Dates, after the app's checks | Decisions | Model time |
|---|---|---|---|---|---|
| Hindi: website relaunch | 3 of 3 | 3 of 3 | 2 of 3, 1 left blank | 1 of 1, plus 1 deferral | 124.6 s, model loading included |
| Telugu: sales review | 3 of 3 | 3 of 3 | 3 of 3 | 2 of 2 | 67.6 s |
| Telugu-English: sprint planning | 3 of 3 | 3 of 3 | 3 of 3 | 1 of 1, plus 1 deferral | 63.6 s |

- **How this was judged:** tasks and decisions were read against the transcripts. The report's word-match scores are
  lower because the notes say the same things in other English words; Telugu's decisions, for example, score 0.0.
- **The blank date** (fixed on 15 December, see run 14)**:** for "सोमवार तक" (by Monday), Qwen gave 7 December, two
  days before the meeting. The app dropped it, so the deadline shows as said.
- **"Tomorrow":** "कल" and "రేపు" were right every time.
- **Extra decisions:** both were said in the meeting ("not now, next month"; "not yet, after client feedback"). They
  are deferrals, not decisions. Nothing was made up.
- **Speaker names:** Qwen named every speaker from their introductions.

## Meetings of 5 to 180 minutes (run 09)

There are four operations reviews:
- Roop chairs, with Ravi, Priya and Meena.
- Status talk fills the time, at about 90 words a minute.
- Tasks and decisions are spread through each meeting.
- Each meeting has Roop saying "We need to complete the dashboard by Friday." This is the line that once made Roop its
  owner. Nobody takes the task on, so it should have no owner.

`MAP_REDUCE_THRESHOLD_TOKENS` was 8192, so the 60- and 180-minute meetings went to Qwen in parts.

| Meeting | Parts | Tasks | Owners | Dates, after checks | Decisions | Dashboard line | Model time | Tokens in / out |
|---|---|---|---|---|---|---|---|---|
| 5 min | 1 | 2 of 2, plus the dashboard | right, but as S2/S3 | 2 of 2 | 1 of 1 | a task, no owner: right | 75.7 s | 2,173 / 720 |
| 30 min | 1 | 3 of 4: invoice report missed | right, but as S2/S4 | 2 of 3: "tomorrow" became 16 Dec | 2 of 2 | not a task: right | 137.1 s | 8,393 / 1,118 |
| 60 min | 3 | 6 of 6 | 6 of 6 | 6 of 6 | 3 of 3, plus 1 task repeated | not a task: right | 296.3 s | 17,375 / 2,487 |
| 180 min | 8 | 10 of 10, plus the dashboard | 10 of 10 | 9 of 10: "by Monday" became 4 Jan 2027 | 4 of 4, plus 4 tasks repeated and the dashboard line | **owner Roop: wrong** | 815.7 s | 53,417 / 6,706 |

Model time is the time of the notes calls alone. The report's "Time s" column also includes preparing the audio,
which is slow on Kaggle's CPU.

## What went wrong in the notes (runs 08–09)

1. **The dashboard line came back once.** *Fixed, see run 12; run 13 did not put it to the test.* In the 180-minute meeting, part 5 of 8 made S1 (Roop) the owner. That makes
   the regression case 3 right out of 4, so it is not yet fixed for Qwen3-32B on long meetings. Why the app kept it:
   - **Qwen cited a line it was never shown.** Part 5 held lines 897–1136, including the dashboard line (1134). Yet
     the task cites line 344, which belongs to part 2: Meena saying "Right, let's continue. reporting had 576 support
     tickets…". The app checks only that a cited line exists somewhere in the meeting. A check that each part cites
     only its own lines would have dropped this task. Part 3 of the same meeting also cited a line outside it (1162).
   - **The "we, not I" guard saw the wrong speaker.** `_speaks_for_group` clears an owner whose own cited lines say
     "we". It checked line 344, a line by S4, so it kept S1.
   - **The grounding check never ran.** It would have marked the task as poorly supported, though the owner would
     still have stood. These cases set the notes language to English, and the check runs only when notes are written
     in the meeting's own language (`same_lang` in `notes.extract`). That is true for any company that picks a fixed
     notes language, so `low_support` is 0 throughout runs 08–09.
   - **The line also became a decision:** "The dashboard needs to be completed by Friday." *Fixed, see run 16.*
2. **Open questions were made up.** *Capped at 5 per meeting, see runs 12–13; still made up.* There were 2, 5, 1 and 24 across the four long meetings. None of them was left
   open in the meeting: the only questions said were requests like "Ravi, can you…?", and each was answered. Qwen turns
   status figures into questions ("What is the root cause of…?"). The limit of 5 applies per part, so the 8 parts of
   the 180-minute meeting reached 24. The three short language meetings had 1, 0 and 1 open questions, all things
   really left open.
3. **Speaker names: lost in two meetings, and right in the other two only by luck.** *Fixed: the tag form was tested in run 12, the first name winning in run 13.*
   - **5 and 30 minutes:** Qwen wrote each speaker tag as "S1=Roop" instead of "S1". `accept_speaker_names`
     (`backend/app/notes.py`) turned all four away, so the notes show S2 and S3 instead of names. `resolve_owner`
     already strips "=Roop" from a tag; the name check does not.
   - **60 and 180 minutes:** each part names the speakers again, and the last part wins. A name on the participant
     list is accepted with no evidence check.
     - In the 180-minute meeting, parts 6 and 7 swapped Roop and Ravi. Part 8 happened to swap them back.
     - In the 60-minute meeting, part 3's swap was turned away only because it used the "S1=Ravi" form.
   - **So fixing the tag form alone would make things worse.** The 60-minute meeting would end with Roop and Ravi
     swapped, and every owner shown under the wrong name. The first part's names should win, or each part's pairing
     should need its evidence line.
4. **Qwen's own dates were wrong for 18 of the 23 dated tasks in run 09.** *Fixed for English, see run 14.*
   - The app's weekday check and its check against dates before the meeting fixed 16 of them (`bad_due` in the notes
     meta).
   - Two got through: in the 30-minute meeting "tomorrow" became 16 December, and in the 180-minute meeting "by
     Monday" became 4 January 2027. That is a Monday, so the weekday check lets it through.
   - After the checks, 2 of the 21 real tasks' dates are wrong; the other 2 of the 23 are the dashboard items.
   - "Tomorrow" was right 3 times out of 4.
5. **Tasks were repeated as decisions:** *Fixed, see run 15.* once in the 60-minute meeting and four times in the 180-minute meeting, e.g.
   "Meena will fix the search timeout…".
6. **Line references were left in the text,** e.g. "(ref: 6)" and "(1239)".
7. **One task was missed:** the invoice report in the 30-minute meeting.

## Fixes, tested on run 09's replies (run 12)

Four changes in `backend/app/notes.py`, with a unit test of the 3-hour meeting's case
(`test_long_meeting_parts_cannot_cite_rename_or_ask_beyond_their_bounds`):
- **"S1=Roop" tags are accepted** for speaker names, as they already were for owners.
- **The first name given for a speaker wins.** Each part of a long meeting names the speakers again, and the parts after
  the introductions guess.
- **A part's lines only.** When a part cites only lines it was never shown, those lines are replaced by the part's lines
  that best match the item; an item that matches none (under half of its words) is dropped. The owner check then reads
  the right line.
- **At most 5 open questions per meeting,** the later ones, as the prompt already asks of each part.

**How it was tested.** The app caches each model reply by its exact request, and these fixes do not change the
request. So running run 09's meetings again in Kaggle sent each reply Qwen had already given through the new code:
13 of 13 notes calls came from the cache, and no model was loaded. This tests the code apart from the model's own
variation.

**First version: drop any reference outside the part.** It fixed the names and the dashboard, but lost real tasks:

| Meeting | Speaker names | Tasks | Dashboard line | Open questions | Decisions | Items dropped |
|---|---|---|---|---|---|---|
| 5 min | all four, were none | 2 of 2 | a task, no owner: right | 2 | 1 | 0 |
| 30 min | all four, were none | 3 of 4, as before | not a task: right | 5 | 2 | 0 |
| 60 min | all four | **5 of 6**: the venue lost | not a task: right | 1 | 4 | 2 |
| 180 min | all four | **7 of 10**: hiring plan, data export and backup restore lost | **gone: right** | 5, were 24 | 6, were 9 | 8 |

Reading the lines those tasks cited (from the cache) showed why. Qwen noted these tasks correctly, with the right
owners, but gave line numbers it had never been shown: part 5 (lines 897–1136) cited 178, 280 and 344. The numbers are
guesses; the tasks are not.

**Second version, now in the code: replace a guessed line instead of dropping the item.** The Kaggle session stopped
before it could be replayed in full. It was checked on the five tasks above instead, with the cited lines read from the
cache. The meetings were rebuilt here from `make_text_cases.py`, merged into turns as the worker does; line 344, line 311
and all 8 part boundaries match Kaggle's. Run `12_wrong_refs_check.py`:

| Task | Qwen cited | Now cites | Owner |
|---|---|---|---|
| Book the venue (60 min, part 2) | 506–507 | 457, Ravi: "Yes, I'll book the venue…" | Ravi, kept |
| Prepare the hiring plan (180 min, part 3) | 1162 | 611–612, the ask and Priya's yes | Priya, kept |
| Review data export permissions (180, part 5) | 178–179 | 917–918 | Priya, kept |
| Check backup restore (180, part 5) | 280–281 | 1028–1029 | Meena, kept |
| Complete the dashboard (180, part 5) | 344, Meena's status line | 1134, Roop: "We need to complete the dashboard by Friday." | **none: right** |

Run 09's own replies cannot be replayed through the second version: they were in the stopped session's cache. So
whether the 3 decisions the first version dropped come back is not known. Run 13 tests the second version instead.

## The fixes, run live (run 13)

This ran in a new Kaggle session:
- Ollama 0.40.22 and `qwen3:32b-q4_K_M`, installed and downloaded again.
- Branch `self-hosted-llm` at b7872ad, with the run 12 changes applied as a patch (the sha256 of `notes.py` checked).
- The same settings as run 09.

The four long meetings went to Qwen again. The requests did not change: the tokens sent match run 09's exactly. Then
the app was put back to b7872ad's `notes.py` and the meetings were run again. All 13 notes calls came from the cache,
so the old code got the very replies the fixed code had.

| Meeting | Speaker names | Tasks | Owners | Dates, after checks | Decisions | Dashboard line | Open questions | Model time | Tokens in / out |
|---|---|---|---|---|---|---|---|---|---|
| 5 min | all four | 2 of 2 | 2 of 2 | 2 of 2 | 1 of 1 | not a task: right | 2 | 283.7 s, 126 s of it loading the model (Ollama's log) | 2,173 / 642 |
| 30 min | all four | 4 of 4 | 4 of 4 | 3 of 4: "tomorrow" became 16 Dec, as in run 09 | 2 of 2 | a task, no owner: right | 3 | 135.6 s | 8,393 / 1,102 |
| 60 min | all four | 6 of 6 | 6 of 6 | 6 of 6 | 3 of 3, plus 1 task repeated | not a task: right | 5 | 357.9 s | 17,375 / 3,095 |
| 180 min | all four | 10 of 10 | 10 of 10 | 10 of 10 | 4 of 4, plus 4 tasks repeated, 2 made up and the dashboard line | not a task: right | 5 | 930.0 s | 53,417 / 7,788 |

**The same replies through the old code.** Tasks, owner tags, dates, line references and decisions came out the same.
The names those tags stand for did not. Two things differed:
- **The 180-minute meeting's speaker names were all wrong:** S1 Ravi, S2 Priya, S3 Meena, S4 Roop, from the last part.
  `run_bench.py` scores the owners 2 of 10 (the two that Qwen gave as names), against 10 of 10 with the fixes.
- **Open questions:** 26 instead of 5 in the 180-minute meeting, and 7 instead of 5 in the 60-minute one.

**What the names show.** These come from Qwen's replies, in `13_model_replies_cache.json`:
- In the 180-minute meeting, parts 2, 5, 6 and 8 named speakers wrongly, and part 8 shifted all four.
- In the 60-minute meeting, part 3 swapped Roop and Ravi in the "S1=Ravi" form. The old code turned that away only
  because of the form.
- With the fixes, the first part's names won in both meetings.

**Not tested by this run:**
- **"S1=Roop" tags.** Qwen gave plain tags in the first part of every meeting, so that change was tested only by
  run 12.
- **"A part's lines only."** No item in any of the 11 parts of the 60- and 180-minute meetings cited a line outside its
  part (checked against the parts as `12_wrong_refs_check.py` builds them). Qwen also did not make the dashboard line a
  task in the 180-minute meeting. So this change had nothing to do; it rests on run 12's check.

The app sets no temperature, so Qwen samples, and each run is one sample.

**Still wrong, as none of the four changes touch them:**
- "Tomorrow" became 16 December in the 30-minute meeting, as in run 09. "By Monday" was right this time. *Fixed, see
  run 14.*
- Tasks were repeated as decisions: 1 in the 60-minute meeting and 4 in the 180-minute one. *Fixed, see run 15.* The
  180-minute meeting also had 2 made-up decisions and the dashboard line as a decision (*fixed, see run 16*).
- Open questions are still made up; the cap only limits how many.
- The grounding check is off when the notes language is fixed, so `low_support` is 0 throughout.

Line references were not left in the text this time.

## Dates worked out from the meeting date (run 14)

A deadline said as one day has one right date, so the app now works it out instead of checking Qwen's. This is
`_fix_due` in `backend/app/notes.py`, which replaces the weekday check:
- **"Today" and "tomorrow"** become the meeting day and the day after.
- **A bare weekday** ("Monday", "by Monday") becomes the first such day after the meeting. Before, any date on that
  weekday was kept, so "by Monday" could become 4 January 2027.
- **A longer weekday phrase** ("next Friday") still has to land on that weekday, or it gets no date and the page shows
  the words as said.

It was checked on every task date Qwen gave in runs 08, 09 and 13 that the answer keys have. The dashboard line is
left out, as it has no key. Run `14_due_check.py`:

| Replies | Dated tasks | Right as Qwen gave them | After the old check | After the new |
|---|---|---|---|---|
| Runs 08–09 | 29 | 9 | 26 | 28 |
| Run 13 | 22 | 5 | 21 | 22 |

Run 07's wrong date was also a "tomorrow" (the meeting day), which this now gives as the next day. That was not
replayed.

**Left then, fixed on 15 December:** the Hindi "सोमवार तक" (by Monday) from run 08. Qwen gave 7 December, before the
meeting, so the app dropped the date before it looked at the words, and the check read English words only. Now the words
come first, and Hindi and Telugu ones are read too, so it gets 14 December: 29 of the 29 in runs 08–09 are right, and
run 13 stays at 22 of 22. `14_due_check.txt` now holds this result.

## Decisions that repeat a task, dropped (run 15)

Qwen sometimes noted a task twice: as a task ("Fix the search timeout on the reports page", Meena, Thursday) and as a
decision ("Meena will fix the search timeout on the reports page by Thursday."). The app now drops such a decision when
both of these hold:
- it holds at least 80% of a task's words;
- it cites a line the task also cites.

The task keeps the owner and the date. The notes meta counts these as `repeats`, apart from `dropped`, so they do not
count toward asking the stronger model again.

**Choosing the rule.** In the saved notes, every repeat held all of its task's words and shared a line with it. No real
decision held more than half of a task's words. The one real decision on a task's line ("Release is moved to next
Tuesday…", beside "Update the release notes") held a quarter.

**Checked on the saved notes of runs 07, 08, 09 and 13** (run `15_decision_repeats_check.py`). 44 decisions became 34:
- All 10 dropped were repeats: 1 in each 60-minute meeting, and 4 in each 180-minute one.
- None of the 10 is in the answer keys.

The 180-minute meetings now have 5 decisions (run 09) and 7 (run 13) against 4 real ones.

**Still wrong:**
- The dashboard line as a decision, in both 180-minute meetings. It was not a task in run 13, so there was nothing for
  it to repeat. *Fixed, see run 16.*
- Run 13's 2 made-up decisions ("The team agreed to continue monitoring…").
- A repeat that cites other lines than its task is kept. None was seen.

## Decisions that state a deadline, dropped (run 16)

Both 180-minute meetings turned Roop's "We need to complete the dashboard by Friday." into the decision "The dashboard
needs to be completed by Friday." A deadline someone states is work, not something the group agreed. The app now drops
a decision whose text says "need to" or "needs to" and names a day: a weekday, "today" or "tomorrow". The notes meta
counts these as `deadlines`, which do not count toward asking the stronger model again.

**Choosing the rule.** It reads the decision's text, not the lines it cites. Run 13's dashboard decision cites Roop's
line, but run 09's cites Meena's status line 344, so a rule that read the lines would miss it. No real decision in the
saved notes says "need". A day alone is not enough: run 08's real "Release is moved to next Tuesday…" names one.

**Checked on the saved notes of runs 07, 08, 09 and 13** (run `15_decision_repeats_check.py`, which now applies both
rules). 44 decisions became 32:
- 10 were repeats (run 15), and 2 were the dashboard line, one in each 180-minute meeting.
- None of the 12 is in the answer keys.

The 180-minute meetings now have 4 decisions (run 09) and 6 (run 13) against 4 real ones.

**Still wrong:**
- In run 13 the dashboard deadline was not a task either, so now it is nowhere in the notes. The bench counts "not a
  task" as right, since nobody owns it, but the deadline is lost. *Fixed on 15 December: such a deadline moves to
  the key points. Replaying the saved notes gives the same decisions as above, and run 13's 180-minute meeting now
  has the dashboard line as a key point.*
- Run 13's 2 made-up decisions ("The team agreed to continue monitoring…").
- Only English: a deadline stated in another language stays a decision.

## Decisions nobody made (run 17)

Run 13's 3-hour meeting had 2 made-up decisions, both from part 4 of 8, where nothing was decided ("The team agreed to
continue monitoring the admin panel…"). Runs 09 and 13 sent Qwen3-32B 12 such parts. It left the list of decisions
empty in 3; in 7 it wrote a task or a deadline there, which the app's checks drop, in 1 the 2 made-up decisions, and in
1 "No specific decisions were made during this segment of the meeting."

**What is tested.** A new wording of the decisions rule in the app's instructions: a report of how work is going is not
a decision, and when nothing was decided the list stays empty. `bench/decisions_bench.py` sends the app's own requests
(the 13 of the long meetings are the same, byte for byte, as run 13's) with the old wording and with the new one.

**The pass mark, set before the run.** The new wording goes in only if both hold:
- it loses no more real decisions than the old one;
- it shows fewer made-up ones, and the old wording does show some. If it shows none either, this run can't tell.

## The checks of 15 December, on the saved notes (run 18)

Three changes to the notes' checks, replayed on the saved notes of runs 07, 08, 09 and 13 with each meeting's lines
numbered as the app numbers them (`18_checks_replay.py`). Run 17, the Kaggle run for the prompt fix in
`docs/STATUS.md`, has not run yet.

**Dates in the notes.** A date in the summary, a key point, a decision, a task or an open question must be said in the
lines it cites, or be a task's checked deadline. If it isn't, a date after a weekday is taken out ("by Wednesday,
January 14th" becomes "by Wednesday", as said), and any other is marked "check this". In runs 07, 09 and 13, 29 dates:
none taken out, 1 marked, "The quarterly review will be moved to January 14." in run 09's 30-minute meeting. The date
is right, but the decision cites two lines about other things.

**The transcript check for English notes.** With the notes language fixed, the check that an item's words are in the
lines it cites used to be off, and so was the date check. They now stay on when the meeting was heard in that
language. In the 11 meetings of runs 07, 09 and 13, 0 to 7 items a meeting are marked "check this": mostly key points
that sum up many lines ("Support ticket counts varied across features…"), and a few items that cite the wrong lines.
None of the 11 asks the stronger model again.

**Lines in another script.** Hindi or Telugu lines share no words with English notes, so both checks now leave out an
item whose lines are partly in another script. It matters when speech-to-text calls a mixed meeting English:

| Meeting, heard as English | Items | Without the rule | With it |
|---|---|---|---|
| Run 07, Hindi and English office move | 6 | 2 marked, stronger model asked again | none marked |
| Run 08, Hindi website relaunch | 11 | all 11 marked, 4 dates taken out or marked, asked again | none marked |
| Run 08, Telugu sales review | 8 | all 8 marked, 2 dates taken out or marked, asked again | none marked |
| Run 08, Telugu and English sprint planning | 9 | none marked | none marked |

**Still wrong:** Hindi written in Latin letters ("kal tak bhej dena") is still compared with English notes, and would be
marked. Month names and number words are English only. None of this has run on a new meeting.

## Window sizes (run 10)

`bench/ollama_bench.py sweep` sent one notes request per window size, using Ollama's `/api/chat` with `num_ctx` set
for each request:
- The request was the 180-minute meeting cut to 40% of the window.
- Output was limited to 256 tokens.
- The model loads again for each window size.

| Window | Prompt tokens | Read | Write | GPU memory, both | On GPU | Wall time, load included |
|---|---|---|---|---|---|---|
| 4,096 | 1,944 | 381 tok/s | 10.9 tok/s | 20.2 GiB | 100% | 75.3 s |
| 8,192 | 4,565 | 386 tok/s | 10.5 tok/s | 21.9 GiB | 100% | 85.8 s |
| 16,384 | 9,689 | 386 tok/s | 9.7 tok/s | 24.0 GiB | 100% | 103.3 s |
| 32,768 | 20,290 | 183 tok/s | 3.4 tok/s | 26.8 GiB | 96.7%: 64 of 65 layers | 229.8 s |

Loading took 44–52 s each time.

The model reports 64 layers, 8 key-value heads and key/value size 128 (`/api/show`). At f16 that is 256 KiB of cache per
token of window: 1, 2, 4 and 8 GiB for the windows above.

- **16,384 is the largest window that fits on 2× T4 with the default f16 cache.** It also holds the app's largest
  part: 7,624 prompt tokens plus up to 1,130 output tokens.
- **At 32,768, one layer goes to the CPU.** Each GPU had only 1.2–1.3 GiB left, and that one layer halves reading and
  cuts writing to a third. `OLLAMA_FLASH_ATTENTION=1` with `OLLAMA_KV_CACHE_TYPE=q8_0` would halve the cache; this was
  not tested.
- **The app's token estimate runs low for this text.** It planned 12,915 tokens and Qwen counted 20,290, 1.57 times as
  many. For the 30-minute meeting it estimated 5,126 and the call used 8,393. This text is full of numbers.
  - With `MAP_REDUCE_THRESHOLD_TOKENS=8192`, one call can reach about 13K real tokens.
  - That fits a 16,384 window, with room for the ~1,100 output tokens, but not an 8,192 one.
  - **Risk: the room left is only about 1,000–1,500 tokens.** If a call runs over, Ollama cuts the start of the prompt,
    which holds the app's instructions. The app's guard fails a call only when under half of the planned tokens were
    read, and it plans with bytes ÷ 4, which is below Qwen's count, so a small overflow would pass unnoticed. A
    threshold of about 6,000 leaves a safe margin.

## Several requests at once (run 11)

`bench/ollama_bench.py concurrent` sent n notes requests at once through the app's own call (`ai._call_openai`, output
limit 8,000). The requests were the 7 short meetings: runs 07–08 and the 5-minute one, with 1.2K–2.4K prompt tokens and
about 700 output tokens each. Each request gets a window of 4,096.

| At once | Server | Wall time | Each request | Output tokens | Writing speed, all requests together |
|---|---|---|---|---|---|
| 1, model loading included | 4 slots, f16 cache | 89.7 s | 89.7 s | 736 | 8.2 tok/s |
| 2 | 4 slots, f16 cache | 109.6 s | 104.5–109.6 s | 1,528 | 13.9 tok/s |
| 4 | 4 slots, f16 cache | 182.9 s | 124.0–182.9 s | 2,749 | 15.0 tok/s |
| 1, model loading included | 8 slots, 8-bit cache | 108.5 s | 108.5 s | 668 | 6.2 tok/s |
| 1 | 8 slots, 8-bit cache | 72.4 s | 72.4 s | 679 | 9.4 tok/s |
| 8 | 8 slots, 8-bit cache | 356.2 s | 243.6–356.2 s | 5,236 | 14.7 tok/s |

GPU memory, both GPUs together: 23.8 GiB with 4 slots and 23.6 GiB with 8.

- **Total writing speed tops out at about 15 tokens/s,** 1.6 times one request alone (9.4). Beyond 2 at once, more
  requests mostly make each one wait longer: with 8 at once, each took 4 to 6 minutes.
- **The 8-bit cache with flash attention works on the T4s.** Eight windows of 4,096 fit in 4.25 GiB with all 65
  layers on GPU. A single request wrote 9.4 tokens/s, start to finish. There is no f16 figure measured the same way to
  compare it with.
- **Two long-meeting parts at once (computed, not tested).** The parts need up to about 8,750 tokens of window
  each. So with the f16 cache, the 16,384 that fits gives one request at a time. The 8-bit cache holds 2 × 16,384 in
  the same 4.25 GiB, so the settings below should serve two parts or meetings at once, for example with 2 workers
  (`docker compose up -d --scale worker=2`):

  ```
  OLLAMA_CONTEXT_LENGTH=16384 OLLAMA_NUM_PARALLEL=2 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0
  ```
- **The app sends a long meeting's parts one after another** (`notes.extract`). Parallel slots help when several
  meetings are processed at once, not one long meeting.

## Capacity and cost

**This section is computed from runs 09 and 11, not measured.** It covers notes only: speech-to-text was not run in
Kaggle.

| | Value |
|---|---|
| Model time per meeting-minute, 30–180-minute meetings, 1 at a time | 4.4–4.8 s, so about 4.6 s |
| Notes for a 60-minute meeting on an idle server | about 5 minutes: 3 parts, one after another |
| Notes for a 180-minute meeting | about 13.6 minutes: 8 parts |
| Meeting-hours of notes per server-hour, 1 at a time | about 13 |
| Tokens per meeting-hour, in Qwen's count | 16,900–17,600 in and 2,200–2,400 out |

Here a "server" is the 2× T4 machine used here. The tokens figure comes from the 60- and 180-minute meetings.

**Assumption, not a measurement:** each employee records 1 hour of meetings per working day.

| Employees | Meeting-hours a day | Server-hours a day, 1 at a time | Servers for an 8-hour day |
|---|---|---|---|
| 10 | 10 | 0.8 | 1, mostly idle |
| 100 | 100 | 7.7 | 1, busy all day; notes wait at peak times |
| 1,000 | 1,000 | 77 | about 10, or about 4 running round the clock |

This is an upper bound:
- **Each recording is counted once per person.** A meeting is recorded once, however many attend, so divide by the
  average number of attendees. At 4 per meeting, 1,000 employees make 250 meeting-hours a day: about 19 server-hours,
  or 3 servers for an 8-hour day.
- **Serving 2 at once raised throughput about 1.5 times** in run 11 (13.9 tokens/s against 9.4). That cuts these
  figures by a third. Long meetings fit only 2 at once, and only with the 8-bit cache, so going beyond that does not
  apply to them; 2 at once with 16,384 windows was not tested.
- **Each meeting's notes then take longer,** and meetings at peak times wait in the queue.

**Cost:**
- **Your own GPU server:** server-hours a day × your host's hourly price for a machine that holds the model. That is
  2× T4 here, or one GPU with at least 24 GB. No prices were looked up for this report.
- **Kaggle:** its GPUs are free within a weekly quota. They suit testing like this, not serving the app.
- **A paid API:** about 17,000 input and 2,300 output tokens per meeting-hour, times that API's per-token prices. Other
  models count tokens differently. About 900 of each call's input tokens are the app's fixed instructions, which many
  APIs bill at a lower cached rate.

## Not done yet

- **Speech-to-text in Kaggle.** Every run used given transcripts.
- **Other model sizes** (8B, 14B, R1-Distill). They need downloads, which the rules for this work ask to avoid.
- **A 32,768 window with the 8-bit cache.** Run 11 showed that the cache setting works on T4.
- **The rest of "What went wrong in the notes":** made-up decisions and open questions, and line references in the
  text. The grounding check for a fixed notes language: see run 18.
- **Repeated live runs of the 180-minute meeting,** to see how often Qwen cites lines from other parts or makes the
  dashboard line a task. Run 13 is one sample, and it did neither.

## Files

- `01`–`05_*.json`: each run as received, with its timing.
- `06_tokens_per_language.json`: the texts, counts and model figures behind finding 8.
- `07_app_bench_qwen3-32b.md` and `.json`: `run_bench.py`'s report and scores, as written in Kaggle.
- `07_app_bench_notes.json`: for each meeting, the notes the app saved and the owners and dates the model first gave.
- `08_languages_qwen3-32b.md` and `.json`, and `09_long_meetings_qwen3-32b.md` and `.json`: `run_bench.py`'s reports
  and scores.
- `08_languages_notes.json` and `09_long_meetings_notes.json`: the notes the app saved, its checks, and each notes
  call's tokens and time.
- `08_09_model_replies_extract.json`: Qwen's own replies for runs 08–09, before the app's checks. It holds the speaker
  tags, tasks with owners and dates, decisions, and counts.
- `10_window_sweep.jsonl`, `11_concurrency_4_slots.jsonl` and `11_concurrency_8_slots_q8.jsonl`: the scripts' output
  lines, as written in Kaggle.
- `10_11_ollama_log_lines.txt`: Ollama's settings, layer placement and cache size for each server start.
- `12_replay_first_fix.json`: run 12's replay, as printed in the Kaggle console: each meeting's names, checks and
  tasks, and the lines the wrongly cited tasks pointed to.
- `12_wrong_refs_check.py` and `.txt`: the second version applied to those tasks, and its output.
- `13_long_meetings_fixed_live.md` and `.json`: `run_bench.py`'s report and scores with the fixes.
- `13_long_meetings_fixed_live_notes.json`: the notes the app saved with the fixes, its checks, and each call's tokens
  and time.
- `13_long_meetings_old_code_replay.md` and `.json`: the same replies through the old code.
- `13_old_code_replay_notes.json`: the old code's notes for those replies, as printed in the Kaggle console.
- `13_model_replies_cache.json`: Qwen's 13 replies as the app cached them, with their cache keys. A later change to
  the notes code can be tested on these.
- `14_due_check.py` and `.txt`: Qwen's task dates from runs 08, 09 and 13 through the old and new date checks, and its
  output.
- `15_decision_repeats_check.py` and `.txt`: the saved notes of runs 07, 08, 09 and 13 with repeated tasks (run 15)
  and stated deadlines (run 16) dropped from the decisions, and repeated tasks dropped from the key points
  (15 December, see `docs/STATUS.md`), and its output.
- `17_run.py` and `17_plan.json`: what run 17 does in the notebook, and which cases it asks (no results yet). Its
  `cases.diff` is the change to `bench/make_text_cases.py` that came with these files
- `17_notes_prompt.diff`: the new decisions rule as a change to `backend/app/notes.py`, ready to apply with
  `git apply` if run 17 passes. Not applied: the app still has the old rule.
- `18_checks_replay.py` and `.txt`: the saved notes of runs 07, 08, 09 and 13 through the checks of 15 December
  (run 18), and its output.
