# Home overview: plan

Design: docs/design/home-overview.md. No server changes; checked in the browser.

1. `Pages.tsx`: move the task rows and tick-off out of TasksPage into an exported `TaskList({ tasks })`; TasksPage uses it twice.
2. `Home.tsx`: `Overview({ me, rows })` fetching /api/action-items and, when the calendar is connected, /api/calendar.
   Due soon (due <= today + 7, mine first, then by date, 5 shown), Needs you (failed rows, calendar lost), Today
   (events starting today and not yet ended, with the record switch as on the Calendar page). Exports `greeting(me)`
   and the summary line so Meetings can put them in the band.
3. `Meetings.tsx`: band title is the greeting, sub is the summary (or the old sub when nothing is ahead);
   the overview sits above the list; the separate calendar-lost alert moves into Needs you.
   Tasks reload when a meeting becomes ready.
4. CSS: `.overview` grid, auto-fit so boxes stack on a phone.
5. Check: desktop and phone, ticking a task, the notetaker switch, failed meeting, no calendar, My tasks still works.
