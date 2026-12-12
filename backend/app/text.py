"""Word splitting that works in every script.

Python's \\w leaves out combining marks, so it cuts Hindi, Telugu, Tamil, Bengali... words apart at each vowel sign
("बात" becomes "ब", "त"). Use these instead of \\w on transcript text.
"""
import re
import sys
import unicodedata

_MARKS = "".join(chr(c) for c in range(0x300, sys.maxunicode + 1) if unicodedata.category(chr(c)).startswith("M"))
CHAR = rf"[\w\u200c\u200d{_MARKS}]"  # plus the joiners used inside Indic words
_WORD = re.compile(f"{CHAR}+")


def words(t: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFC", t).lower())


def forms(word: str) -> set[str]:
    """The word and its stems, so that "fixing" finds a line saying "fix". English endings only: other scripts as they are.
    ponytail: strips s, es, ed and ing; a real stemmer if "tried" must find "try"."""
    if not word.isascii():
        return {word}
    return {word} | {word[:-len(e)] for e in ("s", "es", "ed", "ing") if word.endswith(e) and len(word) - len(e) >= 3}
