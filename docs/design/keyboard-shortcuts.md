# Keyboard shortcuts

## Why
Judges and daily users go back and forth between the meeting list, the notes and the recording. Each move takes a
mouse trip to a small control. The meeting player design left shortcuts to this "polish everywhere" work.

## Goals
- `/` focuses the search box on the meeting list. From any other page it goes there first.
- `k` plays or pauses the recording; `←` and `→` skip back or forward 5 seconds. Both bring the transcript back to
  following the line being played, like jumping to where something was said does.
- `Esc` closes the form you opened (Upload recording, Send notetaker, Share, editing a task) and puts focus back on
  the button that opened it. In a task being edited it closes only that, so an open Share form stays open.
- `?` opens the list of shortcuts in a native `<dialog>`. `Esc` or Close shuts it, and focus returns where it was.
- Keys wait while you type in a field (input, textarea, select, contenteditable), while you hold Ctrl, Cmd or Alt,
  during IME composition, and while the list is open. `Esc` still works inside a field.
- The seek slider keeps its own arrows (1 second a step), and the transcript box keeps its up and down scrolling.
- `aria-keyshortcuts` on the search box (`/`), play button (`k`), seek slider (`ArrowLeft ArrowRight`, the
  control those keys move), the open form's opener and the task's Cancel button (`Escape`).

## Non-goals
- No server changes, no shortcut settings, no shortcuts with Ctrl or Cmd (the browser owns those).
- No visible "Shortcuts" link yet: `?` is the convention, and the README lists the keys.

## Approaches
1. **Chosen:** one listener in `App` for `/`, `?` and `Esc`, and one on the meeting page for `k` and the arrows,
   which needs the audio element and the transcript's follow state. Both share one `ignore()` check. `Esc` presses
   the control marked `aria-keyshortcuts="Escape"`: an open form's opener (every opener already toggles its form)
   or a task's Cancel. The attribute screen readers announce is the one the key uses.
2. One listener in `App` that finds the `<audio>` element itself: less wiring, but skipping couldn't bring the
   transcript back to following.
3. A hotkeys library: a new dependency for five keys.

## Known limits
- `k` waits while focus is on the slider or a checkbox, because those are inputs too.
- `?` and `/` use the character typed, so they follow the keyboard layout; `k` needs a Latin layout.
