# Listening along on the meeting page

Approved on 2026-12-12.

## Why
In the finale, judges check the notes against the recording, and AI accuracy is worth 20 points.
Today they can play the recording, but the transcript doesn't show which line is being spoken. Speed is
hidden in a menu (Chrome) or missing (Safari), and the player is the browser's own grey one, not EasyStepIn's.

## Goals
- A player in EasyStepIn colours: play/pause, a slider to move through the recording, the time, and speed
  buttons (1×, 1.5×, 2×). The chosen speed is remembered for the next meeting.
- While it plays, the line being spoken is highlighted and kept in view. Only the transcript box scrolls, never the page.
- Scrolling the transcript yourself stops the following and shows "Back to the line being played".
  Playing from a line, or jumping to where something was said, starts following again.
- The header says what the meeting produced, e.g. "3 tasks, 1 decision, 1 open question".

## Non-goals
- No server changes. No waveform. Keyboard shortcuts come with the later "polish everywhere" work.

## Approaches
1. **Chosen:** own controls (native buttons and a range slider) over a hidden audio element.
   The brand look, with keyboard and screen-reader support that native elements already have.
2. Keep the browser's player and add speed buttons beside it: least code, but it stays off-brand and looks
   different in every browser.
3. A media-player library: a new dependency for four controls.

## Left to the builder
Icons, exact spacing, how "the user scrolled" is told apart from following, and the phone layout.
