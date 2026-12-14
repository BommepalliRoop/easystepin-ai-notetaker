# Google Meet recordings without Recall.ai: research and hand-over (session: meet-recordings)

Branch: `claude/meet-recordings-a9613c` (cut from `self-hosted-llm`).

## What Google's docs say (read 2026-12-13)

- Find the call: `GET https://meet.googleapis.com/v2/conferenceRecords?filter=space.meeting_code = "abc-mnop-xyz" AND start_time >= "..." AND start_time <= "..."`
  (also `space.name`, `end_time`, `end_time IS NULL`). Paged: `pageSize` (max 100), `nextPageToken`. Newest first.
- **`conferenceRecords.list` only returns conferences where the caller is the meeting organizer.** So the lookup must use the
  organizer's token; an invitee's token sees nothing. (`get` works for "owner or participant", but you need the id first.)
- Recordings: `GET .../v2/{conferenceRecord}/recordings` -> `recordings[]`. `state`: STARTED, ENDED (file not yet made),
  FILE_GENERATED. `driveDestination.file` = Drive file id of the MP4 (video + audio); `exportUri` is only a viewing link.
  Time from end of call to FILE_GENERATED: not documented.
- Transcripts: `GET .../{conferenceRecord}/transcripts` -> `transcripts[]` (only if someone turned transcription on, or auto-transcribe).
  Entries: `GET .../{transcript}/entries` -> **`transcriptEntries[]`** (default page 10, max 100: page through them),
  fields `participant`, `text`, `languageCode`, `startTime`, `endTime`. Entries are deleted 30 days after the call.
- Participants: `GET .../{conferenceRecord}/participants` -> `participants[]` (max page 250). Name in
  `signedinUser.displayName` or `anonymousUser.displayName`; `phoneUser.displayName` is a redacted number.
  An entry's `participant` is presumably the participant's resource name (`conferenceRecords/x/participants/y`): not stated
  outright, so unmatched entries are skipped rather than trusted.
- Scopes: all Meet list methods accept `https://www.googleapis.com/auth/meetings.space.readonly` (Sensitive) or
  `meetings.space.created` (only spaces the app created: useless here). Drive download needs
  `https://www.googleapis.com/auth/drive.meet.readonly` (Restricted; "Drive files created or edited by Google Meet") or
  `drive.readonly` (Restricted). For an Internal consent screen in a Workspace org, restricted scopes need no Google
  verification, but the Workspace admin must allow the app (API controls).
- Download: `GET https://www.googleapis.com/drive/v3/files/{fileId}?alt=media` with `Authorization: Bearer`.
- Recording is saved to the **organizer's** Drive; same-org invitees get access, groups don't.
- Editions that can record: Business Standard/Plus, Enterprise Starter/Standard/Plus, Essentials, Enterprise Essentials,
  Education Plus (staff), Teaching and Learning Upgrade, Workspace Individual, Google One 2 TB+. Not Business Starter.
  Transcripts: same minus Essentials / Enterprise Essentials. Admin must allow recording.
- Auto-recording: host sets it in the calendar event, Video call options > Meeting records > Record the meeting; it starts
  only when the host or a co-host joins on the web.
- The Cloud project must have the Google Meet REST API and Google Drive API enabled.

## How it is built (for the Teams / Zoom merges)

- A recorded meeting with no Recall bot is still `source="bot"`, `platform="meet"`, with `bot_id=None`: dedupe
  (`find_bot_meeting`), access and the progress rows all work unchanged.
- Shared code touched, kept small so the three branches merge the same way:
  - `integrations.cancel_bot` and `move_bot` return at once when `bot_id` is None (release/reschedule of a bot-less meeting).
  - `integrations.download(url, dest, headers=None)`: optional headers (Bearer token for Drive).
  - `worker.schedule_bot(db, u, org, ev, bot=True)`: `bot=False` books the record without a Recall bot.
  - `worker.book_notetaker`: one `elif` for Meet after the Recall branch.
  - `worker.name_speakers`: bot-less meetings ask the platform (`meet_turns`).
  - `worker.HANDLERS` and the `periodic` dict in `main()`: one entry each, `check_meet_recordings`.
  - `/api/me` gains `meet_recordings`; web `recordOff(me, platform)` in App.tsx unlocks the Record box for Meet events.
- `test_units.py`: `test_key_checker_tells_right_from_wrong_and_prints_no_key` now gives `check_keys` the uncached
  `config.settings.__wrapped__`. Before, it cached `STT_PROVIDER=assemblyai` (and a Recall key) for every later test, so
  any later test that transcribes tried to call AssemblyAI. Teams/Zoom tests that transcribe will hit this without the fix.
- `_display_name` reads Recall's `name` key; Meet participants carry `displayName` (wrapped as `{"name": ...}`).
