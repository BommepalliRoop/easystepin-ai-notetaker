"""WCAG contrast of the web app's colour pairs, read from web/src/styles.css in light and dark.

    .venv/bin/python backend/tests/test_contrast.py     # prints every figure
"""
import itertools
import math
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parents[2] / "web/src/styles.css").read_text()

# text and what it sits on; 4.5:1 for text, 3:1 for a field's edge (WCAG 1.4.3, 1.4.11). The focus ring is --blue, as links are
PAIRS = [
    ("ink", "bg", 4.5), ("ink", "surface", 4.5), ("ink", "sky", 4.5), ("ink", "lime-soft", 4.5), ("ink", "coral-soft", 4.5),
    ("muted", "bg", 4.5), ("muted", "surface", 4.5), ("muted", "sky", 4.5), ("muted", "lime-soft", 4.5),
    ("blue", "bg", 4.5), ("blue", "surface", 4.5), ("blue", "sky", 4.5), ("blue-dark", "sky", 4.5),
    ("coral-ink", "bg", 4.5), ("coral-ink", "surface", 4.5), ("coral-ink", "coral-soft", 4.5),
    ("placeholder", "surface", 4.5), ("on-blue", "blue", 4.5), ("on-blue", "blue-dark", 4.5),
    ("on-bright", "lime", 4.5), ("on-bright", "coral", 4.5), ("bg", "ink", 4.5),  # the timeline's tooltip
    ("field-line", "surface", 3), ("field-line", "sky", 3),
]
SPEAKERS = ["s1", "s2", "s3", "s4", "s5", "s6", "blue", "lime"]  # with the timeline's decision and task marks
CVD = {  # Machado, Oliveira and Fernandes 2009, severity 1
    "normal": None,
    "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
    "tritan": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602), (0.004733, 0.691367, 0.303900)),
}


def tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-f]{3,6})\b", re.sub(r"/\*.*?\*/", "", block, flags=re.S)))


LIGHT = tokens(re.search(r"^:root \{(.*?)^\}", CSS, re.S | re.M)[1])
DARK = LIGHT | tokens(re.search(r"\(prefers-color-scheme: dark\) \{\s*:root \{(.*?)\}", CSS, re.S)[1])


def linear(hex_: str) -> tuple[float, ...]:
    h = hex_.lstrip("#")
    h = "".join(c * 2 for c in h) if len(h) == 3 else h
    return tuple((c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for c in (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)))


def ratio(a: str, b: str) -> float:
    lum = lambda h: sum(w * c for w, c in zip((0.2126, 0.7152, 0.0722), linear(h)))  # noqa: E731
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def oklab(hex_: str, m) -> tuple[float, ...]:
    rgb = linear(hex_)
    if m:
        rgb = tuple(min(1, max(0, sum(x * y for x, y in zip(row, rgb)))) for row in m)
    lms = [sum(x * y for x, y in zip(row, rgb)) ** (1 / 3) for row in (
        (0.4122214708, 0.5363325363, 0.0514459929), (0.2119034982, 0.6806995451, 0.1073969566), (0.0883024619, 0.2817188376, 0.6299787005))]
    return tuple(sum(x * y for x, y in zip(row, lms)) for row in (
        (0.2104542553, 0.7936177850, -0.0040720468), (1.9779984951, -2.4285922050, 0.4505937099), (0.0259040371, 0.7827717662, -0.8086757660)))


def closest(p: dict, m) -> float:
    """How far apart the two most alike speaker colours and marks are, in OKLab ×100."""
    return min(math.dist(oklab(p[a], m), oklab(p[b], m)) * 100 for a, b in itertools.combinations(SPEAKERS, 2))


def test_text_meets_wcag_aa_in_both_modes():
    bad = [(mode, f, b, round(ratio(p[f], p[b]), 2)) for mode, p in (("light", LIGHT), ("dark", DARK))
           for f, b, need in PAIRS if ratio(p[f], p[b]) < need]
    assert not bad, bad


def test_dark_speakers_stand_out_and_stay_apart():
    for s in SPEAKERS:
        assert ratio(DARK[s], DARK["surface"]) >= 3, s  # a mark on the timeline card
    for name, m in CVD.items():  # as easy to tell apart as on white, with and without colour blindness
        assert closest(DARK, m) >= closest(LIGHT, m) - 0.05, name


if __name__ == "__main__":
    print("| Text | On | Light | Dark | Needs |\n|---|---|---|---|---|")
    for f, b, need in PAIRS:
        print(f"| `--{f}` | `--{b}` | {ratio(LIGHT[f], LIGHT[b]):.2f} | {ratio(DARK[f], DARK[b]):.2f} | {need} |")
    print("\n| Mark | Light on `--surface` | Dark on `--surface` |\n|---|---|---|")
    for s in SPEAKERS:
        print(f"| `--{s}` | {ratio(LIGHT[s], LIGHT['surface']):.2f} | {ratio(DARK[s], DARK['surface']):.2f} |")
    print("\n| Vision | Closest pair, light | Closest pair, dark |\n|---|---|---|")
    for name, m in CVD.items():
        print(f"| {name} | {closest(LIGHT, m):.1f} | {closest(DARK, m):.1f} |")
