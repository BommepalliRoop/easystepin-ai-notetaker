# Testing the whole app by machine

The checks of 16 and 17 December 2026: a browser clicks through every page and form, and scripts attack the API. They run
against a separate copy of the app with made-up people and meetings, its own Postgres and stand-in services. It can't
call anything outside the computer. These are by-hand tools: CI doesn't run them.

```bash
npm --prefix web ci                 # once; also needs .venv and ffmpeg, as in the main README
scripts/qa/start.sh                 # builds the web app, starts the copy with fresh data
node scripts/qa/ui/forms.mjs        # any script in ui/; "FAIL" marks what is wrong
.venv/bin/python scripts/qa/api/pentest.py
pkill -f scripts/qa/app_copy.py     # stop the copy
```

- The browser is Playwright (it does Selenium's job), taken from a checkout of QA Nexus
  (`github.com/nexbit-labs/qa-nexus`) in `~/Projects/qa-nexus`, or wherever `QA_NEXUS` points.
- Open the copy as `127.0.0.1`, never `localhost`. Port 8200 asks you to sign in; 8201 is signed in as the admin
  (aman@alpha.test), 8202 as a member (priya@alpha.test). People and meetings are in `seed.py`.
- The scripts change the data, so run `start.sh` again before a full round.
- `ENGINE=webkit` runs `forms.mjs` in Safari's engine, and `ONLY="title,tasks"` only those parts.

Failures that are not bugs:
- `byhand.py`: outside people typed on the notetaker form are accepted, but the notes emails leave them out.
- `phone.mjs`: "Skip to content" is small, but it shows only to someone using the keyboard.
- `forms.mjs` in Safari's engine: "and shown" expects the date as "Jan 5, 2027".
- `sweep.mjs`: the timeline markers of the 3-hour meeting overlap. Real, but left as it is.
- Any timeout when a laptop went to sleep during the run.
