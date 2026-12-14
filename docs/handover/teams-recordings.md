# Teams recordings without Recall.ai: hand-over

- Branch `teams-recordings`, cut from `self-hosted-llm`. Commits 9afc87a and bf4f9da. No PR yet.
- The Graph findings (endpoints, permissions, limits) are in `docs/RESEARCH.md`, section 3, "Teams' own recordings through Microsoft Graph".

## Shared code that Meet and Zoom work would also touch (merge conflicts)

- A meeting with no bot is a `Meeting` with `source="bot"` and `bot_id=None`. `consent.method` is `"teams_recording"`.
- `worker.book_notetaker` has a Teams branch for when there's no key. `schedule_bot` skips `create_bot` when there's no key.
- `worker.check_bots` polls meetings with no bot after `CalendarEvent.end`. `_fetch` sends them to `_fetch_teams`.
- `name_speakers` has a Teams branch.
- `integrations.cancel_bot` and `move_bot` do nothing when `bot_id` is None.
- `download()` takes an `access` token.
- `_token()` takes a `scope`.
- `list_events` (Microsoft) marks the organiser attendee with `"organizer": True`, but only when `isOrganizer` is set.
- `/api/me` has `teams_recordings`. `web/src/App.tsx` has `recordOff(me, platform)`, which enables the Record switch per platform.

## Fixed along the way

- `test_key_checker_tells_right_from_wrong_and_prints_no_key` left its fake keys, including `RECALL_API_KEY` and `STT_PROVIDER=assemblyai`, in the cached `settings()`. Any later test that relies on there being no key failed. It now clears the cache.
