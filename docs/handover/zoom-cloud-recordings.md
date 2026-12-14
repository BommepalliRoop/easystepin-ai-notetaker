# Zoom cloud recordings without Recall.ai: research and hand-over (session: zoom-recordings)

Branch: `claude/zoom-recordings-2b1dac` (cut from `self-hosted-llm`), commits 74960eb and 7c6a292.

## What Zoom's docs say (read 2026-12-13)

- Token, Server-to-Server OAuth (developers.zoom.us/docs/internal-apps/s2s-oauth): `POST https://zoom.us/oauth/token` with
  form fields `grant_type=account_credentials`, `account_id=...` and Basic auth `client_id:client_secret`. 1 hour, no
  refresh token: ask again. The Zoom account admin creates the app on marketplace.zoom.us and picks its scopes.
- Recordings of one call: `GET https://api.zoom.us/v2/meetings/{meetingId}/recordings`. A meeting number gives the
  **latest** instance only; a UUID gives that call. UUIDs that start with `/` or contain `//` must be encoded twice.
  Scopes: `cloud_recording:read:list_recording_files:admin` (classic `recording:read:admin`).
  `include_fields=download_access_token` adds a token for the files (needs "View the recording content" on the role).
  `recording_files[]`: `file_type` (MP4, M4A, TRANSCRIPT, CHAT, CC...), `status` (`completed`/`processing`),
  `download_url`, `recording_start`, `file_size`. No recording: 404, code 3301.
- Ended calls on a number: `GET /v2/past_meetings/{meetingId}/instances` -> `meetings[]` of `{uuid, start_time}`
  (scope assumed `meeting:read:list_past_instances:admin`, classic `meeting:read:admin`). **Not confirmed**: the
  reference page is over 1 MB and the part read didn't reach it; the forum had nothing. So when it lists no call near
  the calendar time (or is refused), the code takes the link's latest recording only if its `start_time` is within
  30 min before to 1 h after the calendar start. Either way another call's recording is never used.
- Download: `Authorization: Bearer <token>` on `download_url`, and follow redirects (httpx drops the header off-site).
- Transcript: VTT. Its cues are assumed to read `Name: text`. That is widely seen, but not stated in the docs I read, so it is parsed leniently and
  "Unknown Speaker" is skipped.
- Plans: cloud recording on Pro, Business, Education, Enterprise (not the free plan). "Automatic recording" (cloud),
  "Create audio transcript" and "Record an audio only file" are account/group/user settings under Recording.
- A meeting hosted in another company's Zoom account cannot be read (404).

## How it is built

- Video is never kept: every download is re-muxed to sound only (`ffmpeg -vn -c:a copy`), as the Meet branch does.

- Same shape as the Meet branch: `source="bot"`, `platform="zoom"`, `bot_id=None`; `schedule_bot(..., bot=False)`;
  consent `platform_recording_notice`; `cancel_bot`/`move_bot` return at once with no bot id; `download(url, dest, headers=None)`.
  These lines were copied word for word from the Meet worktree, so they should merge without conflict.
- Booked only when `RECALL_API_KEY` is empty (Recall first, so customer-hosted Zoom calls keep the bot when it is set).
- Lines that will conflict but are simple to combine:
  - `book_notetaker`: one `elif` each.
  - `name_speakers`: the guard becomes `m.platform in ("meet", "zoom")` and the call picks the platform.
  - `HANDLERS` and `periodic`: one entry each (`check_zoom_recordings`).
  - `/api/me`: `zoom_recordings` next to `meet_recordings`.
  - `recordOff` in App.tsx: combine the two conditions.
- Also: `reprocess` in main.py has `elif m.source == "bot": m.status = "recording"`, so "Process again" re-looks for
  any bot-less recording (Meet's check picks it up too).
- Test fix in `test_units.py`: `test_mistyped_time_zone_is_explained_at_start` now refills the settings cache;
  before, the key checker's env (STT_PROVIDER=assemblyai) leaked into later tests that transcribe.

## Naming differences with the Teams branch (`teams-recordings`, commit 9afc87a)

- `download(url, dest, access=None)` there (a token), `download(url, dest, headers=None)` here and on Meet (a dict).
  Pick one when merging; Zoom passes `{"Authorization": f"Bearer {token}"}`.
- `cancel_bot`/`move_bot` guards: same logic, different comments and type hints.
- `name_speakers`: Teams changed the guard to `if m.source != "bot"`; that also covers Zoom and Meet.
- All three branches are committed (Meet: b50fa79, 3d678e4; Teams: 9afc87a, bf4f9da).
