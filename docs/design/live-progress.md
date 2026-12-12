# Live progress while a meeting is processed

Approved by the team on 2026-12-12.

## Why
In the finale, judges upload 10 recordings and wait. Today the meeting page only says "Creating your notes",
so nobody can tell whether it is working, stuck, or how far along it is.

## Goals
- Show each step as it happens, with how long each took and a running timer on the current one.
- Say when a recording is waiting behind others, and how many are ahead.
- Show what saved money: silence removed, transcript reused from an identical recording.
- On failure, mark the step that failed, with the reason and "Process again".
- The meeting list shows the current step instead of "Processing".

## Non-goals
- No time estimate until real provider speeds are measured (a wrong estimate is worse than a timer).
- No push channel: the pages already refresh every 4-5 s while a meeting is processed.

## Approaches
1. **Chosen:** the worker records each step and when it started in one new field on the meeting.
2. Guess the step from existing data: can't tell "preparing audio" from "transcribing".
3. Push updates to the browser instantly: extra machinery for no visible gain over a 4-second refresh.

## Steps
Upload: Uploaded, Waiting in line (with how many are ahead, or "Next in line"), Preparing audio, Transcribing, Writing notes, Ready.
Notetaker meetings start with Scheduled, Recording and Fetching the recording. Fetching starts only once the call has ended,
and "Stop recording" goes away then.
Special cases:
- Identical recording: "Transcript reused from an identical recording, no charge".
- Process again: "Transcript kept from before, no charge"; only the notes are written again.
- A step that failed and will be tried again: "That didn't work. Trying again at 10:55", with no timer running.
- A step that failed for good: marked in coral with "Stopped here", the reason below, and "Process again".
- Economy mode: "Notes can take a few hours".
- A notetaker that was never let in: Recording is marked as where it stopped, not ticked off.
- Nobody spoke: straight to Ready.
- An upload without a title is called by its file name until the notes suggest one.

## Left to the builder
Field shape, wording, and how the timer and queue position are computed.
