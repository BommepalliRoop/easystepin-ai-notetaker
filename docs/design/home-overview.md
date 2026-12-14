# Home overview

Approved on 2026-12-12.

## Why
The meeting list is the first page everyone sees, but it only looks back. People open it to find out what they
owe, what went wrong and what's coming up, and today that means visiting three pages.

## Goals
- The page greets you by the time of day and says what's ahead: "2 tasks due within a week, 1 meeting today".
- **Due soon:** open tasks that are overdue or due within 7 days, yours first and then others' from your meetings
  with the owner's name, up to 5, ticked off in place, with a link to My tasks.
  Others' tasks are included because a task is "yours" only when your name matches the speaker it was given to:
  someone reviewing other people's recordings would otherwise see nothing.
- **Needs you:** meetings that couldn't be processed, and the "calendar disconnected" warning.
- **Today:** the rest of today's meetings, each with its notetaker switch; without a connected calendar, one line
  offering to connect it (not shown when the organisation has turned the notetaker off).
- Empty boxes are hidden. On a phone the boxes stack. The meeting list carries on underneath, unchanged.

## Non-goals
- No server changes: the three lists already exist. No new page or menu item.

## Approaches
1. **Chosen:** the meeting list page fetches the task and calendar lists it already has endpoints for.
2. One new endpoint returning everything for the home page: one request instead of three, more server code for no visible gain.
3. A separate Home page: one more menu item, and the list people open the app for moves a click away.

## Left to the builder
Box order and look, how many failed meetings to list, and what refreshes when a meeting finishes.
