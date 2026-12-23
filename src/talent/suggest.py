"""What the header search offers while someone types: a few people, companies and skills from saved data."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import zip_longest
from urllib.parse import quote, urlencode

from . import limits
from .store import Store

LIMIT = 6
KINDS = ("person", "company", "skill")


@dataclass(frozen=True)
class Suggestion:
    kind: str  # one of KINDS
    label: str
    sub: str  # muted second line, "" when there is none
    href: str


def _escape(q: str) -> str:
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _field_search(field: str, value: str) -> str:
    """A search link that narrows to one company or skill; quotes keep a name with spaces in one piece."""
    return "/?" + urlencode({"q": f'{field}:"{value}"' if " " in value else f"{field}:{value}"})


def _count(n: int) -> str:
    return f"{n} person" if n == 1 else f"{n} people"


def suggestions(store: Store, q: str, limit: int = LIMIT) -> list[Suggestion]:
    """Up to `limit` matches, grouped people, companies, skills. The kinds take turns so one kind can't fill the
    list while another has a match."""
    q = limits.cap_query(q)[0].strip()  # a pasted blob would make the LIKE pattern too big for SQLite
    if not q:
        return []
    inside, prefix = f"%{_escape(q)}%", f"{_escape(q)}%"
    people = [Suggestion("person", r["name"], " · ".join(x for x in (r["current_title"], r["current_company"]) if x),
                         f"/candidates/{r['id']}")
              for r in store._rows(
                  "SELECT id, name, current_title, current_company FROM candidates WHERE name LIKE ? ESCAPE '\\'"
                  " ORDER BY name LIKE ? ESCAPE '\\' DESC, updated_at DESC LIMIT ?", (inside, prefix, limit))]
    companies = [Suggestion("company", r["company"], _count(r["n"]), _field_search("company", r["company"]))
                 for r in store._rows(
                     "SELECT min(current_company) AS company, count(*) AS n FROM candidates"
                     " WHERE current_company LIKE ? ESCAPE '\\' GROUP BY lower(current_company)"
                     " ORDER BY n DESC, company LIMIT ?", (inside, limit))]
    skills = [Suggestion("skill", r["skill"], _count(r["n"]), _field_search("skill", r["skill"]))
              for r in store._rows(
                  "SELECT min(tag) AS skill, count(DISTINCT candidate_id) AS n FROM candidate_tags"
                  " WHERE tag LIKE ? ESCAPE '\\' GROUP BY lower(tag) ORDER BY n DESC, skill LIMIT ?", (inside, limit))]
    picked = [s for turn in zip_longest(people, companies, skills) for s in turn if s][:limit]
    return sorted(picked, key=lambda s: KINDS.index(s.kind))


def advanced_href(q: str) -> str:
    return "/search" + (f"?q={quote(q.strip())}" if q.strip() else "")
