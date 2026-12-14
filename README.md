# EasyStepIn Notes

An AI meeting notetaker for EasyStepIn. It joins Teams, Google Meet and Zoom calls (or takes an uploaded
recording), transcribes with speaker labels, and produces a summary, decisions, action items with owners and
due dates, key points and open questions. **Every item links to the exact transcript line it came from**, and
anything the transcript doesn't support is removed before anyone sees it.

| Brief requirement | Where |
|---|---|
| Teams / Meet / Zoom, automated joining and recording with consent | Recall.ai bot posts a consent message on joining; uploads require an explicit consent attestation (`integrations.py`, `worker.py`) |
| One notetaker per meeting | However many attendees turn recording on, one bot joins and everyone invited shares one record; late invitees, reschedules and cancellations follow the calendar (`worker.py`) |
| Transcription with speaker identification | AssemblyAI STT 3.7, Deepgram Nova-3 or Sarvam Saaras (Indian languages), with diarization; names come from the meeting itself, or from speech only with evidence (`stt.py`, `notes.py`) |
| Summaries, key points, action items (owner + deadline), decisions | One structured LLM call, then grounding validation in code (`notes.py`) |
| Multilingual | STT auto-detects language and code-switching (Hindi-English); multilingual embeddings; notes in the meeting language or a fixed one; on-demand translation |
| History, search, AI Q&A | Hybrid search (pgvector + Postgres full-text, fused with RRF) filtered by access rights; Q&A with validated citations (`search.py`) |
| Automated sharing | Notes emailed to owner or participants by policy; per-meeting sharing with viewer/editor roles |
| **Beyond the brief:** still open from last time | Each meeting shows unfinished tasks from the previous one in its series, for the same group of people, at no AI cost |
| **Beyond the brief:** uninvited guests | The owner sees who joined without an invite and can share in one step. A display name never grants access |
| **Beyond the brief:** who spoke when | Each meeting opens with a timeline of speakers, with every decision and task pinned to the moment it was said. Selecting one jumps to that line |
| **Beyond the brief:** tasks stay current | Tick off, reassign or correct tasks on the meeting or in My tasks. People with view access can tick off only their own |
| **Beyond the brief:** live progress | While a recording is processed, its page shows each step as it happens: how many recordings are ahead, how much silence was removed, how long each step took, and where it stopped if it failed |
| **Beyond the brief:** listen along | The transcript follows the recording as it plays, in a player in EasyStepIn colours with 1×, 1.5× and 2× speed. Scroll away and one button brings you back to the line being played |
| **Beyond the brief:** home overview | The meeting list opens with what's ahead: tasks due within a week (ticked off in place), meetings that couldn't be processed, and today's meetings with their notetaker switch. Each meeting in the list shows who spoke, in their timeline colours |
| **Beyond the brief:** dark mode | Follows the computer's setting, in deep EasyStepIn navy with the blue band kept. Every text colour meets WCAG AA in both modes, checked by a test (`test_contrast.py`); printing stays light |
| **Beyond the brief:** keyboard shortcuts | `/` searches, `k` plays or pauses, `←` and `→` skip 5 seconds, `Esc` closes the form you opened, `?` lists them. Keys wait while you type |
| **Beyond the brief:** export | Word (with transcript and source times), print or PDF, and Markdown |
| **Beyond the brief:** company terms | Admins list product, project and people's names once, so they are heard and spelled right |
| **Beyond the brief:** honest about bad audio | Warns when a recording was hard to hear, refuses files without sound, says why a notetaker couldn't record, and lets the owner transcribe again in another language |
| Calendar integration and scheduling | Microsoft Graph and Google Calendar sync; pick meetings to record; schedule Teams/Meet meetings |
| SSO, RBAC, admin | Microsoft Entra ID and Google OIDC; org admin/member; meeting owner/editor/viewer; admin console |
| Retention and privacy | Per-org audio and transcript retention, PII masking, external-sharing switch, audit log |
| Hybrid and self-hosted models, provider independence | Claude, GPT, Gemini, DeepSeek, Qwen, Mistral, Groq, OpenRouter or a model you host, chosen in `.env`. Each company's admin can also use its own provider and key (Admin, AI provider), checked when saved and stored encrypted (`ai.py`) |
| Token optimisation, routing, caching, batch, observability | See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#ai-engineering) |
| EasyStepIn branding | Official logo, colours and font in the app, emails, Word export and print; works on phones |
| Cost analysis | [docs/COST_ANALYSIS.md](docs/COST_ANALYSIS.md) |

