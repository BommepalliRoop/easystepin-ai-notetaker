# Architecture

```mermaid
flowchart LR
  subgraph Sources
    CAL[Outlook / Google calendars] -->|sync every 10 min| W
    BOT[Recall.ai bot in Teams / Meet / Zoom] -->|signed webhook| API
    UP[Browser upload] --> API
  end
  API[FastAPI: API + UI] -->|jobs| PG[(Postgres 16 + pgvector:<br/>data, job queue, vectors, full-text)]
  W[Workers, N replicas] -->|SKIP LOCKED claim| PG
  W --> FF[ffmpeg: transcode + trim silence]
  FF --> STT[STT: AssemblyAI / Deepgram / Sarvam / Whisper-compatible]
  W --> GW[LLM gateway: Claude, GPT, Gemini, DeepSeek, Qwen, Mistral, Groq, OpenRouter, self-hosted]
  W --> EMB[Local multilingual embeddings]
  W --> SMTP[Email sharing]
  API --> GW
  FS[(Audio volume or object storage)] --- W
  FS --- API
```

Two processes from one image. The **API** serves the React UI and JSON endpoints. **Workers** run all slow work
from a Postgres job queue (`SELECT … FOR UPDATE SKIP LOCKED`): no Redis, no broker, and jobs commit
atomically with the data they produce. Add workers to scale processing.

## What happens when something fails

| Failure | Behaviour | Test |
|---|---|---|
| A worker crashes or is killed mid-job | Its advisory lock disappears with its connection; another worker picks the job up within about a minute. A slow job keeps its lock, so it is never run twice | `test_dead_worker_is_detected_but_a_slow_one_is_left_alone` |
| The app is updated, so workers are asked to stop | Each finishes the job in hand first (up to 10 minutes) | `test_stopped_worker_finishes_its_job_first` |
| A connection drops during an upload | Recordings are sent in 4 MB pieces. The browser asks how much arrived and goes on from there | `test_interrupted_upload_continues_where_it_stopped` |
| A job raises an error | 3 attempts with backoff, then the meeting is marked failed with the reason and a **Process again** button | same test: a job on its last attempt is marked failed |
| A webhook arrives twice, late or out of order | Ignored once the recording is in; speech-to-text is billed once | `test_repeated_and_late_webhooks_bill_once` |
| A webhook never arrives | A check every 10 minutes asks Recall.ai directly; after 12 hours without a recording the meeting is marked failed | `test_lost_webhook_is_recovered_and_no_show_is_reported` |
| The speech-to-text provider is down | Switches to the other provider when its key is set | `test_speech_provider_outage_switches_to_the_other` |
| The cheap model's notes fail validation | Escalates to the stronger model | `test_escalates_when_cheap_model_output_fails_validation` |
| Someone's calendar access is revoked (changed password, removed permission) | Their connection is cleared, the app shows a warning and they get one email with a reconnect button. A temporary provider error does not disconnect anyone | `test_revoked_calendar_is_reported_instead_of_silently_never_joining` |
| Two people change action items at once | Each change locks the meeting row; a change to a task that has since been reworded is refused, not applied to the wrong one | `test_two_people_editing_tasks_at_once_keep_both_changes` |
| Several workers run | Periodic jobs are queued once per interval, not once per worker | `test_periodic_jobs_run_once_however_many_workers` |

## What Recall.ai does, and what it does not

The brief rules out wrapping a commercial meeting assistant. Recall.ai is infrastructure, not an assistant: it joins
the call and hands back the raw recording and the list of display names. Booking, consent text, speech-to-text,
speaker naming, notes, validation, search, Q&A, access control and the interface are ours. It sits behind a few
functions in `integrations.py`, and uploaded recordings never touch it.

## Pipeline for one meeting

0. **Booking.** Calendar sync sends one bot per meeting, not per attendee. Links are reduced to a meeting key
   (passcodes and other per-invitee parameters are ignored), and a Postgres advisory lock on that key stops
   simultaneous syncs from booking twice. Other attendees attach to the same record. The bot moves when the
   meeting moves and is cancelled when nobody wants the recording. Changes arrive with the 10-minute sync.
1. **Capture.** The bot posts the consent message in the meeting chat on joining and uploads the recording
   when the call ends (webhook, verified with the Svix signature). Uploads require a consent attestation. They arrive
   in pieces and are written to disk once, so size and sign-in are checked before anything is stored.
2. **Deduplicate.** sha256 of the file; an identical recording reuses its transcript at zero cost.
3. **Prepare audio.** ffmpeg converts to 16 kHz mono Opus (24 kbps, about 10 MB per hour) and removes silences
   longer than 2 s. An offset map restores original timestamps, so the player and citations still line up.
4. **Transcribe** with diarization and language detection (`language=multi` handles Hindi-English
   code-switching). Optional PII masking before anything is stored.
5. **Compact.** Consecutive turns by the same speaker are merged. The LLM sees `id|S1=Name|mm:ss|text`
   lines with fillers and stutters stripped (the stored transcript keeps them).
