# Meeting player: plan

Design: docs/design/meeting-player.md. No server changes; checked in the browser (the web app has no test runner).

1. `web/src/Player.tsx`: `Player({ src, duration, audio, onTime })` with a hidden `<audio preload="none">`,
   play/pause, `<input type="range">` (aria-valuetext in words), "01:24 / 03:20", speed buttons with aria-pressed.
   Speed kept in localStorage `esn:speed`, applied as playbackRate and defaultPlaybackRate.
2. `MeetingView.tsx`: replace the `<audio controls>`; `onTime` moves the timeline playhead and sets the playing line
   (`segments.findLast(s => s.start <= t)`). Class `now` on that line; scroll the transcript box to it while following.
   Wheel, touch or pointer-down on the box stops following; the "when" buttons and jump() start it again.
3. Header count line from the notes: tasks, decisions, open questions; zero counts left out.
4. CSS in styles.css next to the transcript rules; print hides the player; phone layout wraps the speed buttons.
5. Check in the browser: play, seek, speed kept after reload, following and the back button, a jump, phone width,
   no audio (retention), keyboard and screen-reader names. Then tests and the build.
