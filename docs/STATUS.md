# Where the work stands (15 December 2026)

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
copied back through the notebook console. The Kaggle session is stopped now.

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

## Fixed in the notes (runs 12–16, all on branch `self-hosted-llm`)

- Long meetings: speaker names first-wins and `S1=Roop` tags, line references kept inside their part, at most
  5 open questions.
- Dates: "today", "tomorrow" and a bare weekday are worked out from the meeting date.
- Decisions: a decision that only repeats a task is dropped (run 15), and so is one that only states a deadline (run 16).

## Still wrong

- Hindi and Telugu deadline words: the date check reads English only.
- Made-up decisions (2 in run 13's 3-hour meeting) and made-up open questions (capped, not stopped). A prompt fix for
  the decisions is written but not in git: it is an uncommitted change to `backend/app/notes.py` on the development
  Mac, not on GitHub. Kaggle run 17, to measure it, has been queued since 14 December.
- The grounding check is off when the notes language is fixed.
- If the model didn't make a stated deadline a task, it is now nowhere in the notes.
- The 3-hour meeting was run live only twice; repeated runs would show how stable it is.
- Notes emailed through Microsoft Graph: if Graph refuses `Mail.Send` (for example for someone who signed in before it
  was added), the email job retries three times and then drops the email without telling anyone. There is no fallback
  to SMTP.

## Branches

| Branch | What | State |
|---|---|---|
| `self-hosted-llm` | Any AI provider, or a self-hosted AI server an admin picks from `OWN_AI_SERVERS`; Qwen3-32B benchmarks, the notes fixes above, home page, shortcuts, dark mode | Pull request #1 into `main`, 124 tests pass |
| `teams-recordings` | Teams meetings without Recall.ai: Teams' own recording and transcript, through Microsoft Graph | 2 commits, 125 tests pass, no pull request |
| `claude/meet-recordings-a9613c` | The same for Google Meet, through the Meet REST API and Drive | 2 commits, 125 tests pass, no pull request |
| `claude/zoom-recordings-2b1dac` | The same for Zoom cloud recordings, through a Server-to-Server OAuth app | 2 commits, 125 tests pass, no pull request |
| `meeting-recordings` | The three above merged together, on top of `self-hosted-llm`, and notes emailed from the sender's own Microsoft mailbox (`Mail.Send`) | Pull request #2 into `self-hosted-llm`, 132 tests pass, the web app builds |

The three recording branches are cut from `self-hosted-llm`; `meeting-recordings` combines them. Why they exist:
the owner didn't want to depend on Recall.ai, a paid bot service. Instead, the meeting platform records the meeting
itself and the app downloads the recording afterwards. The limits:
- someone has to record, by hand or with the platform's auto-record option;
- only the organiser's recording can be fetched;
- an admin must approve the new permissions.

None of the three has been tried against a real account yet. Microsoft's app registration ("EasyStepIn AI Notetaker") is
made, its keys are in `.env`, and admin consent for its permissions was asked for on 14 December. Google and Zoom have no
keys yet. Their research and merge notes are in `docs/handover/`.

**Merging them:** done in `meeting-recordings`. Merge pull request #1 first, then `meeting-recordings`. In the merge:
- `download()` takes a `headers` dict.
- All three book a meeting with no bot the same way, with the consent `platform_recording_notice`.
- Teams' check, and "Process again", fetch only Teams meetings; a test covers this, as Meet and Zoom have checks of their own.

The handover notes in `docs/handover/` were written before the merge.

## Next steps

1. Merge pull request #1, then change pull request #2's base to `main` and merge it. (Deleting `self-hosted-llm` after
   the first merge makes GitHub change the base by itself.)
2. Microsoft: once the admin has approved the permissions and turned on recording and transcription in the Teams meeting
   policy, try one real recorded Teams meeting. To try it before a server exists, run the app locally with
   `BASE_URL=http://localhost:8000` and add `http://localhost:8000/auth/callback/microsoft` as a second redirect.
   Google and Zoom: make their apps and add the keys.
3. Put the app online at `notes.easystepin.com`. A server costs money, so the owner approves it first. The local `.env`
   has the server keys (`SECRET_KEY`, `FERNET_KEY`, `POSTGRES_PASSWORD`), and the app's production start-up checks pass
   with it. It has no AI key: an admin picks the AI under Admin, AI provider.
4. Decide where the model runs for real use: a GPU server of the company's own, or a hosted provider.
5. Work through "Still wrong" above.