6. **Extract.** One structured-output call returns title, summary, key points, decisions, action items,
   open questions and speaker names, each item carrying the ids of the lines it is based on.
7. **Validate in code.**
   - Items citing nonexistent lines are dropped.
   - Items with weak word overlap with their cited lines are marked "check this". Words are split correctly in
     Hindi, Telugu and other Indic scripts (`text.py`); a plain `\w` cuts them apart and would disable this check.
   - Owners must resolve to a speaker or a participant.
   - Due dates must fall in a plausible window after the meeting.
   - Duplicates are removed.
   - Speaker names are accepted only when the cited line contains the name.
8. **Escalate** to the stronger model only when validation fails badly: at least 2 problems, making up more
   than 30% of items.
9. **Index** 900-character windows plus the summary for search, then share by policy.

Meetings longer than about 90K tokens (6+ hours) are split and merged (map-reduce). Shorter meetings go in one
call, because a single pass sees cross-references that chunking would lose.

## AI engineering

| Technique | Implementation | Effect |
|---|---|---|
| Token optimisation | Turn merging, compact line format, filler removal, short ids instead of timestamps in citations | An estimated 50% fewer transcript tokens than raw JSON segments (the benchmark measures it) |
| One call instead of four | All note sections in a single structured call | Transcript sent once, not four times |
| Model routing | Haiku 5.5 for extraction and Q&A; Sonnet 5.5 only when validation fails | Expensive model on about 10% of meetings |
| Prompt caching | Static 950-token system prompt marked `cache_control`; for Q&A, the whole transcript is a cached block, so follow-up questions read it at about 10% of the price | Lower cost and latency on repeat calls |
| Local response cache | Exact-match cache (sha256 of the full request) for re-runs, reprocessing and translations; purged after 30 days | Repeat work costs $0 |
| Context optimisation | Q&A on one meeting sends the full transcript (under 30K tokens); across meetings it sends the 8 best passages from access-filtered hybrid search, with every line labelled so a source link opens the exact line | Small prompts that still contain the answer |
| Effort control | `effort: low` for extraction | Fewer thinking tokens |
| Batch processing | Org policy "Economy": notes go through the Anthropic Message Batches API at 50% off; a poll job finishes them. Claude only: with another provider, notes are written at once at the normal price | Half price for non-urgent meetings |
| Hybrid, self-hosted, any provider | Every model is a `provider:model` setting: Claude, OpenAI, Gemini, DeepSeek, Qwen, Mistral, Groq or OpenRouter, each with its own key, or `openai:` with a server of your own (vLLM, Ollama). Each organisation's admin can choose a provider and enter its own key (Admin, AI provider); it is checked with a small call before it is kept, encrypted. Services differ in what they accept, so a refused JSON schema or output-limit name is tried once the other way, and every reply is bent into the expected shape. Embeddings run locally. Whisper-compatible STT can be self-hosted | No lock-in; each company can pay its own AI bill and choose where its transcripts go |
| Observability | Every AI call (LLM, STT, cache hit) is written to `ai_usage` with tokens, cache reads and writes, latency, cost, task and meeting. Shown on the admin page and used by the benchmark | Cost per meeting-hour is measured, not guessed |

## Search and Q&A

Access control is applied **inside SQL before ranking**, so a user never retrieves another user's meeting,
even indirectly through an answer. Vector similarity (pgvector, 384-dimensional multilingual MiniLM, run
locally) and Postgres full-text search are merged with reciprocal rank fusion. Q&A citations are checked
against the keys actually given to the model; invented ones are stripped from the answer.

## Data model (main tables)

`orgs` (policy JSON) · `users` (role, active, encrypted refresh token) · `meetings` (status, notes JSON,
speaker map, consent record) · `meeting_access` (email, role: owner/editor/viewer) · `segments` ·
`chunks` (vector + generated tsvector) · `jobs` · `ai_usage` · `llm_cache` · `calendar_events` · `audit_log`.

Alembic migrations run when the API or a worker starts, in one transaction behind an advisory lock. A test fails if
`models.py` changes without a migration.

## Features beyond the brief

- **Still open from last time:** a meeting shows unfinished action items from the previous one in its series. Plain
  SQL, so no AI cost. A title like "1:1" is matched only when the same people are involved.
- **Uninvited guests:** the owner sees who joined without an invite and can share in one step. Names never grant access.
- **Export:** Word with transcript and source times (`export.py`), print or PDF through the browser, and Markdown.

## Scaling

| Load | Shape |
|---|---|
| 100 employees (about 650 meeting-hours a month) | 1 VM running API + 1 worker, managed Postgres |
| 1,000 employees (about 6,500 meeting-hours) | 2 API + 3-4 workers, 8-vCPU Postgres with HA |

A worker spends most of a meeting waiting on STT. Audio prep is ffmpeg at about 100× real time. Each worker
handles roughly 30-60 meeting-hours per hour. Move audio to S3-compatible storage before running more than
one host (see DEPLOYMENT).