## Try it in two minutes (no API keys)

Needs Python 3.12, Node 24 and ffmpeg.

```bash
uv venv -p 3.12 .venv && uv pip install -r pyproject.toml --extra dev --extra local-embeddings
```

```bash
npm --prefix web ci && npm --prefix web run build
```

```bash
.venv/bin/python scripts/demo.py
```

Open http://localhost:8000, sign in as `aman@example.com` and upload `bench/samples/release_review.wav`.
The demo replaces speech-to-text and the LLM with canned output for that sample, so everything else
(audio prep, validation, search, permissions, the UI) runs for real. Costs on the admin page are not real.
Its data is kept in `~/.cache/easystepin-notes-demo`; delete that folder to start again.

## Run for real

Copy `.env.example` to `.env`, fill in the keys, check them with the command below, then `docker compose up -d --build`.

```bash
.venv/bin/python scripts/check_keys.py
```

It makes one free call per service, says what is wrong or missing, and never shows a key.
Full steps: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Tests and benchmark

```bash
.venv/bin/python -m pytest -q
```

The suite runs against a real embedded Postgres with pgvector, real ffmpeg, and fake AI providers. It covers
the full pipeline, access control across users and organisations, escalation, retention, consent, CSRF and
admin guards. [docs/SCENARIOS.md](docs/SCENARIOS.md) lists what can go right and wrong, what the app does, and the test for each.

```bash
.venv/bin/python bench/run_bench.py --baseline
```

Runs every recording in `bench/samples` that has a `.ref.json` reference through the real providers in `.env`.
The three bundled meetings are synthetic voices: a short review, a planning call full of traps (a rejected idea, a joke
promise, corrected dates) and a Hindi-English call. They catch regressions; accuracy claims need real recordings.
`scripts/sarvam_check.py` makes one real Sarvam call on the Hindi-English sample and prints the transcript.
The benchmark reports WER, speaker accuracy, action-item and decision precision/recall, owner and due-date accuracy,
items removed as unsupported, tokens, cost and time, plus the naive baseline for before/after.
Add `--noise 10` to mix in background noise (20 = quiet office, 5 = very loud).
`python bench/cost_model.py --from bench/results/<file>.json` turns those measurements into monthly costs.

```bash
.venv/bin/python bench/load_test.py --meetings 50 --workers 4 --users 20
```

Measures our own throughput and reliability under concurrent load with instant fake providers. On an 8-core
laptop (2026-12-11): 50 of 50 meetings processed in 9.5 s, 1,380 API requests with no errors, 61 ms p95.
**That excludes speech-to-text, LLM and embedding time**, so it is not the end-to-end speed of a real meeting.

## Layout

```
backend/app/   config, models, ai (LLM gateway), stt, notes, search, security, integrations, worker, main (API)
backend/tests/ end-to-end and unit tests
bench/         benchmark harness, sample meeting, cost model
web/src/       React UI (brand tokens at the top of styles.css)
scripts/       demo.py (needs no keys), check_keys.py, sarvam_check.py
docs/          scenarios, architecture, security, cost analysis, deployment, research notes (docs/RESEARCH.md),
               third-party licences and services (docs/THIRD_PARTY.md), team contributions (docs/CONTRIBUTIONS.md)
```

## Status

Verified offline: the whole pipeline, API, permissions and UI (tests plus the demo). Verified live: one Sarvam call on the
made-up Hindi-English sample (docs/RESEARCH.md). **Not yet run live**, because that needs your keys: an AI provider (Anthropic by default), AssemblyAI,
Deepgram, Recall.ai, Microsoft Graph, Google Calendar and SMTP. Those adapters follow each provider's documented API; run the
benchmark and one real meeting per platform before the finale.
