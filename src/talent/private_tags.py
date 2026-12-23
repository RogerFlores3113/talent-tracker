"""Private tags: the recruiter's own working labels ("Recruiter: Priya", "sourced-nov", "dnc") kept apart from skills.

They live in candidates.private_tags (see store.py) and never leave this computer: not in shares, spreadsheets,
client write-ups or reports, and not in anything an AI app is sent. This module is the Settings page's side of it:
which skill tags look like labels (a suggestion only), and the pick lists."""
from __future__ import annotations

import re
from typing import Any

from .store import Store

PAGE_SIZE = 200
SUGGEST_LIMIT = 100

_WORDS = re.compile(
    r"\b(recruiter|sourced|source|referral|referred|dnc|do not|owner|priority|hot|cold|follow[- ]?up|to call)\b", re.I)
_MONTH = re.compile(
    r"(?:^|[-_ /])(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*(?:$|[-_ /]|\d)", re.I)


def looks_private(tag: str) -> bool:
    """Whether a skill tag reads like a label of the recruiter's own (a guess; they always choose)."""
    t = tag.strip()
    if ":" in t or "@" in t:
        return True
    if _WORDS.search(t):
        return True
    return "-" in t and bool(_MONTH.search(t))


def settings_view(store: Store, q: str = "", page: int = 1) -> dict[str, Any]:
    """What the Settings page lists: suggested tags (look private, most used first), every other skill tag (searchable,
    paginated past PAGE_SIZE) and the tags that are private now."""
    tags = store.list_tags(1_000_000)
    suggested = [t for t in tags if looks_private(t["tag"])]
    rest = [t for t in tags if not looks_private(t["tag"])]
    q = " ".join((q or "").split())
    if q:
        rest = [t for t in rest if q.casefold() in t["tag"].casefold()]
    rest.sort(key=lambda t: t["tag"].casefold())
    pages = max(1, -(-len(rest) // PAGE_SIZE))
    page = min(max(1, page), pages)
    return {
        "suggested": suggested[:SUGGEST_LIMIT], "suggested_more": max(0, len(suggested) - SUGGEST_LIMIT),
        "others": rest[(page - 1) * PAGE_SIZE: page * PAGE_SIZE], "others_total": len(rest), "q": q,
        "page": page, "pages": pages, "mine": store.list_private_tags(),
    }


PRIVATE_WORDS = "a private tag"


def private_names(store: Store) -> set[str]:
    """Every private tag name (case folded) that must never be printed where it may leave this computer: the
    remembered list, plus the private tags in use on anyone that are not also somebody's ordinary skill (a name
    that is a skill on someone is already shown as one)."""
    names = {n.casefold() for n in store.private_tag_names()}
    rows = store._rows("SELECT DISTINCT tag FROM candidate_private_tags WHERE lower(tag) NOT IN "
                       "(SELECT lower(tag) FROM candidate_tags)")
    return names | {r["tag"].casefold() for r in rows if r["tag"]}


def is_private(store: Store, value: str, names: set[str]) -> bool:
    v = " ".join(str(value or "").split())
    if not v or not names:
        return False
    group = {n.casefold() for n in store.skill_group_names(v)} | {v.casefold()}
    return bool(group & names)


def redact_filter(store: Store, label: str, value: str) -> str:
    """The text of a filter line for a file that may be sent on: a private tag name is never printed, so the
    filter's value becomes "a private tag" when it is one (the Skill filter, or any piece of the Skills filter)."""
    if label not in ("Skill", "Skills"):
        return value
    names = private_names(store)
    if not names:
        return value
    if label == "Skill":
        return PRIVATE_WORDS if is_private(store, value, names) else value
    parts = re.split(r"( and | or |,)", value)
    out = []
    for p in parts:
        lead = p[:len(p) - len(p.lstrip())]
        out.append(lead + PRIVATE_WORDS if p.strip() and is_private(store, p.strip(), names) else p)
    return "".join(out)


_SEP = re.compile(r"[\s_-]+")


def _name_pattern(name: str) -> str:
    """A private tag name as a pattern that also finds it spelled with other separators: the search's own reading
    of "sourced-nov" is "sourced nov", and "Hot Lead" may come back as "hot-lead" or "hot_lead"."""
    parts = [re.escape(p) for p in _SEP.split(name.strip()) if p]
    return r"(?<![\w-])" + r"[\s_-]+".join(parts) + r"(?![\w-])" if parts else ""


MARK = "**"  # the bold marks a search reply puts around matched words


def redact_text(store: Store, text: str, names: set[str] | None = None, words: str = PRIVATE_WORDS) -> str:
    """Free text (a typed query, a sentence, a saved search's name) with every private tag name in it, as a whole
    word in any case and with any of space, - or _ between its words, replaced by "a private tag".

    A search excerpt's **bold** marks don't hide a name ("**dnc**-relocating-spouse", "**Recruiter**: Priya"): names
    are found in the text as it reads without the marks, and a mark inside a name goes with it (one is put back after
    the words when needed, so the marks stay paired)."""
    names = private_names(store) if names is None else names
    out = str(text or "")
    pats = [p for p in (_name_pattern(n) for n in sorted(names, key=len, reverse=True)) if p]
    if not pats:
        return out
    if MARK not in out:
        for pat in pats:  # the longest first, so "sourced-nov-2" is not half replaced
            out = re.sub(pat, lambda _m: words, out, flags=re.I)
        return out
    return _redact_marked(out, pats, words)


def _redact_marked(text: str, pats: list[str], words: str) -> str:
    """redact_text for text with **marks**: each name is looked for in the text without its marks."""
    plain: list[str] = []
    where: list[int] = []  # where each character of the plain text sits in `text`
    i = 0
    while i < len(text):
        if text.startswith(MARK, i):
            i += len(MARK)
            continue
        plain.append(text[i])
        where.append(i)
        i += 1
    flat = "".join(plain)
    taken = [False] * len(flat)
    spans: list[tuple[int, int]] = []
    for pat in pats:  # the longest first; a shorter name inside a longer one already found is skipped
        for m in re.finditer(pat, flat, flags=re.I):
            if m.end() > m.start() and not any(taken[m.start():m.end()]):
                spans.append((m.start(), m.end()))
                for k in range(m.start(), m.end()):
                    taken[k] = True
    if not spans:
        return text
    out, last = [], 0
    for a, b in sorted(spans):
        start, end = where[a], where[b - 1] + 1
        out.append(text[last:start])
        inside = text[start:end].count(MARK)
        out.append(words + (MARK if inside % 2 else ""))
        last = end
    out.append(text[last:])
    return "".join(out)


def for_ai(store: Store, params: dict[str, Any], names: set[str] | None = None) -> tuple[dict[str, Any], bool]:
    """A saved search's params as the AI app may run them: a private tag is never used as a filter there, so the
    Skill filter (tag) and any piece of the Skills filter that is a private tag are dropped. (Typed words are never
    matched against private tags, in the app window or here, so they stay as typed.) Returns (params, whether a
    filter was dropped). The app window and the Today page keep running the saved search with every filter."""
    names = private_names(store) if names is None else names
    p = dict(params or {})
    dropped = False
    if not names:
        return p, False
    if p.get("tag") and is_private(store, str(p["tag"]), names):
        p.pop("tag")
        dropped = True
    if p.get("skills"):
        keep = [x.strip() for x in str(p["skills"]).split(",") if x.strip()]
        left = [x for x in keep if not is_private(store, x, names)]
        if len(left) != len(keep):
            dropped = True
            if left:
                p["skills"] = ", ".join(left)
            else:
                p.pop("skills")
                p.pop("skill_mode", None)
    return p, dropped


NOTE_WORDS = "(private tag removed)"


def scrub_note(store: Store, text: str, names: set[str] | None = None) -> str:
    """A note as it may go into something shared (a write-up, a Share file, a CSV that may be sent on): every
    private tag name written in it, as a whole word in any case, becomes "(private tag removed)", like the
    "(phone removed)" of a contact detail. The note's other words stay as written."""
    if not text:
        return text or ""
    return redact_text(store, text, names, NOTE_WORDS)


def describe_for_ai(store: Store, params: dict[str, Any]) -> str:
    """A saved search in plain words (searchquery.describe) as an AI app may read it: every private tag name, in
    the skill filter, the skills list, the highlights or the typed words, reads "a private tag"."""
    from .searchquery import describe, join_hl, parse_hl  # searchquery imports the store side; keep this lazy

    names = private_names(store)
    if not names:
        return describe(params)
    p = dict(params or {})
    if p.get("tag"):
        p["tag"] = redact_filter(store, "Skill", str(p["tag"]))
    if p.get("skills"):
        p["skills"] = ", ".join(PRIVATE_WORDS if is_private(store, s.strip(), names) else s.strip()
                                for s in str(p["skills"]).split(",") if s.strip())
    if p.get("hl"):
        pairs = parse_hl(p["hl"])
        p["hl"] = join_hl([(PRIVATE_WORDS if is_private(store, n, names) else n, c) for n, c in pairs])
    return redact_text(store, describe(p), names)


def search_hint(store: Store, q: str, total: int) -> str:
    """When a plain search finds nobody and its words match the name of a private tag in use, that tag's name (the
    page then points at the tag filter, which is where private tags are found). Local window only."""
    words = " ".join((q or "").split()).casefold()
    if total or not words:
        return ""
    for t in store.list_private_tags():
        name = t["tag"].casefold()
        if t["count"] and (words in name or name in words):
            return t["tag"]
    return ""
