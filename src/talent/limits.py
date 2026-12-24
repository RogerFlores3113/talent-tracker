"""Size limits on what a search may be given, shared by the app window and the AI app's server.

A pasted blob in a search box (one 50,000-letter "word") made SQLite refuse the LIKE pattern built from it, and an
offset typed into an address can be bigger than SQLite's integers. Both are cut down here, in one place, before any
search runs; the page or the AI app's reply then says in one line that the search was cut."""
from __future__ import annotations

import math
import re
from typing import Any

MAX_QUERY_CHARS = 1000  # the whole search text
MAX_WORD_CHARS = 200  # any one word in it (a run with no spaces)
MAX_OFFSET = 1_000_000  # far past any real list: a bigger offset just reads past the end
MAX_PAGE = 10_000  # page numbers on paged lists
MAX_ID = 2**63 - 1  # SQLite's largest integer: a bigger id can't be any row's

CUT_NOTE = (f"Your search was very long, so only its first {MAX_QUERY_CHARS:,} characters were used, and at most "
            f"{MAX_WORD_CHARS} of any one word.")

_LONG_WORD = re.compile(rf"\S{{{MAX_WORD_CHARS + 1},}}")


def cap_query(text: Any) -> tuple[str, bool]:
    """(the search text cut to MAX_QUERY_CHARS, each word to MAX_WORD_CHARS; whether anything was cut)."""
    s = text if isinstance(text, str) else ("" if text is None else str(text))
    if len(s) <= MAX_WORD_CHARS:  # the usual case: nothing to look at
        return s, False
    out = _LONG_WORD.sub(lambda m: m.group(0)[:MAX_WORD_CHARS], s)
    if len(out) > MAX_QUERY_CHARS:
        out = out[:MAX_QUERY_CHARS]
    return out, out != s


def bounded_int(value: Any, default: int | None = 0, lo: int = 0, hi: int = MAX_OFFSET) -> int | None:
    """A whole number read from an address or a tool call, kept between lo and hi. Text that isn't a whole number
    (or None) gives default. Never raises, whatever its size."""
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return default
        value = int(value)
    if isinstance(value, str):
        s = value.strip()
        if not re.fullmatch(r"[+-]?\d+", s):
            return default
        if len(s) > 1000:  # far past any bound (and past what int() reads quickly): the nearest end
            return lo if s.startswith("-") else hi
        value = int(s)
    if not isinstance(value, int):
        return default
    return max(lo, min(hi, value))


def id_param(value: Any) -> int | None:
    """An id from an address (digits only): None when it isn't one, else kept within SQLite's integers."""
    if isinstance(value, int) and not isinstance(value, bool):
        return bounded_int(value, None, 0, MAX_ID)
    s = str(value or "").strip()
    return bounded_int(s, None, 0, MAX_ID) if s.isdigit() and s.isascii() else None
