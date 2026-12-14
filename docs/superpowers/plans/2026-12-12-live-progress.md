# Live Progress Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show each processing step of a meeting, live, on the meeting page and in the meeting list.

**Architecture:** The worker appends `[step, started_at]` to a new `meetings.progress` JSON field and commits at each
step, so the API can return it while the job runs. The pages already refresh every 4-5 s while a meeting is processed.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic, Postgres JSONB, React 19, plain CSS.

**Spec:** `docs/superpowers/specs/2026-12-12-live-progress-design.md`

## Global Constraints

- No time estimate. Done steps show how long they took; the current one shows a running timer.
- Copy: "Waiting in line", "2 recordings ahead of this one", "Transcript reused from an identical recording, no charge",
  "Economy mode: notes can take a few hours", "You can leave this page. The meeting list shows when it's done."
- A test fails if `models.py` changes without a migration.
- Never colour alone: each step has a mark and a text state for screen readers.

## Review Focus

- Reprocessing a failed or finished meeting must start a fresh list of steps, not append to the old one.
- A meeting whose transcript already exists (Process again after a notes failure) skips straight to "Writing notes".
- The browser's clock can differ from the server's: timers are computed against the server's `now`.
- Jobs of other companies count towards "ahead", but only as a number: nothing else about them is returned.
- A failed meeting marks the last recorded step as the one that failed.

---

### Task 1: Record the steps

**Files:** Modify `backend/app/models.py` (Meeting), `backend/app/worker.py` (`_process`, `transcribe_meeting`, `finalize`),
`backend/app/main.py` (`_meeting_row`, `get_meeting`). Create `backend/app/migrations/versions/0003_meeting_progress.py`.
Test: `backend/tests/test_api.py`.

**Interfaces:**
- Produces: `Meeting.progress: dict | None` = `{"steps": [[name, iso]], "audio_s": float, "speech_s": float, "reused": bool, "economy": bool}`,
  names `preparing | transcribing | notes | ready`; `worker.step(db, m, name, **facts) -> None` (appends, merges facts, commits).
- API: list rows gain `"step": str | None` (last step name); `GET /api/meetings/{id}` gains `"progress"`, `"ahead": int | None`
  (queued `process_meeting` jobs before this meeting's own, only while it is queued) and `"now"` (server time, ISO).

- [ ] Write `test_progress_shows_each_step_while_it_happens`: while STT runs, the API shows step `transcribing` on the
  meeting and in the list; afterwards steps are `preparing, transcribing, notes, ready` in time order, `audio_s` is 12 and
  `speech_s` is less; a second identical upload has `reused` and no `transcribing`; with two others queued first, `ahead == 2`;
  a meeting whose STT fails on its last attempt is `failed` with `transcribing` as its last step; Process again starts a new list.
- [ ] Run it: fails (no `progress`).
- [ ] Implement; `_process` resets `progress` to `{"steps": []}` before the first step.
- [ ] Run the whole suite: passes, including the migration check.

### Task 2: Show the steps

**Files:** Create `web/src/Progress.tsx`; modify `web/src/MeetingView.tsx` (replace the "Creating your notes" panel,
show the steps above the error on a failed meeting without notes), `web/src/Meetings.tsx` (`Status` shows the step),
`web/src/styles.css`.

**Interfaces:** Consumes Task 1's API fields. Produces `export default function Progress({ m }: { m: ProgressMeeting })`
and `export const stepLabel(step: string | null, status: string): string`.

- [ ] Build the component: an ordered list (Uploaded, Waiting in line when `ahead > 0`, Preparing audio, Transcribing,
  Writing notes, Ready); notetaker meetings start with Notetaker scheduled and Recording.
- [ ] `npm --prefix web run build` passes.
- [ ] Check in the browser at 1280 px and 375 px: queued with others ahead, each step, reused, failed, ready.
