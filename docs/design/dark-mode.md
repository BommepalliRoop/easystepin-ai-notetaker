# Dark mode

## Why
People work late and keep their computers in dark mode. A white page in a dark room is glaring, and an app
that ignores the setting looks unfinished next to everything else on the screen.

## What
- The app follows the computer's setting (`prefers-color-scheme`). There is no switch: the computer already has one.
- Dark is a deep navy taken from the brand navy, with light text. The blue band at the top of each page stays
  navy to sapphire in both modes.
- Printing and PDF stay light whatever the setting.
- Light mode is unchanged.

## How
- `styles.css` names its light colours as tokens in `:root` (`--bg`, `--surface`, `--on-blue`, `--on-bright`,
  `--btn-line`, `--field-line`, `--placeholder`, `--danger-line`, next to the brand's). One block,
  `@media screen and (prefers-color-scheme: dark)`, gives them dark values. Rules aren't repeated.
  Every token's light value is the literal it replaced. With the tokens filled in, the old and new style sheets
  are identical apart from the dark block and the print line below, which covers every element and state (hover,
  focus, placeholder, progress steps). In the browser, the computed colours of every element on the sign-in page,
  home, a meeting, My tasks, Ask, Calendar and the four admin tabs matched before and after at desktop width, and
  on the sign-in page, home, a meeting, My tasks and admin at phone width.
- `color-scheme: light dark` lets the browser draw scrollbars, checkboxes, selects and the date picker dark.
  `screen` keeps the dark tokens off paper, and `color-scheme: light` in `@media print` does the same for the
  browser's own controls.
- The band reads `--sapphire`, which dark leaves alone, so `--blue` can get lighter.

## Choices
- **Lighter blue, dark text on blue fills.** Sapphire on navy is 2.5:1, too dark to read. On dark, links, tabs and
  marks use `#78aaff`. Primary buttons are filled with that blue and carry ink text (`--on-blue`), the usual way
  a brand colour gets lighter in dark mode. White text on the lighter blue would fail.
- **Lime and coral keep ink text** (`--on-bright`). `--ink` itself turns light in dark mode.
- **Two surfaces.** `--bg` is the page. `--surface` is what sits on it or on the band: buttons, fields, the
  timeline card and the sign-in example. They are both white in light. In dark, surface is a step lighter, so
  a card reads as a card without a shadow.
- **The ask bar gets a 1px edge in dark.** On the band it is white in light. A dark bar on the band's navy end
  disappeared without an edge.
- **The logo sits on a white plate in dark,** in the header and on the sign-in page, because its black and dark
  blue vanish on navy. The plate adds padding around the logo, so the logo stays the same size.
- **Speakers.** On navy, four of the logo colours are clear. Blue, magenta, red and cyan were lifted
  (`#2f86e0`, `#d0559a`, `#f0444f`, `#6fd4f2`). Lifting blue alone brought it close to cyan, so both moved
  apart. The test requires the closest two colours to be at least as far apart in dark as in light, for normal
  vision and for the three kinds of colour blindness (Machado 2009 simulation).
- **Tints** (sky, lime, coral) become dark tints of the same hue, so a drawer, a search hit and an error still
  mean what they mean in light.

## Contrast
Measured by `backend/tests/test_contrast.py` from the tokens in `styles.css`. It runs with the other tests and
prints this table when run directly.

| Text | On | Light | Dark | Needs |
|---|---|---|---|---|
| `--ink` | `--bg` | 19.60 | 16.61 | 4.5 |
| `--ink` | `--surface` | 19.60 | 14.85 | 4.5 |
| `--ink` | `--sky` | 17.59 | 13.31 | 4.5 |
| `--ink` | `--lime-soft` | 17.91 | 13.15 | 4.5 |
| `--ink` | `--coral-soft` | 17.30 | 13.70 | 4.5 |
| `--muted` | `--bg` | 6.87 | 8.40 | 4.5 |
| `--muted` | `--surface` | 6.87 | 7.51 | 4.5 |
| `--muted` | `--sky` | 6.16 | 6.73 | 4.5 |
| `--muted` | `--lime-soft` | 6.27 | 6.65 | 4.5 |
| `--blue` | `--bg` | 7.15 | 8.38 | 4.5 |
| `--blue` | `--surface` | 7.15 | 7.49 | 4.5 |
| `--blue` | `--sky` | 6.42 | 6.71 | 4.5 |
| `--blue-dark` | `--sky` | 8.83 | 9.23 | 4.5 |
| `--coral-ink` | `--bg` | 6.76 | 9.49 | 4.5 |
| `--coral-ink` | `--surface` | 6.76 | 8.48 | 4.5 |
| `--coral-ink` | `--coral-soft` | 5.97 | 7.83 | 4.5 |
| `--placeholder` | `--surface` | 5.04 | 5.98 | 4.5 |
| `--on-blue` | `--blue` | 7.15 | 8.39 | 4.5 |
| `--on-blue` | `--blue-dark` | 9.84 | 11.55 | 4.5 |
| `--on-bright` | `--lime` | 12.13 | 12.13 | 4.5 |
| `--on-bright` | `--coral` | 6.96 | 6.96 | 4.5 |
| `--bg` | `--ink` | 19.60 | 16.61 | 4.5 |
| `--field-line` | `--surface` | 3.61 | 4.46 | 3 |
| `--field-line` | `--sky` | 3.24 | 4.00 | 3 |

Marks on the timeline card (3:1 for graphics):

| Mark | Light | Dark |
|---|---|---|
| `--s1` | 4.62 | 4.67 |
| `--s2` | 2.21 | 7.91 |
| `--s3` | 7.10 | 4.54 |
| `--s4` | 2.04 | 8.59 |
| `--s5` | 4.40 | 4.70 |
| `--s6` | 2.75 | 10.31 |
| `--blue` (decision) | 7.15 | 7.49 |
| `--lime` (task) | 1.62 | 10.82 |

Closest two speaker colours or marks, in OKLab ×100:

| Vision | Light | Dark |
|---|---|---|
| normal | 7.9 | 7.9 |
| protan | 7.2 | 7.2 |
| deutan | 2.8 | 2.8 |
| tritan | 7.1 | 7.1 |

The band's text (white and `#d6e6f2` on navy to sapphire) is the same in both modes.

## Left as it was
- In light, orange, green and cyan speakers, and the lime task mark, are under 3:1 on white. They are the logo's
  colours, each has a name or shape beside it, and light mode was to stay as it is.
- Orange and green are close for deuteranopes (2.8) in both modes, for the same reason.
