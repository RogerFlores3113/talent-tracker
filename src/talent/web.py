"""The app window: a local web UI on 127.0.0.1 opened in the user's browser."""
from __future__ import annotations

import base64
import hashlib
import hmac
from html import escape as html_escape
import json
import logging
import os
import re
import secrets
import tempfile
import time
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.background import BackgroundTask

from .links import clean_links, link_label, mail_href, tel_href, web_href
from . import __version__, actions, backups, importers, integrations, paths, recipes, review, shortlist, reports
from . import sessions, skills
from . import ai_caps, site_guard, trust
from . import injection, outreach
from .sample_data import load_sample_data, remove_sample_data, sample_ids
from . import decide, interviews, loops, offers, plan
from . import bulkmove, chase, compare, desk, duplicates, opsreview, tour, updates
from . import limits, picks, private_tags, searchquery, suggest, xlsx, xlsx_export
from .paths import backups_dir, data_dir, db_path, imports_dir, resource_dir
from .store import (CANDIDATE_FIELDS, CHANGE_KIND, CHANGE_SOURCES, DEFAULT_SETTINGS, FIELD_LABELS, DuplicateValue,
                    INTERVIEW_FORM_CHOICES, INTERVIEW_OUTCOME_LABELS, INTERVIEW_RESULT_CHOICES,
                    JOB_EXTRA_FIELDS, JOB_STATUSES, STAGE_OUTCOMES, TIMELINE_KINDS, NotFound,
                    HL_END, HL_START, Store, _labels, dropped_text, fold_name, interview_label, interview_note, snippet_html,
                    join_tags, split_tags, to_dt)
from .store import as_local, merge_stage_text, parse_when, same_person_name
from .store import BATCH_KINDS, DEFAULT_THEME, THEMES, saved_theme
from .store import COLORS, DIVERTED, LOCAL_VIEW, clean_color, next_color
from .typesense_index import SearchService, TypesenseIndex, env_status

LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}
MAX_UPLOAD = 10 * 1024 * 1024
ONE_SHOT_PARAMS = {"skill_notice", "private_notice", "private_undo", "notice", "flash_error", "error", "notice_href", "notice_href_text", "saved", "sample", "deleted", "merged"}  # messages, not state
UPLOAD_TTL = 3600  # seconds an upload waits between column matching and the import
REVIEW_MAX = 2000  # pairs shown on the "Merge ticked pairs" review page; a longer list goes in a second round
COMPARE_TICK = "Tick two to six people to compare."
PAGE_SIZES = ("100", "250", "all")  # the Candidates "Show" choice; All stops at BULK_MAX, the export cap
FORM_FIELDS_MAX = 12000  # form fields a bulk post may carry (one per ticked person, plus the filters); Starlette stops at 1000
BULK_MAX = 5000  # people a bulk action on the Candidates table covers when "all of the results" is ticked
PREVIEW_MAX_ROWS = 20000  # bigger files import without the "what will change" preview
BIG_IMPORT_ROWS = 5000  # from here on the import page says it can take a little while, and shows it's working
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
DOWNLOADS = {"/backup", "/export.csv", "/export.xlsx", "/candidates/export.xlsx",
             "/candidates/export.csv"}  # whole-database downloads: never for another site's page
OPEN_PATHS = {"/launch", "/api/health"}  # everything else needs the app window's key
KEY_HEADER = "x-talent-key"
KEY_MAX_AGE = 400 * 24 * 3600  # browsers cap cookie lifetimes at 400 days
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
LOCKED = "Open Talent Search from its app icon (or run talent open) to unlock this window."
LOCKED_PAGE = "Open Talent Search from its app icon to unlock this window."  # the page for a recruiter: no commands
LOCKED_LOG = "A browser window asked for a page while locked. To unlock it, open Talent Search from its app icon or run: talent open"
# One-line messages after a form (notice, flash_error, error) travel in a short-lived cookie, not the
# address, so names never land in browser history or logs. The cookie is signed with the app key.
FLASH_KEYS = ("skill_notice", "private_notice", "notice", "flash_error", "error", "notice_href", "notice_href_text")  # the last two: a link after the notice
FLASH_MAX_AGE = 120  # seconds
FLASH_CHARS = 700  # longest message kept
FLASH_COOKIE_CHARS = 3000  # a browser drops a cookie over about 4 KB, and with it the whole message
UNDO_AI_LAST = "undo_ai_last"  # settings key: what the last Undo all AI did, shown on Changes for a day
REDIRECTS = {301, 302, 303, 307, 308}
log = logging.getLogger(__name__)
CHANGE_WHO = {"ai": "Your AI app", "import": "CSV import", "app": "You, in the app"}
CHANGE_SINCE = {"1": "Last 24 hours", "7": "Last 7 days", "30": "Last 30 days"}
# "Undo all AI changes from the last ...": hours back.
UNDO_WINDOWS = {"1": "hour", "24": "24 hours", "168": "7 days", "720": "30 days"}
CHANGES_SHOWN = 300
# The colour bubble's words: one letter in the bubble too, so colour is never the only clue.
COLOR_LETTERS = {"red": "R", "orange": "O", "yellow": "Y", "green": "G", "blue": "B", "purple": "P"}
# Color order as SQL: red first, then orange... purple, then people with no colour.
COLOR_RANK_SQL = ("CASE c.color " + " ".join(f"WHEN '{c}' THEN {i}" for i, c in enumerate(COLORS))
                  + f" ELSE {len(COLORS)} END")
# Sorting a search by a column (qsort): its key, and whether the first click goes high to low. Without one the
# search is in best match order.
QSORTS = {
    "name": (lambda c: (c.get("name") or "").casefold(), False),
    "title": (lambda c: (c.get("current_title") or "").casefold(), False),
    "company": (lambda c: (c.get("current_company") or "").casefold(), False),
    "location": (lambda c: (c.get("location") or "").casefold(), False),
    "contacted": (lambda c: c.get("last_contacted_at") or "", True),
    "updated": (lambda c: c.get("updated_at") or "", True),
    "added": (lambda c: c.get("id") or 0, True),
    "job": (lambda c: (c.get("main_job") or "\U0010ffff").casefold(), False),
    "stage": (lambda c: (c.get("main_stage") or "\U0010ffff").casefold(), False),
}
RANK_POOL = 500  # a search with highlights or a column sort ranks this many best matches


def color_info(color: str | None, who: str = "") -> dict[str, Any]:
    """What a colour bubble says and does: its name, letter, the colours a click and a right-click go to, and
    the label for screen readers. With the person's name it reads "Daniel Example: color red. Click for orange." so a list of bubbles has a
    different name for each. The tooltip (title) adds that Shift+Enter goes back one color."""
    color = color if color in COLORS else None
    nxt, prev = next_color(color, 1), next_color(color, -1)
    name = color or "none"
    go = f"Click for {nxt}" if nxt else "Click to clear it"
    back = "Shift+Enter, Shift-click or right-click goes back one color."
    lead = f"{who}: color" if who else "Color:"
    return {"color": color or "", "name": name, "letter": COLOR_LETTERS.get(color or "", ""),
            "next": nxt or "none", "prev": prev or "none", "aria": f"{lead} {name}. {go}.",
            "title": f"{lead} {name}. {go}. {back}"}


TABLE_SORTS = {
    "color": COLOR_RANK_SQL,
    "name": "lower(c.name)", "title": "lower(coalesce(c.current_title, ''))",
    "company": "lower(coalesce(c.current_company, ''))", "location": "lower(coalesce(c.location, ''))",
    "contacted": "coalesce(c.last_contacted_at, '')", "updated": "c.updated_at", "added": "c.id",
    # the person's main job (an open one first, then the latest move) and the stage they are in there
    "job": "lower(coalesce((SELECT j.title FROM applications a JOIN jobs j ON j.id = a.job_id WHERE a.candidate_id = c.id "
           "ORDER BY (j.status = 'open') DESC, a.stage_changed_at DESC, a.id DESC LIMIT 1), ''))",
    "stage": "lower(coalesce((SELECT a.stage FROM applications a JOIN jobs j ON j.id = a.job_id WHERE a.candidate_id = c.id "
             "ORDER BY (j.status = 'open') DESC, a.stage_changed_at DESC, a.id DESC LIMIT 1), ''))",
}
EMPTY_LAST = ("job", "stage")  # people with no job sort after everyone, in either direction


class CandidateIn(BaseModel):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    linkedin_url: str | None = None
    website: str | None = None
    current_title: str | None = None
    current_company: str | None = None
    location: str | None = None
    about: str | None = None
    tags: str | list[str] | None = None
    source: str | None = None
    last_contacted_at: str | None = None
    links: str | list[str] | None = None


def _ago(iso: str | None, now: datetime | None = None) -> str:
    """'today', 'yesterday', '3 days ago'... counted in calendar days on this computer's clock, so something
    from 11 PM last night is 'yesterday' at 1 AM, not 'today'."""
    dt = to_dt(iso)
    if not dt:
        return "never"
    now = now or datetime.now(timezone.utc)
    if dt > now + timedelta(minutes=1):
        return "upcoming"
    days = max(0, actions.local_days(dt, now))
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 60:
        return f"{days} days ago"
    if days < 730:
        return f"{days // 30} months ago"
    return f"{days // 365} years ago"


def _days_short(iso: str | None, now: datetime | None = None) -> str:
    """'12d' for a pipeline card's time in stage (calendar days on this computer's clock)."""
    dt = to_dt(iso)
    if not dt:
        return "0d"
    return f"{max(0, actions.local_days(dt, now or datetime.now(timezone.utc)))}d"


IV_TIME = actions.IV_TIME  # interview times say their zone


def _local(iso: str | None, fmt: str = "%a %b %-d, %-I:%M %p") -> str:
    dt = to_dt(iso)
    if not dt:
        return ""
    local = as_local(dt)
    try:
        return local.strftime(fmt)
    except ValueError:  # Windows strftime has no %-d
        return local.strftime(fmt.replace("%-", "%#"))


def _local_date(iso: str | None) -> str:
    """'2026-11-04': a timestamp's day on this computer's clock (a plain day stays as it is)."""
    v = iso or ""
    if "T" not in v:
        return v[:10]
    dt = to_dt(v)
    return as_local(dt).date().isoformat() if dt else v[:10]


def _shown(field: str, value: Any) -> str:
    if value in (None, "", []):
        return ""
    if field == "work_history":
        n = len(value) if isinstance(value, list) else 0
        return f"{n} role{'' if n == 1 else 's'}"
    if field == "last_contacted_at":
        return str(value)[:10]
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text if len(text) <= 60 else text[:57].rstrip() + "..."


def _role(r: dict[str, Any]) -> str:
    return " at ".join(x for x in (r.get("title"), r.get("company")) if x) or "a role"


def _span(r: dict[str, Any]) -> str:
    return f"{r.get('start') or '?'} to {r.get('end') or 'now'}"


def history_change(old: Any, new: Any) -> str:
    """Which work history roles changed: 'Senior Engineer at Acme to Staff Engineer at Acme; added PM at Ramp'."""
    old = [r for r in old if isinstance(r, dict)] if isinstance(old, list) else []
    new = [r for r in new if isinstance(r, dict)] if isinstance(new, list) else []
    key = lambda r: (str(r.get("title") or "").casefold().strip(), str(r.get("company") or "").casefold().strip())
    left, right, parts = list(old), list(new), []
    for r in new:  # the same role on both sides: only its dates can have changed
        hit = next((o for o in left if key(o) == key(r)), None)
        if hit is not None:
            left.remove(hit)
            right.remove(r)
            if (hit.get("start"), hit.get("end")) != (r.get("start"), r.get("end")):
                parts.append(f"{_role(r)} now {_span(r)} (was {_span(hit)})")
    for o, r in zip(left, right):
        parts.append(f"{_role(o)} to {_role(r)}")
    parts += [f"added {_role(r)}" for r in right[len(left):]]
    parts += [f"removed {_role(o)}" for o in left[len(right):]]
    return "; ".join(parts)


def change_lines(data: Any) -> list[str]:
    """A change entry's old and new values: ['Company: Acme to Initech', 'Cleared email (was ana@x.com)']."""
    if not isinstance(data, dict) or not isinstance(data.get("new"), dict):
        return []
    old = data.get("old") if isinstance(data.get("old"), dict) else {}
    out = []
    for k, v in data["new"].items():
        label = FIELD_LABELS.get(k, k.replace("_", " "))
        cap = label[:1].upper() + label[1:]
        was, now = _shown(k, old.get(k)), _shown(k, v)
        if k == "work_history" and was and now and (what := history_change(old.get(k), v)):
            out.append(f"{cap}: {what}")
        elif not now:
            out.append(f"Cleared {label}" + (f" (was {was})" if was else ""))
        elif not was:
            out.append(f"Added {label}: {now}")
        else:
            out.append(f"{cap}: {was} to {now}")
    return out


def ai_change_text(a: dict[str, Any]) -> str:
    """An AI action's line on Changes; interview moves and cancels say when, in local time."""
    old, new = a.get("old_data") or {}, a.get("new_data") or {}
    if a["kind"] == "interview_move" and old.get("at") and new.get("at"):
        return f"{a['summary']} (was {_local(old['at'])}, now {_local(new['at'])})"
    if a["kind"] == "interview_cancel" and old.get("at"):
        return f"{a['summary']} (it was set for {_local(old['at'])})"
    return a["summary"]


def profile_label(url: str | None) -> str:
    """'LinkedIn' only for a linkedin.com address (or a subdomain of it), else 'Profile'."""
    host = (urlsplit(url or "").hostname or "").lower()
    return "LinkedIn" if host == "linkedin.com" or host.endswith(".linkedin.com") else "Profile"


def _history_from_text(text: str) -> list[dict[str, Any]]:
    """One role per line: Title | Company | Start | End."""
    out = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split("|")] + ["", "", "", ""]
        out.append({"title": parts[0], "company": parts[1], "start": parts[2], "end": parts[3]})
    return out


def _history_to_text(entries: list[dict[str, Any]]) -> str:
    return "\n".join(" | ".join(e.get(k) or "" for k in ("title", "company", "start", "end")).rstrip(" |")
                     for e in entries)


def current_theme(store: Store) -> str:
    """The saved color theme, or the default when nothing valid is saved."""
    return saved_theme(store)


def today_local() -> str:
    """Today's date (YYYY-MM-DD) in the person's time zone: the note form's starting day."""
    return actions.local_time(datetime.now(timezone.utc).isoformat(), "%Y-%m-%d")


def key_cookie_name(key: str) -> str:
    """Cookies are shared by every port on 127.0.0.1, so each install's cookie gets its own name."""
    return "talent_key_" + hashlib.sha256(key.encode()).hexdigest()[:10]


def flash_cookie_name(key: str) -> str:
    return "talent_flash_" + hashlib.sha256(key.encode()).hexdigest()[:10]


def _flash_sig(key: str, raw: str) -> str:
    return hmac.new(paths.subkey(key, "flash"), raw.encode(), hashlib.sha256).hexdigest()[:32]


def encode_flash(key: str, messages: dict[str, str]) -> str:
    limit = FLASH_CHARS
    while True:  # names in other scripts take several bytes each: shorten until the cookie surely fits
        kept = {k: (v if len(v) <= limit else v[:limit - 3].rstrip() + "...") for k, v in messages.items()}
        raw = base64.urlsafe_b64encode(json.dumps(kept).encode()).decode().rstrip("=")
        if len(raw) <= FLASH_COOKIE_CHARS or limit <= 80:
            return raw + "." + _flash_sig(key, raw)
        limit = limit * 2 // 3


def decode_flash(value: str, key: str | None = None) -> dict[str, str]:
    """The messages in a flash cookie. With key, only when the signature is ours; {} otherwise."""
    raw, _, sig = (value or "").strip('"').partition(".")
    if key is not None and not (sig and hmac.compare_digest(sig.encode(), _flash_sig(key, raw).encode())):
        return {}
    try:
        data = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    except (ValueError, TypeError):
        return {}
    return {k: str(v) for k, v in data.items() if k in FLASH_KEYS and v} if isinstance(data, dict) else {}


def plain_snippet(snippet: str | None) -> str | None:
    """A search snippet without the highlight markers, for JSON."""
    return snippet.replace(HL_START, "").replace(HL_END, "") if snippet else snippet


def safe_local_path(path: str) -> bool:
    """A path on this server: not '//host', '/\\host' or anything a browser could read as another site."""
    return (path.startswith("/") and not path.startswith(("//", "/\\")) and "\\" not in path
            and not any(ch.isspace() or ord(ch) < 32 for ch in path))


def tuck_import_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Changes shows one row per import: the per-person edits it made go under it (its "children"), not
    beside it. An edit is the import's when it was written while that import ran."""
    imports = [r for r in rows if r.get("span")]
    out: list[dict[str, Any]] = []
    for r in rows:
        if r.get("by_import"):
            home = next((i for i in imports if i["span"][0] <= r["at"] <= i["span"][1]), None)
            if home is not None:
                home.setdefault("children", []).append(r)
                continue
        out.append(r)
    return out


def create_app(store: Store, search: SearchService | None = None, key: str | None = None) -> FastAPI:
    search = search or SearchService(store, TypesenseIndex.from_env())
    key = key or paths.app_key()
    cookie_name = key_cookie_name(key)
    reports.apply_zone(store)  # times show in the recruiter's own zone
    flash_name = flash_cookie_name(key)
    locked_logged = [float("-inf")]  # monotonic time can be under 60s on a just-booted computer
    app = FastAPI(title="Talent Search", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    res = resource_dir()
    templates = Jinja2Templates(directory=str(res / "templates"))
    env = templates.env
    env.filters["snippet"] = snippet_html
    env.filters["date"] = _local_date
    env.filters["ago"] = _ago
    env.filters["days_short"] = _days_short
    env.filters["local"] = _local
    env.filters["day"] = actions.day_text  # a date, Windows-safe
    env.globals["IV_TIME"] = IV_TIME
    env.globals["color_info"] = color_info
    env.globals["COLORS"] = COLORS
    env.globals["local_zone"] = lambda: interviews.zone_label(as_local(datetime.now(timezone.utc)))
    env.globals["computer_zone"] = lambda: datetime.now().astimezone().tzname() or ""
    env.globals["user_zone"] = lambda: reports.user_zone(store)
    env.globals["shown_zone_name"] = lambda: reports.user_zone(store) or reports.fallback_zone(store)
    env.globals["common_zones"] = reports.COMMON_ZONES
    env.globals["zone_options"] = reports.zone_options
    env.globals["computer_on_utc"] = lambda: reports.computer_on_utc()
    env.filters["claude_link"] = recipes.claude_link
    env.filters["change_lines"] = change_lines
    env.filters["profile_label"] = profile_label
    env.filters["link_label"] = link_label
    # Saved addresses are checked again each time a page shows them: only http(s) web addresses, one plain email
    # address and a plain phone number become links (see links.web_href); anything else shows as text.
    env.filters["web_href"] = web_href
    env.filters["mail_href"] = mail_href
    env.filters["tel_href"] = tel_href
    env.globals["version"] = __version__
    env.globals["theme"] = lambda: current_theme(store)  # base.html puts it on <html>, so there is no flash of another theme
    env.globals["themes"] = THEMES
    env.globals["guarded_sites"] = [d for d, _ in site_guard.GUARDED_SITES]  # listed under Stricter site guards
    env.globals["guard_cap"] = site_guard.CAP
    env.globals["sample_ids"] = lambda: sample_ids(store)  # templates badge sample people and jobs
    env.globals["update_banner"] = lambda: updates.banner(store)  # Today and Settings show a newer version
    env.globals["claude_needs_restart"] = lambda: integrations.claude_needs_restart()  # the restart toast on every page
    env.globals["tour_payload"] = lambda request: tour_for_page(request)  # base.html draws the tour from this
    env.globals["ai_status_note"] = lambda job_id: ai_status_note(store, job_id)
    env.globals["ai_contacts_change"] = lambda key: review.contacts_change(store, key)  # "Contacts changed by your AI app"
    env.globals["ai_email_changes"] = lambda job_ids=None: review.email_changes(store, job_ids)  # job emails it set
    env.globals["job_label"] = actions.job_label
    env.globals["followups"] = lambda job_id: followups_for(job_id)
    env.globals["elsewhere_badges"] = lambda job_id: outreach.board_badges(store, job_id)  # "In play at 1 other client"
    env.globals["interview_outcomes"] = INTERVIEW_OUTCOME_LABELS
    env.globals["interview_choices"] = INTERVIEW_RESULT_CHOICES  # Today's buttons: the interviewer's word
    env.globals["interview_form_choices"] = INTERVIEW_FORM_CHOICES  # the profile's How it went menu
    env.globals["verdict_choices"] = interviews.VERDICT_CHOICES  # one interviewer's own verdict (Decide)
    env.globals["interview_label"] = interview_label  # 'Strong yes', 'Mixed', 'Passed'
    env.globals["interview_note"] = interview_note
    env.globals["unlisted_label"] = interviews.UNLISTED_LABEL
    env.globals["feedback_unlisted"] = lambda t, by: interviews.is_unlisted(t, by)
    env.globals["inhouse"] = lambda: actions.inhouse(store)  # "Hiring team" wording instead of "Client"
    env.globals["hiring_for_answered"] = lambda: actions.hiring_for_answered(store)
    env.globals["move_reasons"] = lambda: actions.reasons(store)
    env.globals["shortlist_waiting"] = lambda job_id: shortlist.waiting(store, job_id)
    env.globals["job_head"] = lambda job_id: job_head(job_id)  # the header every job tab shares
    env.globals["linkedin_prompt"] = lambda: recipes.save_from_linkedin(guard=site_guard.enabled(store))  # Add pages
    env.globals["offers_on"] = lambda job_id: offers.on_job(store, job_id)  # board cards: "Offer out 3 days"
    env.globals["offers_of"] = lambda candidate_id: offers.of_candidate(store, candidate_id)
    env.globals["stage_groups_of"] = lambda job_id: {  # each stage's funnel step (in-house has no Submitted)
        k: ("screening" if g == "submitted" and actions.inhouse(store) else g)
        for k, g in reports.stage_groups(store, job_id).items()}
    env.globals["funnel_choices"] = lambda: reports.funnel_choices(actions.inhouse(store))
    app.mount("/static", StaticFiles(directory=str(res / "static")), name="static")

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # The server only listens on 127.0.0.1, but a web page in the same browser
        # could still try to reach it. Block DNS-rebinding (foreign Host header)
        # and cross-site requests (CSRF) before any handler runs.
        host_header = (request.headers.get("host") or "").strip().lower()
        if _hostname(host_header) not in LOCAL_HOSTS:
            return PlainTextResponse("Forbidden", status_code=403)
        request.state.unlocked = has_key(request)
        path = request.url.path
        if not request.state.unlocked and path not in OPEN_PATHS and not path.startswith("/static/"):
            return locked(request)
        request.state.flash = decode_flash(request.cookies.get(flash_name, ""), key)
        fetch_site = (request.headers.get("sec-fetch-site") or "").lower()
        if request.method in UNSAFE_METHODS:
            origin = request.headers.get("origin")
            if origin is not None:
                # Sandboxed frames, file:// pages and some redirects send "null": never ours.
                # Otherwise the origin must be exactly this server, port included.
                if origin.strip().lower() == "null" or urlsplit(origin.strip().lower()).netloc != host_header:
                    return PlainTextResponse("Forbidden", status_code=403)
            elif fetch_site and fetch_site not in ("same-origin", "none"):
                return PlainTextResponse("Forbidden", status_code=403)
            # With neither header (curl, scripts, very old browsers) we allow it: browsers
            # always send at least one of them on a cross-site request, so this can't be CSRF.
        elif request.url.path in DOWNLOADS and fetch_site in ("cross-site", "same-site"):
            return PlainTextResponse("Forbidden", status_code=403)
        local = LOCAL_VIEW.set(True)  # this window may filter by private tags; an AI app's server never can
        try:
            response = await call_next(request)
        finally:
            LOCAL_VIEW.reset(local)
        flash_to_cookie(request, response)
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", CSP)
        # pages, the API, the export and backups are never kept; static files are kept but always rechecked, so an
        # update never runs the old script (the ETag makes the recheck a cheap 304)
        response.headers["Cache-Control"] = "no-cache" if path.startswith("/static/") else "no-store"
        return response

    def flash_to_cookie(request: Request, response: Response) -> None:
        """A redirect's ?notice= (or error) moves into the flash cookie; a page that showed it clears it."""
        if response.status_code in REDIRECTS and "location" in response.headers:
            target = urlsplit(response.headers["location"])
            pairs = parse_qsl(target.query, keep_blank_values=True)
            messages = {k: v for k, v in pairs if k in FLASH_KEYS and v}
            if messages or any(k in FLASH_KEYS for k, _ in pairs):
                rest = urlencode([(k, v) for k, v in pairs if k not in FLASH_KEYS])
                response.headers["location"] = target._replace(query=rest).geturl()
            if messages:
                response.set_cookie(flash_name, encode_flash(key, messages), max_age=FLASH_MAX_AGE, httponly=True,
                                    samesite="strict", path="/")
                return
        shown = (request.method == "GET" and not is_htmx(request) and response.status_code not in REDIRECTS
                 and response.headers.get("content-type", "").startswith("text/html"))
        if request.cookies.get(flash_name) and shown:
            response.delete_cookie(flash_name, path="/", httponly=True, samesite="strict")

    def has_key(request: Request) -> bool:
        given = request.cookies.get(cookie_name) or request.headers.get(KEY_HEADER) or ""
        return hmac.compare_digest(given.encode(), key.encode())

    def locked(request: Request) -> Response:
        if request.url.path.startswith("/api/"):
            resp: Response = JSONResponse({"detail": LOCKED}, status_code=401)
        else:  # only the way to unlock: every other link would land on this page again
            resp = templates.TemplateResponse(request, "locked.html", {"message": LOCKED_PAGE}, status_code=401)
            if time.monotonic() - locked_logged[0] > 60:  # the same hint in the serve log, once a minute at most
                locked_logged[0] = time.monotonic()
                log.info(LOCKED_LOG)
        for k, v in (("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"),
                     ("Referrer-Policy", "same-origin"), ("Content-Security-Policy", CSP), ("Cache-Control", "no-store")):
            resp.headers[k] = v
        return resp

    @app.get("/launch")
    def launch(request: Request, code: str = ""):
        """The app icon and `talent open` come here with a one-time code; it leaves a cookie that unlocks the window."""
        if not (request.state.unlocked or paths.use_launch_code(code)):
            return locked(request)
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(cookie_name, key, max_age=KEY_MAX_AGE, httponly=True, samesite="strict", path="/")
        return resp

    def page(request: Request, name: str, status_code: int = 200, **ctx: Any) -> HTMLResponse:
        return templates.TemplateResponse(request, name, {"engine": search.engine, **ctx}, status_code=status_code)

    def is_htmx(request: Request) -> bool:
        return bool(request.headers.get("HX-Request"))

    def back(request: Request, default: str = "/", notice: str = "", error: str = "",
             link: tuple[str, str] | None = None) -> RedirectResponse:
        """Redirect to the page the form was on, with an optional one-line message (shown by base.html)."""
        ref = request.headers.get("referer") or ""
        host = (request.headers.get("host") or "").lower()
        try:  # only a page of this very server, never '//other.site' or another port
            target = urlsplit(ref)
            ours = target.scheme in ("http", "https") and target.netloc.lower() == host and safe_local_path(target.path)
        except ValueError:
            ours = False
        path, query = (target.path, target.query) if ours else (urlsplit(default).path, urlsplit(default).query)
        params = [(k, v) for k, v in parse_qsl(query) if k not in ONE_SHOT_PARAMS]
        params += [(k, v) for k, v in (("notice", notice), ("flash_error", error)) if v]
        if notice and link and safe_local_path(link[1]):  # "Open Data Lead" beside the confirmation
            params += [("notice_href_text", link[0]), ("notice_href", link[1])]
        return RedirectResponse(path + ("?" + urlencode(params) if params else ""), status_code=303)

    def cand_or_404(candidate_id: int) -> dict[str, Any]:
        try:
            return store.get_candidate(candidate_id)
        except NotFound:
            raise HTTPException(404, "Candidate not found")

    def job_or_404(job_id: int) -> dict[str, Any]:
        try:
            return store.get_job(job_id)
        except NotFound:
            raise HTTPException(404, "Job not found")

    def _todos(job_id: int) -> list[dict[str, Any]]:
        today = datetime.now().astimezone().date().isoformat()
        return [{**s, "due_text": actions.due_text(s.get("due_on"), today),
                 "overdue": bool(s.get("due_on") and s["due_on"] < today)} for s in store.open_suggestions(job_id)]

    # ------------------------------------------------------------ overview
    def how_read_line(q: str, result: Any = None, cut: bool = False) -> str:
        """'How we read your search', for the Today and Candidates pages alike: the search in plain words, then what
        needed saying (a mistyped prefix, a repeated prefix, a form filter typed twice). Empty for plain words.
        cut: the search was too long and was cut (limits.py), which the line then says first."""
        line = _how_read(q, result)
        return " ".join(x for x in (limits.CUT_NOTE if cut else "", line) if x)

    def _how_read(q: str, result: Any = None) -> str:
        if not (q or "").strip() or store.lookup_exact(q)[0]:
            return ""
        pq = searchquery.parse_query(q)
        notes = list(getattr(result, "notes", None) or pq.notes)
        said = getattr(result, "understood", None)
        if said:  # "Looking for backend engineer in Boston, MA: 0 exact, 3 close"
            return getattr(result, "summary", None) or said
        if not (pq.structured or pq.operator_mode or notes):
            return ""
        return " ".join([pq.explain(), *notes]).strip()

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, q: str = "", location: str = "", title: str = "", tag: str = ""):
        q, cut = limits.cap_query(q)
        searching = bool(q or location or title or tag)
        result = search.search(q, location=location or None, title=title or None, tag=tag or None, limit=50)
        ctx = dict(result=result, q=q, location=location, title=title, tag=tag, total_all=store.count_candidates(),
                   searching=searching, how_read=how_read_line(q, result, cut))
        if is_htmx(request) and request.headers.get("HX-Target") == "results":
            if not searching:
                return page(request, "_overview.html", **ctx, **overview_ctx())
            return page(request, "_results.html", **ctx)
        return page(request, "index.html", **ctx, **overview_ctx())

    def overview_ctx() -> dict[str, Any]:
        people, sample_jobs = sample_ids(store)
        today = actions.action_items(store)
        next_steps: dict[str, Any] = {}
        if not today["items"]:  # nothing needs them: say what would help next, only the steps that apply
            try:
                dups = duplicates.count(store)
            except Exception:
                dups = 0
            try:
                claude_ok = integrations.claude_connected()
            except Exception:
                claude_ok = True  # can't tell: don't nag
            try:  # nothing connects on its own: the first-run screen says so and points at the Connect button
                any_ok = claude_ok or integrations.codex_connected() or integrations.lmstudio_connected()
            except Exception:
                any_ok = True
            next_steps = {"dups": dups, "claude": not claude_ok, "none_connected": not any_ok}
        return {"saved_searches": store.list_saved_searches(counts=True), "next_steps": next_steps,
                "today": today, "jobs": store.list_jobs("open"),
                "recent": store.recent_candidates(6), "recipes_plan": recipes.plan_my_day(),
                "real_count": store.count_candidates() - len(people), "has_sample": bool(people or sample_jobs)}

    @app.get("/search", response_class=HTMLResponse)
    def search_page(request: Request, q: str = "", location: str = "", title: str = "", tag: str = "",
                    offset: int = 0):
        """Advanced search: the page, its results alone for a live update, or the next cards for "Show more"."""
        offset = limits.bounded_int(offset)  # a hand-edited address can say anything: never past MAX_OFFSET
        q, cut = limits.cap_query(q)
        searching = bool(q or location or title or tag)
        result = search.search(q, location=location or None, title=title or None, tag=tag or None, limit=50,
                               offset=offset) if searching or offset else None
        ctx = dict(result=result, q=q, location=location, title=title, tag=tag, offset=offset,
                   total_all=store.count_candidates(), searching=searching, how_read=how_read_line(q, result, cut),
                   results_base="/search")
        if offset:
            return page(request, "_result_cards.html", **ctx)
        if is_htmx(request) and request.headers.get("HX-Target") == "results":
            return page(request, "_results.html", **ctx) if searching else HTMLResponse("")
        return page(request, "search.html", **ctx)

    @app.get("/search/suggest", response_class=HTMLResponse)
    def search_suggest(request: Request, q: str = ""):
        """The header search's dropdown: matching people, companies and skills, then always the advanced search."""
        q, cut = limits.cap_query(q)
        return page(request, "_suggest.html", items=suggest.suggestions(store, q), advanced=suggest.advanced_href(q),
                    cut=cut)

    # ------------------------------------------------------------ table
    def color_counts_here(q: str, tag: str, location: str, source: str, member: dict[str, Any], total: int,
                          color: str) -> dict[str, int]:
        """The numbers on the color chips: how many people of each color the current search and filters find (the
        chosen color itself is left out, so the chips still show what the other colors would give). One grouped
        query without a search; with one, a count per color, and the last color from the total."""
        base = {k: v for k, v in member.items() if k != "color"}
        if not q.strip():
            return store.color_counts(tag=tag or None, location=location or None, source=source or None, **base)
        out = {c: 0 for c in COLORS}
        out["none"] = 0
        all_total = total if not color else search.search(
            q, tag=tag or None, location=location or None, source=source or None, limit=1, **base, color=None).total
        if not all_total:
            return out
        names = [*COLORS, "none"]
        for name in names if color else COLORS:
            out[name] = search.search(q, tag=tag or None, location=location or None, source=source or None, limit=1,
                                      **base, color=name).total
        if not color:  # nobody is counted twice, so the untagged are what is left
            out["none"] = max(0, all_total - sum(out[c] for c in COLORS))
        return out

    def _attach_jobs(rows: list[dict[str, Any]]) -> None:
        """Give each person row main_job, main_job_id, main_stage and more_jobs (an open job first, then the latest move)."""
        ids = [r["id"] for r in rows]
        if not ids:
            return
        marks = ",".join("?" * len(ids))
        by: dict[int, list[dict[str, Any]]] = {}
        for a in store._rows(
                f"SELECT a.candidate_id, a.job_id, a.stage, j.title, j.company, j.status FROM applications a "
                f"JOIN jobs j ON j.id = a.job_id WHERE a.candidate_id IN ({marks}) "
                "ORDER BY (j.status = 'open') DESC, a.stage_changed_at DESC, a.id DESC", tuple(ids)):
            by.setdefault(a["candidate_id"], []).append(a)
        for r in rows:
            mine = by.get(r["id"]) or []
            if mine:
                r["main_job"] = mine[0]["title"] + (f" ({mine[0]['company']})" if mine[0]["company"] else "")
                r["main_job_id"], r["main_stage"], r["more_jobs"] = mine[0]["job_id"], mine[0]["stage"], len(mine) - 1

    def _amap() -> dict[str, str]:
        return store.skill_alias_map()

    def hl_pairs_of(value: Any) -> list[tuple[str, str]]:
        """The hl parameter as (pick, color) pairs: look-alike skill names the person merged count as one pick."""
        return picks.canon_pairs(searchquery.parse_hl(value), _amap())

    def pick_sql(pick: str) -> tuple[str, list[str]]:
        """SQL (on candidates c) that is true when the person matches this pick, and its parameters."""
        if picks.is_title(pick):
            return "(pick_title(c.current_title) = ?)", [picks.title_key(pick)]
        names = store.skill_group_names(pick)
        return ("EXISTS (SELECT 1 FROM candidate_tags ht WHERE ht.candidate_id = c.id AND ht.tag IN ("
                + ", ".join("?" for _ in names) + ") COLLATE NOCASE)"), names

    def hl_order_sql(hl_list: list[str]) -> tuple[str, list[str]]:
        """ORDER BY terms for the picks: most of them first, then the earlier pick wins (everyone stays)."""
        if not hl_list:
            return "", []
        parts = [pick_sql(h) for h in hl_list]
        count = "(" + " + ".join(sql for sql, _ in parts) + ") DESC, "
        params = [x for _, ps in parts for x in ps]
        return count + "".join(sql + " DESC, " for sql, _ in parts), [*params, *params]

    def hl_rank_hits(hits: list[Any], hl_list: list[str]) -> list[Any]:
        """A stable sort, so the order we already had (best match, colour, column) holds inside each highlight group."""
        if not hl_list:
            return hits
        am = _amap()

        def key(h: Any) -> tuple[int, ...]:
            flags = picks.person_hits(h.candidate.get("tags") or [], h.candidate.get("current_title"), hl_list, am)
            return (-sum(flags), *(not f for f in flags))
        return sorted(hits, key=key)

    def hl_slug(skill: str) -> str:
        """A short, safe id piece for a skill: 'c++' and 'c#' stay apart."""
        low = " ".join(str(skill).split()).lower()
        return re.sub(r"[^a-z0-9]+", "-", low).strip("-") + "-" + format(zlib.crc32(low.encode()) & 0xFFFF, "04x")

    def hl_href(base: dict[str, Any], hl_map: Any, skill: str | None = None, clear: bool = False,
                rid: Any = None, add_only: bool = False) -> str:
        """/candidates link with a pick (a skill, or "title:..." for a job title) toggled in (or out of) the highlight
        list; every other parameter kept. A pick keeps its color while it is picked; a new pick takes the first free
        color. add_only: never remove (a profile's chips). The #fragment names the chip to put keyboard focus on after
        the page reloads (see app.js): the same chip in the same row, else the chip in the highlight bar."""
        cur = dict(hl_map or {})
        frag = ""
        if skill is not None:
            k = picks.normalize_pick(skill)
            if k and not picks.is_title(k):
                k = picks.canon(k, _amap())
            if k in cur and not add_only:
                keys = list(cur)
                at = keys.index(k)
                del cur[k]
                left = list(cur)  # after a remove from the bar, focus goes to the next chip, else the one before it
                near = left[at] if at < len(left) else left[at - 1] if left else ""
                frag = (f"#chip-{rid}-{hl_slug(k)}" if rid is not None else
                        "#removed-" + quote(k, safe="") + (quote("@hlbar-" + hl_slug(near), safe="@") if near else ""))
            elif k and k not in cur and len(cur) < searchquery.HL_MAX:
                if add_only:  # a profile: the picks so far keep their colors, the new one takes the first free color
                    cur[k] = ""
                else:
                    cur[k] = next(c for c in searchquery.HL_PALETTE if c not in cur.values())
                frag = "" if add_only else f"#chip-{rid}-{hl_slug(k)}" if rid is not None else f"#hlbar-{hl_slug(k)}"
        if clear:
            cur = {}
            frag = "#hlcleared"
        rest = {k: v for k, v in base.items() if v not in ("", None) and k not in ("hl", "page_no", "more", "hl_add")}
        if cur:
            rest["hl"] = ",".join(f"{n}:{c}" if c else n for n, c in cur.items())
        return ("/candidates?" + urlencode(rest) if rest else "/candidates") + frag

    def hl_pos_of(tags: list[str], hl_map: Any) -> dict[str, dict[str, str]]:
        """tag (lower case) -> {key, color} for each of a person's skills that is a highlighted pick or merged into one."""
        am = _amap()
        marked = {k: c for k, c in (hl_map or {}).items() if not picks.is_title(k)}
        return {t.lower(): {"key": picks.canon(t, am), "color": marked[picks.canon(t, am)]}
                for t in tags if picks.canon(t, am) in marked}

    def hl_first(tags: list[str], hl_map: Any) -> list[str]:
        """A person's skills with the highlighted ones first, in click order."""
        am = _amap()
        first: list[str] = []
        for h in (hl_map or {}):
            if picks.is_title(h):
                continue
            first += [t for t in tags if picks.canon(t, am) == h and t not in first]
        return first + [t for t in tags if t not in first]

    def hl_shown(tags: list[str], hl_map: Any) -> int:
        """How many chips a row shows: four, or every highlighted skill it has if that is more."""
        am = _amap()
        marked = {h for h in (hl_map or {}) if not picks.is_title(h)}
        return max(4, sum(1 for t in tags if picks.canon(t, am) in marked))

    def _hits(c: dict[str, Any], hl_map: Any) -> list[bool]:
        return picks.person_hits(c.get("tags") or [], c.get("current_title"), list(hl_map or {}), _amap())

    def hl_edge(c: dict[str, Any], hl_map: Any) -> str:
        """The color of the first (highest priority) pick this person matches, or ''."""
        return next((col for hit, col in zip(_hits(c, hl_map), (hl_map or {}).values()) if hit), "")

    def hl_top(c: dict[str, Any], hl_map: Any) -> tuple[str, str]:
        """(pick label, color) of the first pick this person matches, or ('', '')."""
        return next(((picks.label(k), col) for hit, (k, col) in zip(_hits(c, hl_map), (hl_map or {}).items()) if hit), ("", ""))

    def hl_have(c: dict[str, Any], hl_map: Any) -> int:
        """How many of the picks this person matches (titles included)."""
        return sum(_hits(c, hl_map))

    def title_pick(c: dict[str, Any]) -> str:
        return picks.make_title_pick(c.get("current_title"))

    def pick_counts(hl_map: dict[str, str], where: str, params: tuple[Any, ...], rows: list[dict[str, Any]] | None
                    ) -> dict[str, dict[str, int]]:
        """pick -> {count, variants}: how many people in the current results match it (and, for a title, how many
        different exact titles that is). From the filter's SQL when we have it, else from the rows we read."""
        out: dict[str, dict[str, int]] = {}
        if not hl_map:
            return out
        picks_ = list(hl_map)
        if rows is None:
            parts = [pick_sql(h) for h in picks_]
            got = store._row("SELECT " + ", ".join(f"coalesce(sum({sql}), 0) AS n{i}" for i, (sql, _) in enumerate(parts))
                             + f" FROM candidates c {where}", (*[x for _, ps in parts for x in ps], *params))
            for i, h in enumerate(picks_):
                out[h] = {"count": int(got[f"n{i}"]), "variants": 0}
                if picks.is_title(h) and out[h]["count"]:
                    sql, ps = pick_sql(h)
                    extra = (" AND " if where else " WHERE ") + sql
                    vs = store._rows(f"SELECT lower(trim(c.current_title)) AS t FROM candidates c {where}{extra} GROUP BY t", (*params, *ps))
                    out[h]["variants"] = len(vs)
            return out
        am = _amap()
        for h in picks_:
            hit = [r for r in rows if picks.person_hits(r.get("tags") or [], r.get("current_title"), [h], am)[0]]
            out[h] = {"count": len(hit), "variants": len({" ".join(str(r.get("current_title") or "").lower().split()) for r in hit}) if picks.is_title(h) else 0}
        return out

    def hl_bar(hl_map: dict[str, str], keep: dict[str, Any], q: str, sort: str, dir: str, qsort: str, qdir: str,
               counts: dict[str, dict[str, int]] | None = None) -> list[dict[str, Any]]:
        base = {**keep, "q": q, "sort": sort, "dir": dir, "qsort": qsort if q else "", "qdir": qdir if q else ""}
        return [{"skill": h, "label": picks.label(h), "title": picks.is_title(h), "color": c, "href": hl_href(base, hl_map, h),
                 "n": i, "id": "hlbar-" + hl_slug(h), "count": (counts or {}).get(h, {}).get("count"),
                 "variants": (counts or {}).get(h, {}).get("variants", 0)}
                for i, (h, c) in enumerate(hl_map.items(), start=1)]

    def hl_hints(hl_map: dict[str, str], keep: dict[str, Any], q: str, sort: str, dir: str, qsort: str, qdir: str) -> list[dict[str, Any]]:
        """'Also 6 people with react.js. Treat as the same skill?' for picked skills that have a look-alike name that is
        not merged yet (at most two lines)."""
        out: list[dict[str, Any]] = []
        for h in hl_map:
            if picks.is_title(h) or len(out) >= 2:
                continue
            for pair in store.skill_lookalikes(limit=3, only=h):
                other = pair["b"] if pair["a"].lower() == h else pair["a"]
                other_count = pair["b_count"] if pair["a"].lower() == h else pair["a_count"]
                extra = other_count - pair["both"]
                if extra <= 0:
                    continue
                mine = pair["a"] if pair["a"].lower() == h else pair["b"]
                keep_name = pair["keep"]
                nxt = hl_href({**keep, "q": q, "sort": sort, "dir": dir, "qsort": qsort if q else "", "qdir": qdir if q else ""}, hl_map)
                out.append({"pick": h, "other": other, "extra": extra, "mine": mine, "keep": keep_name,
                            "alias": pair["other"], "next": nxt})
                break
        return out

    env.globals["hl_href"] = hl_href
    env.globals["hl_pos_of"] = hl_pos_of
    env.globals["hl_label"] = picks.label
    env.globals["title_pick"] = title_pick
    env.globals["hl_first"] = hl_first
    env.globals["hl_shown"] = hl_shown
    env.globals["hl_edge"] = hl_edge
    env.globals["hl_top"] = hl_top
    env.globals["hl_have"] = hl_have
    env.globals["hl_slug"] = hl_slug
    env.globals["safe_path"] = safe_local_path
    env.globals["bulk_max"] = lambda: BULK_MAX  # read when a page is drawn, so the Candidates page and the export agree

    def _table_build(request: Request, q: str = "", tag: str = "", location: str = "", source: str = "",
              sort: str = "color", dir: str = "", page_no: int = 1, more: int = 0, job: str = "",
              client: str = "", stage: str = "", pipe: str = "", days: str = "", color: str = "",
              color_pick: str = "",
              title: str = "", company: str = "", skills: str = "", skill_mode: str = "", remote: str = "",
              exp_min: str = "", exp_max: str = "", contacted: str = "", contacted_days: str = "",
              added_days: str = "", has_email: str = "", has_linkedin: str = "", new_after: str = "",
              ids: str = "", qsort: str = "", qdir: str = "", hl: str = "", size: str = "", per: int = 100,
              rows_only: bool = False):
        q, cut = limits.cap_query(q)
        page_no = limits.bounded_int(page_no, 1, 1, limits.MAX_PAGE)
        size = size.strip().lower()
        size = size if size in PAGE_SIZES else ""
        if size and not rows_only:  # "Show 100 / 250 / All": the page size is kept in the address
            per = BULK_MAX if size == "all" else int(size)
        pool = RANK_POOL if per <= 100 else max(RANK_POOL, per)  # the export ranks everyone it keeps
        hl_map = dict(hl_pairs_of(hl))  # pick -> color, in click order (sorts and colors, never filters); a pick is a skill or title:...
        hl_list = list(hl_map)
        # /candidates?ids=1,2,3 (from the in-chat table): exactly these people, ticked.
        id_list = list(dict.fromkeys(i for i in map(limits.id_param, ids.replace(" ", "").split(",")) if i is not None))[:BULK_MAX]
        new_after_id = limits.id_param(new_after)  # people above this id are new
        # The chips above the table are submit buttons: pressing the colour already chosen clears it.
        color = (color_pick if color_pick != color else "") if color_pick else color
        color = color.strip().lower()
        color = color if color in (*COLORS, "none") else ""
        if sort not in TABLE_SORTS:
            sort = "color"
        dir = dir if dir in ("asc", "desc") else ("asc" if sort == "color" else "desc")
        job_id = limits.id_param(job)
        pipe = pipe if pipe in opsreview.PIPES else ""
        day_n = limits.bounded_int(days, None, 0, 100_000) if days.strip().isdigit() else None
        # The "More filters" (searchquery.py): cleaned once, used for the search and kept in every link.
        more_params = searchquery.clean_params(dict(
            title=title, company=company, skills=skills, skill_mode=skill_mode, remote=remote, exp_min=exp_min,
            exp_max=exp_max, contacted=contacted, contacted_days=contacted_days, added_days=added_days,
            has_email=has_email, has_linkedin=has_linkedin))
        member = dict(job_id=job_id, client=client or None, stage=stage or None, pipe=pipe or None, days=day_n,
                      **searchquery.search_kwargs(more_params))
        sql_sort = TABLE_SORTS[sort]
        direction = "ASC" if dir == "asc" else "DESC"
        suggestion = None
        count_where: tuple[str, tuple[Any, ...]] | None = None  # the filter set, for the highlight counts
        count_hits: list[Any] | None = None
        if id_list:
            marks = ",".join("?" * len(id_list))
            rows = [store._hydrate(r) for r in store._rows(
                f"SELECT c.* FROM candidates c WHERE c.id IN ({marks}) ORDER BY c.name COLLATE NOCASE", tuple(id_list))]
            total = len(rows)
            q = ""
            result = None
        elif q.strip():
            member["color"] = color or None
            if qsort in QSORTS:  # the person picked a column to sort the search by; best match is the default
                result = search.search(q, tag=tag or None, location=location or None, source=source or None,
                                       limit=pool, offset=0, **member)
                _attach_jobs([h.candidate for h in result.hits])
                key, desc_first = QSORTS[qsort]
                reverse = (qdir != "asc") if desc_first else (qdir == "desc")
                ranked = hl_rank_hits(sorted(result.hits, key=lambda h: key(h.candidate), reverse=reverse), hl_list)
                start = (page_no - 1) * per
                rows = [h.candidate for h in ranked[start:start + per]]
            elif hl_list:  # best match first inside each highlight group, so rank a pool of the best matches
                result = search.search(q, tag=tag or None, location=location or None, source=source or None,
                                       limit=pool, offset=0, **member)
                ranked = hl_rank_hits(list(result.hits), hl_list)
                start = (page_no - 1) * per
                rows = [h.candidate for h in ranked[start:start + per]]
            else:
                result = search.search(q, tag=tag or None, location=location or None, source=source or None,
                                       limit=per, offset=(page_no - 1) * per, **member)
                rows = [h.candidate for h in result.hits]
            total = result.total
            suggestion = result.suggestion
            if hl_list:
                count_hits = list(result.hits)
                if len(count_hits) < total:  # the ranked pool was smaller than the results: read all of them
                    count_hits = list(search.search(q, tag=tag or None, location=location or None,
                                                    source=source or None, limit=BULK_MAX, offset=0, **member).hits)
        else:
            conds, params, _ = store.candidate_filters(tag=tag or None, location=location or None,
                                                       source=source or None, color=color or None, **member)
            where = ("WHERE " + " AND ".join(conds)) if conds else ""
            total = store._row(f"SELECT count(*) AS n FROM candidates c {where}", params)["n"]
            count_where = (where, tuple(params))
            if sort == "color":  # color order, newest first inside each colour (desc: untagged first, purple back to red)
                order = f"{sql_sort} {direction}, c.updated_at DESC, c.id DESC"
            elif sort in EMPTY_LAST:
                order = f"({sql_sort} = '') ASC, {sql_sort} {direction}, c.id DESC"
            else:
                order = f"{sql_sort} {direction}, c.id DESC"
            hl_sql, hl_params = hl_order_sql(hl_list)
            rows = [store._hydrate(r) for r in store._rows(
                f"SELECT c.* FROM candidates c {where} ORDER BY {hl_sql}{order} LIMIT ? OFFSET ?",
                (*params, *hl_params, per, (page_no - 1) * per))]
        _attach_jobs(rows)
        if rows_only:  # the export: exactly these rows, in this order
            return rows, total
        hl_counts: dict[str, dict[str, int]] = {}  # pick -> people with it in the current results (+ title variants)
        if hl_list:
            if count_where is not None:
                hl_counts = pick_counts(hl_map, count_where[0], count_where[1], None)
            else:
                hl_counts = pick_counts(hl_map, "", (), [h.candidate for h in count_hits] if count_hits is not None else rows)
        how_read = how_read_line(q, result if q.strip() else None, cut)  # "How we read your search", built from the parser
        range_note = ""
        if "exp_min" in more_params and "exp_max" in more_params and int(more_params["exp_min"]) > int(more_params["exp_max"]):
            range_note = (f"Years of experience at least {more_params['exp_min']} and at most {more_params['exp_max']} "
                          "can't both be true, so nobody matches. Swap the two numbers.")
        keep = {k: v for k, v in dict(new_after="" if new_after_id is None else new_after_id, tag=tag, location=location, source=source, job="" if job_id is None else job_id,
                                      client=client, stage=stage, pipe=pipe, color=color,
                                      days="" if not pipe or day_n is None else day_n,
                                      ids=",".join(map(str, id_list)), hl=searchquery.join_hl(hl_map.items()),
                                      size="" if size in ("", "100") else size, **more_params).items() if v != ""}
        ctx = dict(rows=rows, total=total, q=q, hl=hl_map, hl_bar=hl_bar(hl_map, keep, q, sort, dir, qsort, qdir, hl_counts), hl_hints=hl_hints(hl_map, keep, q, sort, dir, qsort, qdir), hl_titles=store.title_choices(60), hl_skills=store.skill_names_sorted(300), ticked=set(id_list), from_chat=len(id_list), tag=tag, location=location, source=source, sort=sort, dir=dir,
                   job=job_id or "", client=client, stage=stage, keep=keep, mf=more_params,
                   more_open=bool(tag or source or client or stage) or any(k in more_params for k in searchquery.MORE_KEYS),
                   active_chips=filter_chips(q, keep, sort, dir, job_id, more_params),
                   saved=store.list_saved_searches(counts=True), save_params=searchquery.clean_params({**keep, "q": q}),
                   min_years_note="exp_min" in more_params, how_read=how_read, range_note=range_note,
                   pipe_label=opsreview.pipe_label(pipe, day_n) if pipe else "", page_no=page_no, pages=max(1, (total + per - 1) // per), size=size or "100", shown=min(total, page_no * per),
                   suggestion=suggestion, corrected=bool(suggestion and result.corrected), color=color,
                   new_after=new_after_id, closest=bool(q.strip() and result.closest),
                   saved_notes=list(result.notes) if q.strip() else [],
                   qsort=qsort if q.strip() and qsort in QSORTS else "",
                   qdir=qdir if qdir in ("asc", "desc") else "",
                   color_counts=color_counts_here(q, tag, location, source, member, total, color),
                   private_hint=private_tags.search_hint(store, q, total) if not tag and LOCAL_VIEW.get() else "")
        if more and is_htmx(request):  # "Show more": just the next rows, which replace the button's row
            return page(request, "_table_rows.html", **ctx)
        return page(request, "table.html", **ctx,
                    tags=[*store.skill_names_sorted(5000), *(t for t in store.list_private_tags() if t["count"])], sources=store.list_sources(),
                    dup_count=duplicates.count(store),
                    **store.membership_choices(job_id))

    def hl_add_redirect(request: Request, typed: str) -> RedirectResponse:
        """The "Highlight a skill" box: a skill, or "title: Data Engineer", added as the next pick (the same color rules as a
        chip click). Comes back to the same table with the focus fragment app.js turns into a status line."""
        rest = {k: v for k, v in request.query_params.items() if k not in ("hl_add", "hl", "page_no", "more") and v != ""}
        cur = dict(hl_pairs_of(request.query_params.get("hl", "")))
        m = re.match(r"\s*titles?\s*:\s*(.*)$", typed, re.I)
        pick = picks.make_title_pick(m.group(1)) if m else picks.normalize_pick(typed)
        if m and not pick:
            frag = "#hlempty"
        elif not pick:
            frag = "#hlempty"
        else:
            if not picks.is_title(pick):
                pick = picks.canon(pick, _amap())
            if pick in cur:
                frag = f"#hlbar-{hl_slug(pick)}"
            elif len(cur) >= searchquery.HL_MAX:
                frag = "#hlfull"
            else:
                cur[pick] = next(c for c in searchquery.HL_PALETTE if c not in cur.values())
                frag = f"#hlbar-{hl_slug(pick)}"
        if cur:
            rest["hl"] = searchquery.join_hl(cur.items())
        return RedirectResponse(("/candidates?" + urlencode(rest) if rest else "/candidates") + frag, status_code=303)

    @app.get("/candidates", response_class=HTMLResponse)
    def table(request: Request, q: str = "", tag: str = "", location: str = "", source: str = "",
              sort: str = "color", dir: str = "", page_no: int = 1, more: int = 0, job: str = "",
              client: str = "", stage: str = "", pipe: str = "", days: str = "", color: str = "",
              color_pick: str = "",
              title: str = "", company: str = "", skills: str = "", skill_mode: str = "", remote: str = "",
              exp_min: str = "", exp_max: str = "", contacted: str = "", contacted_days: str = "",
              added_days: str = "", has_email: str = "", has_linkedin: str = "", new_after: str = "",
              ids: str = "", qsort: str = "", qdir: str = "", hl: str = "", size: str = ""):
        typed = (request.query_params.get("hl_add") or "").strip()
        if "hl_add" in request.query_params:
            return hl_add_redirect(request, typed)
        names = table.__code__.co_varnames[1:table.__code__.co_argcount]
        values = locals()
        return _table_build(request, **{k: values[k] for k in names})

    def _matching_ids(request: Request, raw: dict[str, str], count: bool = False) -> Any:
        """Everyone the Candidates table shows for these filters (the same ones its address carries), not only the
        page on screen, in the order the screen shows them, so "all of the results" in the bulk bar means all of
        them and Compare takes the top six shown. At most BULK_MAX people; with count, also how many matched."""
        args = {k: v for k, v in raw.items() if k in TABLE_QUERY and k != "color_pick"}
        rows, total = _table_build(request, per=BULK_MAX, rows_only=True, **args)
        found = [r["id"] for r in rows]
        return (found, total) if count else found

    @app.post("/candidates/bulk")
    async def candidates_bulk(request: Request):
        """App window only: set a color, add to a job or export, for the people ticked on the Candidates table (or
        every person in the results, when "all of the results" is ticked). There is no bulk delete, and the AI has
        no tool for any of this."""
        form = await request.form(max_fields=FORM_FIELDS_MAX)
        action = str(form.get("action") or "")
        matched_total = None  # how many people "all of the results" matched (more than the ids when that is cut off)
        if str(form.get("select_all") or "") == "1":
            ids, matched_total = _matching_ids(request, {k[2:]: str(v) for k, v in form.items() if k.startswith("f_")},
                                               count=True)
        else:
            ids = list(dict.fromkeys(int(v) for v in form.getlist("candidate_ids") if str(v).isdigit()))
        hl_pairs = hl_pairs_of(str(form.get("f_hl") or ""))
        if not ids:
            return back(request, "/candidates", error=COMPARE_TICK if action == "compare" else "Tick at least one person first.")
        n = len(ids)
        who = f"{n} {'person' if n == 1 else 'people'}"
        if action == "compare":
            if n < compare.MIN_PEOPLE:
                return back(request, "/candidates", error=COMPARE_TICK)
            q = [("ids", ",".join(map(str, ids[:compare.MAX_PEOPLE])))]
            if n > compare.MAX_PEOPLE:
                q.append(("of", str(n)))
            hl = searchquery.join_hl(hl_pairs_of(str(form.get("f_hl") or "")))
            if hl:
                q.append(("hl", hl))
            return RedirectResponse("/candidates/compare?" + urlencode(q), status_code=303)
        if action == "export":
            stamp = datetime.now().strftime("%Y-%m-%d")
            # the order the boxes came in (the screen's order), the same people and order as the xlsx
            return Response(xlsx_export.csv_in_order(store, ids[:BULK_MAX], hl_pairs,
                                                     include_notes=form.get("include_notes") == "1"),
                            media_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="talent-search-selected-{stamp}.csv"'})
        if action == "export_xlsx":
            rows = people_rows(ids)
            return xlsx_response(xlsx_export.table_workbook(store, rows, max(matched_total or 0, len(rows)), cap=BULK_MAX,
                                                            hl=hl_pairs, drop_empty=True),
                                 f"talent-search-selected-{datetime.now().strftime('%Y-%m-%d')}.xlsx")
        if action == "share":
            job_now = str(form.get("f_job") or "").strip()  # the Candidates job filter, when one is on
            return share_page(request, ids, hl=searchquery.join_hl(hl_pairs), job=job_now if job_now.isdigit() else "")
        if action == "color":
            try:
                shade = clean_color(str(form.get("color") or ""))
            except ValueError as exc:
                return back(request, "/candidates", error=str(exc))
            done = store.set_color_many(ids, shade)
            return back(request, "/candidates", notice=(f"Set the color to {shade} for {done} "
                                                        f"{'person' if done == 1 else 'people'}." if shade else
                                                        f"Cleared the color for {done} {'person' if done == 1 else 'people'}."))
        if action == "job":
            raw_job = str(form.get("job_id") or "")
            if not raw_job.isdigit():
                return back(request, "/candidates", error="Pick a job to add them to.")
            job = job_or_404(int(raw_job))
            try:
                stage = store.resolve_stage(job["id"], str(form.get("stage") or "").strip() or None)
            except ValueError as exc:
                return back(request, "/candidates", error=f"{exc} Nobody was added.")
            added = already = 0
            for cid in ids:
                if store._row("SELECT 1 AS x FROM applications WHERE candidate_id = ? AND job_id = ?", (cid, job["id"])):
                    already += 1
                    continue
                try:
                    store.add_to_pipeline(cid, job["id"], stage["name"])
                    added += 1
                except NotFound:
                    continue
            notice = f"Added {added} {'person' if added == 1 else 'people'} to {job['title']} at {stage['name']}."
            if already:
                notice += f" {already} {'was' if already == 1 else 'were'} already in it and stayed where they are."
            return back(request, "/candidates", notice=notice, link=(f"Open {job['title']}", f"/jobs/{job['id']}"))
        if action == "tag":
            new = split_tags(str(form.get("tag") or ""))
            if not new:
                return back(request, "/candidates", error="Type the tag to add first. Nothing was changed.")
            changed = had = skipped = 0
            for cid in ids:
                try:
                    cur = store.get_candidate(cid)["tags"] or []
                    have = {t.lower() for t in cur}
                    if all(t.lower() in have for t in new):
                        had += 1
                        continue
                    store.update_candidate(cid, tags=join_tags(split_tags([*cur, *new])), by="app")
                    changed += 1
                except (NotFound, ValueError):
                    skipped += 1
            notice = f"Added {', '.join(new)} to {changed} {'person' if changed == 1 else 'people'}."
            if had:
                notice += f" {had} already had {'it' if len(new) == 1 else 'them'}."
            if skipped:
                notice += f" {skipped} could not take another tag (their skills list is full)."
            return back(request, "/candidates", notice=notice + " You can undo each under Changes.")
        if action == "move":
            raw_job = str(form.get("job_id") or "")
            if not raw_job.isdigit():
                return back(request, "/candidates", error="Pick the job whose stage you want to change.")
            if not str(form.get("stage") or "").strip():
                return back(request, "/candidates", error="Type the stage to move them to. Nothing was moved.")
            job = job_or_404(int(raw_job))
            try:
                res = bulkmove.move_many(store, job["id"], ids, str(form.get("stage") or "").strip(), by="app",
                                         skip_ended=form.get("include_ended") != "1", backup=True)
            except ValueError as exc:
                return back(request, "/candidates", error=f"{exc} Nobody was moved.")
            missing = res.pop("missing")
            notice = bulkmove.summary({**res, "missing": 0}).replace(
                f"to {res['stage']}.", f"to {res['stage']} in {job['title']}.", 1)
            if missing:
                notice += (f" Skipped {missing} {'person' if missing == 1 else 'people'} who {'is' if missing == 1 else 'are'}"
                           " not in this job. Use Add to job for them.")
            if res["batch_id"]:
                notice += " A backup was saved first, and you can undo this move in one go under Changes."
                return back(request, "/candidates", notice=notice, link=("Open Changes", "/changes"))
            return back(request, "/candidates", notice=notice)
        return back(request, "/candidates", error=f"Pick what to do with the {who}: set a color, add a tag, add to a job, move a stage, or export.")

    def filter_chips(q: str, keep: dict[str, Any], sort: str, dir: str, job_id: int | None,
                     more: dict[str, str]) -> list[dict[str, str]]:
        """One chip per filter that is on, each linking to the same table with just that filter off."""
        names = {"tag": "Skill", "location": "Location", "source": "Found via", "client": "Client", "stage": "Stage",
                 "title": "Title", "company": "Company"}
        out: list[dict[str, str]] = []

        def chip(label: str, *drop: str) -> None:
            rest = {k: v for k, v in keep.items() if k not in drop}
            if "q" not in drop and q:
                rest["q"] = q
            rest.update(sort=sort, dir=dir)
            out.append({"label": label, "href": "/candidates?" + urlencode(rest)})

        for k, label in names.items():
            if keep.get(k):
                chip(f"{label}: {keep[k]}", k)
        if job_id is not None:
            chip("In one job", "job", "stage")
        if "skills" in more:
            chip(("All of: " if more.get("skill_mode") == "all" else "Any of: ") + more["skills"], "skills", "skill_mode")
        if "remote" in more:
            chip("Remote", "remote")
        if "exp_min" in more or "exp_max" in more:
            lo, hi = more.get("exp_min"), more.get("exp_max")
            chip(f"{lo} to {hi} years" if lo and hi else f"{lo}+ years" if lo else f"Up to {hi} years", "exp_min", "exp_max")
        c = more.get("contacted")
        if c:
            n = more.get("contacted_days", "")
            chip("Never contacted" if c == "never" else f"Last contacted over {n} days ago" if c == "older"
                 else f"Contacted in the last {n} days", "contacted", "contacted_days")
        if "added_days" in more:
            chip(f"Added in the last {more['added_days']} days", "added_days")
        if "has_email" in more:
            chip("Has email", "has_email")
        if "has_linkedin" in more:
            chip("Has LinkedIn", "has_linkedin")
        return out

    # ------------------------------------------------------ saved searches
    @app.post("/saved-searches")
    async def saved_search_create(request: Request):
        form = await request.form()
        params = searchquery.clean_params({k: str(v) for k, v in form.items()})
        try:
            row = store.save_search(str(form.get("search_name") or ""), params, by="app")
        except ValueError as exc:
            return back(request, "/candidates", error=str(exc))
        return RedirectResponse("/candidates?" + urlencode([*params.items(), ("notice", f"Saved search “{row['name']}”.")]),
                                status_code=303)

    @app.get("/saved-searches/{search_id}")
    def saved_search_open(search_id: int):
        """Open a saved search: the Candidates table with its words and filters, and note that it was looked at
        (so "new" counts only people added after now)."""
        try:
            row = store.get_saved_search(search_id)
        except NotFound:
            raise HTTPException(404, "That saved search isn't there any more.")
        after = store.saved_search_new_after(row)  # who is new is read before "looked at" moves it forward
        store.mark_search_viewed(search_id)
        extra = {"new_after": after}
        if not row["params"].get("q"):  # no search words to rank by: newest saved first, so the new people lead
            extra.update(sort="added", dir="desc")
        return RedirectResponse("/candidates?" + urlencode({**row["params"], **extra}), status_code=303)

    @app.post("/saved-searches/{search_id}/rename")
    async def saved_search_rename(request: Request, search_id: int):
        form = await request.form()
        try:
            row = store.rename_saved_search(search_id, str(form.get("search_name") or ""))
        except NotFound:
            raise HTTPException(404, "That saved search isn't there any more.")
        except ValueError as exc:
            return back(request, "/candidates", error=str(exc))
        return back(request, "/candidates", notice=f"Renamed to “{row['name']}”.")

    @app.post("/saved-searches/{search_id}/pin")
    def saved_search_pin(request: Request, search_id: int):
        """Keep a saved search first in the lists."""
        try:
            row = store.pin_saved_search(search_id, True)
        except NotFound:
            raise HTTPException(404, "That saved search isn't there any more.")
        return back(request, "/", notice=f"Pinned the saved search “{row['name']}”. It stays at the top.")

    @app.post("/saved-searches/{search_id}/unpin")
    def saved_search_unpin(request: Request, search_id: int):
        try:
            row = store.pin_saved_search(search_id, False)
        except NotFound:
            raise HTTPException(404, "That saved search isn't there any more.")
        return back(request, "/", notice=f"Unpinned the saved search “{row['name']}”.")

    @app.post("/saved-searches/{search_id}/delete")
    def saved_search_delete(request: Request, search_id: int):
        """The recruiter's own action: the AI has no tool that deletes a saved search."""
        try:
            row = store.delete_saved_search(search_id)
        except NotFound:
            raise HTTPException(404, "That saved search isn't there any more.")
        return back(request, "/candidates", notice=f"Deleted the saved search “{row['name']}”.")
    # ------------------------------------------------------- duplicates
    # ------------------------------------------------------------- spreadsheets (.xlsx)
    TABLE_QUERY = ("q", "tag", "location", "source", "sort", "dir", "job", "client", "stage", "pipe", "days", "color",
                   "color_pick", "title", "company", "skills", "skill_mode", "remote", "exp_min", "exp_max",
                   "contacted", "contacted_days", "added_days", "has_email", "has_linkedin", "new_after", "ids",
                   "qsort", "qdir", "hl", "size")

    def xlsx_response(data: bytes, name: str) -> Response:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name) or "talent-search.xlsx"
        return Response(data, media_type=xlsx.MIME, headers={"Content-Disposition": f'attachment; filename="{safe}"'})

    def people_rows(ids: list[int]) -> list[dict[str, Any]]:
        """These people as table rows (with their main job), in the order given."""
        ids = list(dict.fromkeys(ids))[:BULK_MAX]
        found: dict[int, dict[str, Any]] = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            marks = ",".join("?" * len(chunk))
            for r in store._rows(f"SELECT c.* FROM candidates c WHERE c.id IN ({marks})", tuple(chunk)):
                found[r["id"]] = store._hydrate(r)
        rows = [found[i] for i in ids if i in found]
        _attach_jobs(rows)
        return rows

    def parse_ids(raw: str) -> list[int]:
        return list(dict.fromkeys(i for i in map(limits.id_param, (raw or "").replace(" ", "").split(",")) if i is not None))[:BULK_MAX]

    FILTER_WORDS = (("q", "Search"), ("tag", "Skill"), ("location", "Location"), ("source", "Source"),
                    ("client", "Client"), ("stage", "Stage"), ("color", "Label color"), ("title", "Title"),
                    ("company", "Company"), ("skills", "Skills"), ("remote", "Remote"), ("exp_min", "Years of experience, at least"),
                    ("exp_max", "Years of experience, at most"), ("contacted_days", "Last contacted, days"),
                    ("added_days", "Added in the last days"))

    def filter_lines(args: dict[str, str]) -> list[tuple[str, str]]:
        """The Candidates filters in words for an About sheet: ('Location', 'Boston'). Highlights are listed apart."""
        out = [(label, " ".join(str(args[k]).split())) for k, label in FILTER_WORDS if args.get(k, "").strip()]
        out = [(label, private_tags.redact_filter(store, label, v)) for label, v in out]  # never print a private tag name
        job = str(args.get("job") or "").strip()
        if job.isdigit():
            try:
                j = store.get_job(int(job))
                out.append(("Job", j["title"] + (f" ({j['company']})" if j.get("company") else "")))
            except NotFound:
                pass
        if args.get("has_email") == "1":
            out.append(("Email", "has one"))
        if args.get("has_linkedin") == "1":
            out.append(("LinkedIn", "has one"))
        if args.get("ids", "").strip():
            out.append(("People", "only the ones picked in the chat"))
        return out

    def table_export_rows(request: Request) -> tuple[list[dict[str, Any]], int, dict[str, str]]:
        args = {k: request.query_params[k] for k in TABLE_QUERY if k in request.query_params}
        rows, total = _table_build(request, per=BULK_MAX, rows_only=True, **args)
        return rows, total, args

    @app.get("/candidates/export.xlsx")
    def candidates_export_xlsx(request: Request):
        """The Candidates table as a spreadsheet: the same address parameters as /candidates, every page of it."""
        rows, total, args = table_export_rows(request)
        data = xlsx_export.table_workbook(store, rows, total, filters=filter_lines(args), cap=BULK_MAX,
                                          hl=hl_pairs_of(args.get("hl", "")), drop_empty=True)
        return xlsx_response(data, f"talent-search-candidates-{datetime.now().strftime('%Y-%m-%d')}.xlsx")

    @app.get("/candidates/export.csv")
    def candidates_export_csv(request: Request):
        """The same people in the same order as export.xlsx, as the CSV this app can import again."""
        rows, _, args = table_export_rows(request)
        with_notes = request.query_params.get("notes") == "1"
        return Response(xlsx_export.csv_in_order(store, [r["id"] for r in rows], hl_pairs_of(args.get("hl", "")),
                                                 include_notes=with_notes),
                        media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition":
                                 f'attachment; filename="talent-search-candidates-{datetime.now().strftime("%Y-%m-%d")}.csv"'})

    @app.get("/export.xlsx")
    def export_xlsx_all():
        rows, total = _table_build_all()
        return xlsx_response(xlsx_export.table_workbook(store, rows, total),
                             f"talent-search-{datetime.now().strftime('%Y-%m-%d')}.xlsx")

    def _table_build_all() -> tuple[list[dict[str, Any]], int]:
        everyone = [r["id"] for r in store._rows("SELECT id FROM candidates ORDER BY lower(name), id")]
        rows: list[dict[str, Any]] = []
        for i in range(0, len(everyone), 5000):
            rows += people_rows(everyone[i:i + 5000])
        return rows, len(rows)

    def notes_choice(value: str, legacy: bool = False) -> str:
        return value if value in xlsx_export.NOTES_MODES else ("all" if legacy else "none")

    def share_page(request: Request, ids: list[int], job: str = "", contact: bool = False, notes: str = "none",
                   note: str = "", error: str = "", hl: str = "", rejected: bool = False,
                   leave_out: set[int] | None = None, leave_note: set[int] | None = None,
                   leave_rej: set[int] | None = None, for_me: bool = False) -> HTMLResponse:
        rows = people_rows(ids)
        try:
            rej_exits = xlsx_export.exits_in(store, [r["id"] for r in rows])
            rej_in = {k: [t for t, _ in v] for k, v in rej_exits.items()}
            rej_word = {k: xlsx_export.exit_word(v) for k, v in rej_exits.items()}
        except Exception:
            rej_in, rej_word = {}, {}
        if leave_rej is None:  # first visit: people rejected in a job are left out unless the recruiter unticks them
            leave_rej = set(rej_in)
        hl_pairs = hl_pairs_of(hl)
        job_id = limits.id_param(job)
        try:
            preview = xlsx_export.share_preview(store, [r["id"] for r in rows], hl=hl_pairs)
        except Exception:  # the preview is a nicety: the form still works without it
            preview = {"cols": [], "names": [], "jobs": {}}
        chosen = None
        if job_id:
            try:
                chosen = store.get_job(job_id)
            except NotFound:
                chosen = None
        pv = ((preview.get("jobs") or {}).get(str(chosen["id"]) if chosen else "", {}).get("in" if rejected else "out")
              or {"names": preview.get("names", []), "count": len(rows), "stage": False,
                  "people": [{"id": r["id"], "name": r["name"]} for r in rows]})
        try:
            notes_seen = xlsx_export.note_preview(store, [r["id"] for r in rows])
            no_match = xlsx_export.nobody_matches(store, [r["id"] for r in rows], hl_pairs)
        except Exception:
            notes_seen, no_match = {}, False
        try:
            about_seen = xlsx_export.about_preview(store, [r["id"] for r in rows])
        except Exception:
            about_seen = {}
        return page(request, "share.html", people=rows, ids=",".join(str(r["id"]) for r in rows),
                    count=len(rows), jobs=store.membership_choices()["job_choices"], job=job, contact=contact,
                    notes=notes, note=note, error=error, hl=searchquery.join_hl(hl_pairs), hl_words=xlsx_export.hl_words(xlsx_export.public_picks(store, hl_pairs)),
                    rejected=rejected, preview=preview, today=xlsx_export.stamp(),
                    file_name=xlsx_export.share_filename(chosen, None), job_title=(chosen or {}).get("title") or "",
                    pv=pv, notes_seen=notes_seen, no_match=no_match, about_seen=about_seen,
                    leave_out=leave_out or set(), leave_note=leave_note or set(),
                    rej_in=rej_in, rej_word=rej_word, leave_rej=leave_rej, for_me=for_me,
                    kept_ids={p["id"] for p in pv.get("people") or []})

    @app.get("/candidates/share", response_class=HTMLResponse)
    def candidates_share(request: Request, ids: str = "", job: str = "", hl: str = "", contact: str = "",
                         notes: str = "", rejected: str = ""):
        """The options for the spreadsheet a recruiter forwards to a hiring manager. /candidates/share?ids=1,2,3"""
        # contact and notes asked for in the link is "Export for me": a file for the recruiter, not one to forward.
        # An old notes=1 link now opens on the latest note; notes=all still asks for everything.
        mine = contact == "1" and notes not in ("", "none", "0")
        return share_page(request, parse_ids(ids), job=job.strip(), hl=hl, contact=contact == "1",
                          notes="latest" if notes == "1" else notes_choice(notes), rejected=rejected == "1", for_me=mine)

    @app.post("/candidates/share")
    async def candidates_share_file(request: Request):
        form = await request.form()
        ids = parse_ids(str(form.get("ids") or ""))
        if not ids:
            return back(request, "/candidates", error="Tick at least one person first.")
        raw_job = str(form.get("job_id") or "").strip()
        job_id = int(raw_job) if raw_job.isdigit() else None
        contact = form.get("include_contact") == "1"
        notes = notes_choice(str(form.get("notes") or ""), legacy=form.get("include_notes") == "1")
        note = str(form.get("note") or "")
        hl = searchquery.join_hl(hl_pairs_of(str(form.get("hl") or "")))
        rejected = form.get("include_rejected") == "1"
        leave_out = {int(v) for v in form.getlist("leave_out") if str(v).isdigit()}
        leave_note = {int(v) for v in form.getlist("leave_note") if str(v).isdigit()}
        leave_rej = {int(v) for v in form.getlist("leave_rej") if str(v).isdigit()}
        try:
            job = store.get_job(job_id) if job_id else None
        except NotFound:
            return share_page(request, ids, contact=contact, notes=notes, note=note, hl=hl, rejected=rejected,
                              leave_out=leave_out, leave_note=leave_note, leave_rej=leave_rej,
                              error="That job isn't there any more. Pick another or leave it empty.")
        typed_out = set(leave_out)
        if not job:  # no job picked: people marked rejected in some job stay out when their box is ticked
            leave_out = leave_out | (leave_rej & set(ids))
        if not [i for i in ids if i not in leave_out]:
            return share_page(request, ids, job=raw_job, contact=contact, notes=notes, note=note, hl=hl,
                              rejected=rejected, leave_out=typed_out, leave_note=leave_note, leave_rej=leave_rej,
                              error="Everyone is left out. Untick \"Leave this person out\" for at least one person.")
        if job and not xlsx_export.share_table(store, ids, job_id=job_id, include_rejected=rejected,
                                               leave_out=leave_out)["rows"]:
            return share_page(request, ids, job=raw_job, contact=contact, notes=notes, note=note, hl=hl,
                              rejected=rejected, leave_out=typed_out, leave_note=leave_note, leave_rej=leave_rej,
                              error=f"Nobody here is still in {job['title']}. Pick another job, or No job.")
        if job and not note.strip():
            note = f"Shortlist for {job['title']}"
        data, name, _ = xlsx_export.share_workbook(store, ids, include_contact=contact, notes=notes, job_id=job_id,
                                                    note=note, hl=hl_pairs_of(hl), include_rejected=rejected,
                                                    leave_out=leave_out, skip_notes=leave_note)
        return xlsx_response(data, name)

    @app.get("/candidates/compare", response_class=HTMLResponse)
    def candidates_compare(request: Request, ids: str = "", hl: str = "", of: str = "", view: str = "",
                           about: str = "", job: str = "", noabout: list[str] = Query(default=[])):
        """Two to six people side by side, with what is the same and what is different. Read-only. view=hm is the
        hiring manager view: always about one job (job=N), only the people still in play in it, nothing about the
        recruiter's own work, no other jobs or stages, no app links, ready to print. Without job=N it uses the one
        job everyone shares, or asks which job and shows nobody until one is picked. about=0 leaves the About row
        out of it."""
        hm = view == "hm"
        hl_pairs = hl_pairs_of(hl)  # pick -> color in click order; a color stays with its pick (skill or title:...)
        if hm:  # a page to send on never names a private tag, not even as a highlight
            hl_pairs = xlsx_export.public_picks(store, hl_pairs)
        hl_list = [h for h, _ in hl_pairs]
        hl_colors = dict(hl_pairs)
        no_about = hm and about == "0"
        hide_about_ids = {int(x) for v in noabout for x in v.split(",") if x.strip().isdigit()} if hm else set()
        job_id = limits.id_param(job) or None
        asked = compare.parse_ids(ids)
        try:
            d = compare.build(store, asked)
        except ValueError as exc:
            return page(request, "compare.html", d=None, message=str(exc), hl=hl_list, hl_colors=hl_colors,
                        back_href="/candidates", hm=False, hide_chrome=False)
        people = d["people"]
        total = limits.bounded_int(of, 0, 0, limits.MAX_ID) if of.isdigit() else 0
        total = total if total > len(people) else d["asked"]
        ids_now = [p["id"] for p in people]
        if job_id is None:
            job_id = compare.shared_job(people)  # the one job everyone here is in, if there is one

        def href(path: str, ids_: list[int], **extra: str) -> str:
            q = [("ids", ",".join(map(str, ids_)))] + ([("hl", searchquery.join_hl(hl_pairs))] if hl_pairs else [])
            return path + "?" + urlencode(q + list(extra.items()))
        job_q = {"job": str(job_id)} if job_id else {}
        removes: dict[int, str] = {}
        if len(people) > compare.MIN_PEOPLE and not hm:
            for p in people:
                left = [i for i in ids_now if i != p["id"]]
                if len(left) > compare.MIN_PEOPLE:  # the next Remove button, or the one before it for the last person
                    at = ids_now.index(p["id"])
                    near = ids_now[at + 1] if at + 1 < len(ids_now) else ids_now[at - 1]
                    frag = f"#rm-{near}"
                else:
                    frag = "#compare-region"  # no Remove buttons left: focus the table
                removes[p["id"]] = href("/candidates/compare", left, **({"job": job} if job.strip().isdigit() else {})) + frag
        hidden = set(d["empty"]) | (set(compare.HM_HIDDEN) if hm else set())
        if no_about:
            hidden.add("about")
        hm_job_title = ""
        if hm:
            the_job = None
            if job_id:
                try:
                    the_job = store.get_job(job_id)
                except (KeyError, LookupError, ValueError):
                    the_job = None
            if the_job is None:  # no job picked (or not a saved one): ask which, and show nobody until then
                choices, shared = compare.job_choices(people)
                return page(request, "compare.html", d=None, hm=True, hide_chrome=True, hl=hl_list, hl_colors=hl_colors,
                            back_href=href("/candidates", ids_now), message="",
                            hm_choose=[{**j, "href": href("/candidates/compare", ids_now, view="hm", job=str(j["job_id"]))}
                                       for j in choices],
                            hm_choose_shared=shared, hm_job_missing=bool(job_id),
                            full_href=href("/candidates/compare", ids_now))
            hm_job_title = the_job.get("title") or "this job"
            kept, not_in, out = compare.scope_to_job(people, job_id)
            people = [{**p, "links": compare.public_links(p["links"]),  # no email or phone in a page to forward
                       "about": xlsx_export.strip_contact(p.get("about") or "")[0]} for p in kept]
            hm_left_out = compare.job_left_out_note(not_in, out)
            if len(people) < compare.MIN_PEOPLE:
                return page(request, "compare.html", d=None, hm=True, hide_chrome=True, hl=hl_list, hl_colors=hl_colors,
                            back_href=href("/candidates", ids_now), hm_job_title=hm_job_title,
                            message=(hm_left_out + " " if hm_left_out else "")
                            + f"Fewer than two people are still in play in {hm_job_title}, so there is nothing to compare.")
            d = compare.rebuild_for(d, people)
            hidden = set(d["empty"]) | set(compare.HM_HIDDEN) | ({"about"} if no_about else set())
            hidden |= set(compare.empty_rows(people))
        else:
            hm_left_out = ""
        rows = [(k, label) for k, label in compare.ROWS if k not in hidden]
        share_q = [("ids", ",".join(map(str, ids_now)))] + ([("hl", searchquery.join_hl(hl_pairs))] if hl_pairs else [])
        return page(request, "compare.html", d=d, message="", hl=hl_list, hl_colors=hl_colors, total=total,
                    capped=total > len(people), share_href="/candidates/share?" + urlencode(share_q),
                    removes=removes, back_href=href("/candidates", ids_now), names=compare.short_names(people),
                    rows=rows, skill_groups=compare.skill_groups(d, hl_list), hm=hm, hide_chrome=hm,
                    no_about=no_about, hide_about_ids=hide_about_ids, hm_left_out=hm_left_out,
                    hm_form_ids=",".join(str(p["id"]) for p in people), hm_form_hl=searchquery.join_hl(hl_pairs),
                    hm_form_job=str(job_id) if hm and job_id else "", hm_job_title=hm_job_title,
                    hm_head="Hiring manager comparison" if hm else "",
                    hl_have=compare.hl_counts(people, hl_list) if hl_list else {}, title_hit=compare.title_hits(people, hl_list) if hl_list else {},
                    hm_href=href("/candidates/compare", ids_now, view="hm", **job_q),
                    about_href=href("/candidates/compare", ids_now, view="hm", **job_q, **({} if no_about else {"about": "0"})),
                    full_href=href("/candidates/compare", ids_now))

    @app.get("/candidates/duplicates", response_class=HTMLResponse)
    def duplicates_page(request: Request, shown: int = 50, reason: str = "", view: str = ""):
        if view != "pairs":
            return duplicate_clusters_page(request, shown)
        shown = max(50, min(shown, 2000))
        every = duplicates.find_pairs(store)
        want = duplicates.reason_slug(reason)
        pairs = duplicates.filter_pairs(every, want)
        total = len(pairs)
        rows = []
        for p in pairs[:shown]:
            a, b = store.get_candidate(p["keep"]), store.get_candidate(p["other"])
            la, lb = duplicates.pair_labels(a, b)
            rows.append({**p, "a": a, "b": b, "a_label": la, "b_label": lb})
        return page(request, "duplicates.html", rows=rows, total=total, shown=shown, all_total=len(every),
                    reason=reason if want else "", reason_label=next((x[2] for x in duplicates.REASON_FILTERS
                                                                      if x[0] == reason), ""),
                    reasons=duplicates.reason_counts(every),
                    dismissed=len(duplicates.dismissed(store)), exact_count=len(duplicates.exact_matches(store)))

    def duplicate_clusters_page(request: Request, shown: int) -> HTMLResponse:
        """One card per group of profiles that may be one person ("Kim Haddad, 6 profiles"), 50 groups at a time."""
        shown = max(duplicates.CLUSTER_PAGE, shown)
        pairs = duplicates.find_pairs(store)
        found = duplicates.clusters(store, pairs)
        cards = duplicates.cluster_cards(store, found[:shown])
        merge_groups = sum(1 for c in cards if c["preticked"] and c["merge_in"])
        merge_profiles = sum(c["merge_in"] for c in cards if c["preticked"])
        return page(request, "duplicates_clusters.html", cards=cards, total=len(found), shown=shown,
                    merge_groups=merge_groups, merge_profiles=merge_profiles,
                    pair_total=len(pairs), people=sum(len(c["ids"]) for c in found),
                    dismissed=len(duplicates.dismissed(store)), exact_count=len(duplicates.exact_matches(store)),
                    maybe_label=duplicates.MAYBE_DIFFERENT)

    @app.post("/candidates/duplicates/merge-clusters")
    async def duplicates_merge_clusters(request: Request):
        """App window only. Merges the ticked groups: in each, every ticked profile goes into the Keep this one
        profile through the ordinary merge. One backup is saved first, and it is the way back. The AI has no merge
        tool. Only people who are in the same group right now can be merged together."""
        form = await request.form()
        only = str(form.get("only") or "")
        keys = [only] if only.isdigit() else [k for k in form.getlist("cluster") if str(k).isdigit()]
        current = duplicates.clusters(store)
        by_key = {c["key"]: c for c in current}
        chosen: list[tuple[int, list[int]]] = []
        for k in dict.fromkeys(int(x) for x in keys):
            c = by_key.get(k)
            if not c:
                continue
            ids = set(c["ids"])
            keep = str(form.get(f"keep_{k}") or "")
            keep_id = int(keep) if keep.isdigit() and int(keep) in ids else c["ids"][0]
            members = [int(v) for v in form.getlist(f"m_{k}") if str(v).isdigit() and int(v) in ids and int(v) != keep_id]
            if members:
                chosen.append((keep_id, members))
        if not chosen:
            return RedirectResponse("/candidates/duplicates?" + urlencode({"flash_error": (
                "Nothing to merge. Tick a group and keep at least one other profile ticked in it.")}), status_code=303)
        try:
            importers.backup_before_import(store, reason="merge")
        except ValueError as exc:
            return RedirectResponse("/candidates/duplicates?" + urlencode({"flash_error": str(exc)}), status_code=303)
        groups = merged = skipped = 0
        stage_lines: list[str] = []
        for keep_id, members in chosen:
            res = duplicates.merge_cluster(store, keep_id, members)
            groups += 1 if res["merged"] else 0
            merged += res["merged"]
            skipped += len(res["skipped"])
            stage_lines += res.get("stage_lines") or []
        notice = (f"Merged {merged} profile{'' if merged == 1 else 's'} into {groups} "
                  f"{'person' if groups == 1 else 'people'}. A backup was saved first, so it can be put back from "
                  "Settings, Automatic backups.")
        if skipped:
            notice += f" {skipped} could not be merged and {'was' if skipped == 1 else 'were'} left alone."
        notice += duplicates.stage_notice(stage_lines)
        return RedirectResponse("/candidates/duplicates?" + urlencode({"notice": notice}), status_code=303)

    @app.post("/candidates/duplicates/dismiss-cluster")
    async def duplicates_dismiss_cluster(request: Request):
        """App window only: everyone in this group is a different person. None of those pairs comes back."""
        form = await request.form()
        key = str(form.get("only") or "")
        c = next((c for c in duplicates.clusters(store) if str(c["key"]) == key), None)
        if not c:
            return RedirectResponse("/candidates/duplicates?" + urlencode({"flash_error": "That group is gone. Reload the page."}),
                                    status_code=303)
        try:
            n = duplicates.dismiss_group(store, c["ids"])
        except (NotFound, ValueError) as exc:
            return RedirectResponse("/candidates/duplicates?" + urlencode({"flash_error": str(exc)}), status_code=303)
        return RedirectResponse("/candidates/duplicates?" + urlencode(
            {"notice": f"Got it. These {len(c['ids'])} profiles won't show up as the same person again."}), status_code=303)

    def _pair_ids(form: Any) -> list[tuple[int, int]]:
        out = []
        for v in form.getlist("pair"):
            m = re.fullmatch(r"(\d+)-(\d+)", str(v))
            if m:
                out.append((int(m[1]), int(m[2])))
        return out

    def _ticked_pairs(form: Any) -> list[tuple[int, int]]:
        """The pairs to act on: the ticked ones, or, when "every pair that matches this filter" is ticked, every
        pair the finder shows for the filter right now (not only the ones on the page)."""
        if str(form.get("all_filtered") or "") == "1":
            want = duplicates.reason_slug(str(form.get("reason") or ""))
            return [(p["keep"], p["other"]) for p in duplicates.filter_pairs(duplicates.find_pairs(store), want)]
        return _pair_ids(form)

    @app.get("/candidates/duplicates/merge-exact", response_class=HTMLResponse)
    def duplicates_merge_exact(request: Request):
        """App window only: every pair with the same email or LinkedIn (and a matching name), to tick and merge."""
        rows = []
        for r in duplicates.exact_matches(store):
            la, lb = duplicates.pair_labels(r["a"], r["b"])
            rows.append({**r, "a_label": la, "b_label": lb})
        return page(request, "duplicates_exact.html", rows=rows)

    @app.post("/candidates/duplicates/merge-exact")
    async def duplicates_merge_exact_run(request: Request):
        """App window only. Merges the ticked pairs, and only pairs that are still exact matches right now.
        The AI has no merge tool."""
        form = await request.form()
        ok = {(r["keep"], r["other"]) for r in duplicates.exact_matches(store)}
        ok |= {(b, a) for a, b in ok}
        chosen = [(a, b) for a, b in _pair_ids(form) if (a, b) in ok]
        if not chosen:
            return RedirectResponse("/candidates/duplicates?" + urlencode({"flash_error": "No pairs were ticked."}),
                                    status_code=303)
        try:
            importers.backup_before_import(store, reason="merge")
        except ValueError as exc:
            return RedirectResponse("/candidates/duplicates?" + urlencode({"flash_error": str(exc)}),
                                    status_code=303)
        res = duplicates.merge_pairs(store, chosen)
        n = res["merged"]
        notice = f"Merged {n} pair{'' if n == 1 else 's'}. A backup was saved first."
        if res["skipped"]:
            notice += f" {len(res['skipped'])} could not be merged and were left alone."
        notice += duplicates.stage_notice(res.get("stage_lines") or [])
        return RedirectResponse("/candidates/duplicates?" + urlencode({"notice": notice}), status_code=303)

    def _current_pairs() -> dict[tuple[int, int], dict[str, Any]]:
        """Every pair the finder shows right now, either way round, so only real pairs can be merged."""
        out: dict[tuple[int, int], dict[str, Any]] = {}
        for p in duplicates.find_pairs(store):
            out[(p["keep"], p["other"])] = p
            out[(p["other"], p["keep"])] = p
        return out

    @app.post("/candidates/duplicates/merge-review", response_class=HTMLResponse)
    async def duplicates_merge_review(request: Request):
        """App window only. Step one of "Merge ticked pairs": who is kept in each pair, and what happens to the
        other one. Nothing changes until the recruiter confirms. The AI has no merge tool."""
        form = await request.form()
        known = _current_pairs()
        seen: set[frozenset[int]] = set()
        rows = []
        for a, b in _ticked_pairs(form):
            if (a, b) not in known or frozenset((a, b)) in seen:
                continue
            seen.add(frozenset((a, b)))
            try:
                rows.append({**duplicates.pair_details(store, a, b), "reasons": known[(a, b)]["reasons"]})
            except NotFound:
                continue
        if not rows:
            return RedirectResponse("/candidates/duplicates?" + urlencode({"flash_error": "No pairs were ticked."}),
                                    status_code=303)
        return page(request, "duplicates_review.html", rows=rows[:REVIEW_MAX], count=len(rows),
                    cut=max(0, len(rows) - REVIEW_MAX))

    @app.post("/candidates/duplicates/merge-ticked")
    async def duplicates_merge_ticked(request: Request):
        """App window only. Merges the confirmed pairs with ONE backup for the whole batch. Each pair keeps the
        person chosen (the more complete one unless the recruiter flipped it) and the main email chosen. The AI has
        no merge tool, and the store refuses a merge from an AI session too."""
        form = await request.form()
        known = _current_pairs()
        chosen: list[tuple] = []
        for a, b in _pair_ids(form):  # only what is ticked on the review page, never the whole filter
            if (a, b) not in known:
                continue
            value = f"{a}-{b}"
            win = str(form.get(f"keep_{value}") or a)
            keep, other = (b, a) if win == str(b) else (a, b)
            primary = str(form.get(f"primary_{value}") or "").strip() or None
            chosen.append((keep, other, primary))
        if not chosen:
            return RedirectResponse("/candidates/duplicates?" + urlencode({"flash_error": "No pairs were ticked."}),
                                    status_code=303)
        try:
            importers.backup_before_import(store, reason="merge")  # one backup for the whole batch
        except ValueError as exc:
            return RedirectResponse("/candidates/duplicates?" + urlencode({"flash_error": str(exc)}),
                                    status_code=303)
        res = duplicates.merge_pairs(store, chosen)
        n = res["merged"]
        notice = f"Merged {n} pair{'' if n == 1 else 's'}. One backup was saved first for all of them."
        if res["skipped"]:
            notice += f" {len(res['skipped'])} could not be merged and were left alone."
        notice += duplicates.stage_notice(res.get("stage_lines") or [])
        return RedirectResponse("/candidates/duplicates?" + urlencode({"notice": notice}), status_code=303)

    @app.post("/candidates/duplicates/dismiss-many")
    async def duplicates_dismiss_many(request: Request):
        """App window only: the ticked pairs are different people. They never come back."""
        form = await request.form()
        done = 0
        for a, b in _ticked_pairs(form):
            try:
                duplicates.dismiss(store, a, b)
                done += 1
            except (NotFound, ValueError):
                continue
        if not done:
            return RedirectResponse("/candidates/duplicates?" + urlencode({"flash_error": "No pairs were ticked."}),
                                    status_code=303)
        return RedirectResponse("/candidates/duplicates?" + urlencode(
            {"notice": f"Got it. {done} pair{'' if done == 1 else 's'} won't show up again."}), status_code=303)

    @app.post("/candidates/duplicates/dismiss")
    async def duplicates_dismiss(request: Request):
        """App window only: these two are different people. The pair never comes back."""
        form = await request.form()
        a, b = str(form.get("a") or ""), str(form.get("b") or "")
        if not (a.isdigit() and b.isdigit()):
            raise HTTPException(400, "Pick two people")
        try:
            duplicates.dismiss(store, int(a), int(b))
        except (NotFound, ValueError):
            raise HTTPException(404, "Candidate not found")
        return RedirectResponse("/candidates/duplicates?" + urlencode({"notice": "Got it. That pair won't show up again."}),
                                status_code=303)

    @app.post("/candidates/duplicates/reset")
    def duplicates_reset():
        n = duplicates.forget_dismissed(store)
        return RedirectResponse("/candidates/duplicates?" + urlencode(
            {"notice": f"{n} pair{'' if n == 1 else 's'} can show up again."}), status_code=303)

    # -------------------------------------------------------- candidates
    @app.get("/candidates/new", response_class=HTMLResponse)
    def new_candidate(request: Request, job_id: int | None = None):
        return page(request, "candidate_form.html", c={}, history_text="", error=None, job_id=job_id)

    def _moved_line(n: int) -> str:
        return f"{n} {'label went' if n == 1 else 'labels went'} to Private tags."

    @app.post("/candidates", response_class=HTMLResponse)
    async def create_candidate_form(request: Request):
        form = await request.form()
        data = _form_fields(form)
        history = _history_from_text(str(form.get("work_history", "")))
        job_id = str(form.get("job_id") or "")
        other_emails = _split_emails(form.get("other_emails"))
        if other_emails:
            data["other_emails"] = "\n".join(other_emails)  # shown again if the form comes back
        bad = {**_bad_email_fields(data, other_emails), **_bad_link_fields(data)}
        if bad:
            return page(request, "candidate_form.html", c=data, history_text=str(form.get("work_history", "")),
                        error="Nothing was saved. " + " ".join(bad.values()), field_errors=bad,
                        job_id=job_id if job_id.isdigit() else None, status_code=400)
        if (form.get("create_anyway") != "1" and data.get("name")
                and store.find_duplicate(data.get("email"), data.get("linkedin_url")) is None
                and not any(store.find_duplicate(e) for e in other_emails)):
            same_name = store.find_by_name(str(data["name"]))  # the same check the AI app's save gets
            if same_name:
                in_job = ({p["candidate_id"] for p in store.pipeline(int(job_id))}
                          if job_id.isdigit() and store._row("SELECT id FROM jobs WHERE id = ?", (int(job_id),)) else set())
                same_exact = all(fold_name(d["name"]) == fold_name(str(data["name"])) for d in same_name)
                return page(request, "candidate_form.html", c=data, history_text=str(form.get("work_history", "")),
                            error=None, job_id=job_id if job_id.isdigit() else None, same_name=same_name, in_job=in_job,
                            same_exact=same_exact, fill_fields=FILL_FIELDS)
        counter: list[int] = []
        token = DIVERTED.set(counter)
        try:
            data.pop("other_emails", None)
            cand, created = store.upsert_candidate(work_history=history or None, other_emails=other_emails, **data)
            if job_id.isdigit():
                warning = add_with_warning(cand["id"], int(job_id))
                return RedirectResponse(f"/jobs/{job_id}" + (f"?{urlencode({'flash_error': warning})}" if warning else ""),
                                        status_code=303)
        except ValueError as exc:
            return page(request, "candidate_form.html", c={**data, "other_emails": "\n".join(other_emails)},
                        history_text=str(form.get("work_history", "")), error=str(exc), job_id=form.get("job_id"))
        finally:
            DIVERTED.reset(token)
        params: dict[str, str] = {"merged": "1"} if not created else {}
        if sum(counter):
            params.update(notice=_moved_line(sum(counter)), notice_href="/settings/tags#private-tags",
                          notice_href_text="Private tags in Settings")
        if (odd := _odd_email_line(data.get("email"), cand.get("email"))):
            params["notice"] = " ".join(x for x in (params.get("notice"), odd) if x)
        dest = f"/candidates/{cand['id']}" + ("?" + urlencode(params) if params else "")
        return RedirectResponse(dest, status_code=303)

    @app.get("/candidates/{candidate_id}", response_class=HTMLResponse)
    def candidate_detail(request: Request, candidate_id: int, edit: bool = False, merged: bool = False, hl: str = ""):
        cand_or_404(candidate_id)
        c = store.candidate_detail(candidate_id)
        if not hl:  # came from the Candidates table: carry its picks, so a skill chip here adds to them
            try:
                ref = urlsplit(request.headers.get("referer") or "")
                if ref.path == "/candidates" and (ref.netloc or "").lower() == (request.headers.get("host") or "").lower():
                    hl = (parse_qs(ref.query).get("hl") or [""])[0]
            except ValueError:
                hl = ""
        if edit:
            return page(request, "candidate_form.html", c=c, history_text=_history_to_text(c["work_history"]),
                        error=None, job_id=None)
        return candidate_page(request, candidate_id, c, hl, merged=merged)

    def candidate_page(request: Request, candidate_id: int, c: dict[str, Any], hl: str = "",
                       merged: bool = False, log_error: str = "", log_form: dict[str, str] | None = None, status_code: int = 200):
        """The candidate page. log_error and log_form: a log entry that failed, with the error and what was typed,
        so the form keeps it and the error is announced (see log_entry)."""
        in_jobs = {p["job_id"] for p in c["pipelines"]}
        open_jobs = store.list_jobs("open")
        hints = actions.twin_hints(open_jobs)
        other_jobs = [{**j, "hint": hints.get(j["id"])} for j in open_jobs if j["id"] not in in_jobs]
        stages = {p["job_id"]: store.job_stages(p["job_id"]) for p in c["pipelines"]}
        return page(request, "candidate.html", c=c, today=today_local(), summary_limit=interviews.SUMMARY_LIMIT, c_zone=store.candidate_zone(candidate_id), other_jobs=other_jobs, stages=stages, merged=merged,
                    hl=dict(hl_pairs_of(hl)), hl_pos=hl_pos_of(c.get("tags") or [], dict(hl_pairs_of(hl))),
                    inject_warnings=injection.candidate_warnings(c),
                    dupes=duplicates.plausible_for(store, c, store.possible_duplicates(candidate_id)),
                    kinds=[*(k for k in TIMELINE_KINDS if k != "stage"), outreach.REPLY_KIND],
                    refresh_prompt=recipes.refresh_candidate(c, guard=site_guard.enabled(store)),
                    log_error=log_error, log_form=log_form or {}, status_code=status_code)

    @app.post("/candidates/{candidate_id}", response_class=HTMLResponse)
    async def update_candidate_form(request: Request, candidate_id: int):
        cand_or_404(candidate_id)
        form = await request.form()
        data = _form_fields(form, keep_blank=True)
        history = _history_from_text(str(form.get("work_history", ""))) if "work_history" in form else None
        bad = {**_bad_email_fields(data, _split_emails(form.get("other_emails")) if "other_emails" in form else []),
               **_bad_link_fields(data)}
        if bad:
            return page(request, "candidate_form.html",
                        c={"id": candidate_id, **data, "other_emails": str(form.get("other_emails", ""))},
                        history_text=str(form.get("work_history", "")), error="Nothing was saved. " + " ".join(bad.values()),
                        field_errors=bad, job_id=None, status_code=400)
        counter: list[int] = []
        token = DIVERTED.set(counter)
        make_private = str(form.get("make_private") or "").strip()  # the per-skill button: save the edits, then move it
        try:
            store.update_candidate(candidate_id, work_history=history, **data)
            if "other_emails" in form:  # the box is the whole list: a deleted line is a removed address
                store.set_other_emails(candidate_id, _split_emails(form.get("other_emails")))
            if make_private:
                store.make_private_for(candidate_id, make_private)
        except ValueError as exc:
            return page(request, "candidate_form.html",
                        c={"id": candidate_id, **data, "other_emails": str(form.get("other_emails", ""))},
                        history_text=str(form.get("work_history", "")), error=str(exc), job_id=None)
        finally:
            DIVERTED.reset(token)
        notes = []
        if make_private:
            notes.append(f"Saved. {make_private} is now one of their private tags.")
        moved = sum(counter)
        if moved:
            notes.append(_moved_line(moved))
        if "email" in data and (odd := _odd_email_line(data.get("email"), (store.get_candidate(candidate_id) or {}).get("email"))):
            notes.append(odd)
        if not notes:
            return RedirectResponse(f"/candidates/{candidate_id}", status_code=303)
        params = {"notice": " ".join(notes)}
        if make_private or moved:
            params.update(notice_href="/settings/tags#private-tags", notice_href_text="Private tags in Settings")
        return RedirectResponse(f"/candidates/{candidate_id}?" + urlencode(params), status_code=303)

    @app.post("/candidates/{candidate_id}/color")
    async def set_candidate_color(request: Request, candidate_id: int):
        """The colour bubble: save one colour (or none) at once. A fetch from the page gets JSON back so the bubble
        updates in place; a plain form post (no script) goes back to the page it came from."""
        cand_or_404(candidate_id)
        form = await request.form()
        wants_json = "application/json" in request.headers.get("accept", "")
        try:
            saved = store.set_color(candidate_id, clean_color(str(form.get("color", ""))))
        except ValueError as exc:
            if wants_json:
                return JSONResponse({"error": str(exc)}, status_code=400)
            return back(request, default=f"/candidates/{candidate_id}", error=str(exc))
        if wants_json:
            return JSONResponse({"id": candidate_id, **color_info(saved.get("color"), saved.get("name") or ""),
                                 "counts": store.color_counts()})
        return back(request, default=f"/candidates/{candidate_id}")

    @app.post("/candidates/{candidate_id}/delete")
    def delete_candidate_form(candidate_id: int):
        c = cand_or_404(candidate_id)
        try:
            importers.backup_before_import(store, reason="delete")
        except ValueError as exc:
            return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'flash_error': str(exc)})}",
                                    status_code=303)
        try:
            store.delete_candidate(candidate_id)
        except NotFound:
            raise HTTPException(404, "Candidate not found")
        return RedirectResponse("/?" + urlencode({"notice": f"Deleted {c['name']}. This can't be undone."}),
                                status_code=303)

    def _merge_labels(keep_id: int, other_id: int) -> dict[str, Any]:
        """Names that tell two same-named people apart, and the newer email (the default main email)."""
        a, b = store.get_candidate(keep_id), store.get_candidate(other_id)
        la, lb = duplicates.pair_labels(a, b)
        emails = [*store.all_emails(keep_id), *store.all_emails(other_id)]
        newest = duplicates.newer_email(a, b)
        return {"keep_label": la, "other_label": lb, "default_email": newest if newest in emails else ""}

    @app.get("/candidates/{candidate_id}/merge/{other_id}", response_class=HTMLResponse)
    def merge_confirm(request: Request, candidate_id: int, other_id: int):
        """App window only: look at two records side by side before merging them."""
        cand_or_404(candidate_id)
        cand_or_404(other_id)
        if candidate_id == other_id:
            raise HTTPException(404, "Pick two different people")
        return page(request, "merge.html", keep=store.candidate_detail(candidate_id, timeline_limit=5),
                    other=store.candidate_detail(other_id, timeline_limit=5),
                    emails=list(dict.fromkeys([*store.all_emails(candidate_id), *store.all_emails(other_id)])),
                    **_merge_labels(candidate_id, other_id))

    @app.post("/candidates/{candidate_id}/merge/{other_id}")
    async def merge_form(request: Request, candidate_id: int, other_id: int):
        """App window only. The AI has no merge tool: merging deletes the other record."""
        cand_or_404(candidate_id)
        other = cand_or_404(other_id)
        form = await request.form()
        primary = str(form.get("primary_email") or "").strip() or None
        try:
            importers.backup_before_import(store, reason="merge")
            cand = store.merge_candidates(candidate_id, other_id, by="app", primary_email=primary)
        except ValueError as exc:
            if is_htmx(request):  # from a button on the import result page: one line in place of the pair
                return HTMLResponse(f'<li class="fine" role="status">Not merged: {html_escape(str(exc))}</li>')
            return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'flash_error': str(exc)})}",
                                    status_code=303)
        m = cand["_merged"]
        stage_text = (" " + merge_stage_text(m["stages"])) if m.get("stages") else ""
        if is_htmx(request):
            return HTMLResponse(f'<li class="fine" role="status">Merged {html_escape(other["name"])} into '
                                f'<a href="/candidates/{candidate_id}">{html_escape(cand["name"])}</a>. Their emails are now '
                                f'{html_escape(", ".join(store.all_emails(candidate_id)))}.{html_escape(stage_text)} '
                                'A backup was saved first.</li>')
        bits = [f"filled {_labels(m['filled'])}"] if m["filled"] else []
        if m["timeline"]:
            bits.append(f"moved {m['timeline']} timeline entr{'y' if m['timeline'] == 1 else 'ies'}")
        if m["jobs"]:
            bits.append("moved " + ", ".join(m["jobs"]))
        notice = (f"Merged {other['name']} (id {other_id}) into {cand['name']} (id {candidate_id})"
                  + (": " + "; ".join(bits) if bits else "") + ".")
        if m.get("dropped"):
            notice += (" Kept this profile's values where both had one. The other profile had "
                       + dropped_text(m["dropped"], 120) + ". This is noted on the timeline.")
        notice += stage_text
        notice += " A backup was saved first."
        return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'notice': notice})}", status_code=303)

    @app.post("/candidates/{candidate_id}/log", response_class=HTMLResponse)
    async def log_entry(request: Request, candidate_id: int):
        cand_or_404(candidate_id)
        form = await request.form()
        job = str(form.get("job_id") or "")
        job_id = int(job) if job.isdigit() else None
        kind, body = str(form.get("kind") or "note"), str(form.get("body") or "")
        follow_up = str(form.get("follow_up") or "").strip()
        notice = ""
        day, day_error = None, ""
        if follow_up:
            try:
                day = actions.parse_day(follow_up)
            except ValueError as exc:
                day_error = str(exc)
        logged = False
        try:
            if body.strip() or kind != "note" or not (day or day_error):  # a follow-up date alone needs no note
                reply = kind == outreach.REPLY_KIND
                if job_id is None and kind in (*outreach.OUTREACH_KINDS, outreach.REPLY_KIND):
                    job_id = outreach.job_for(store, candidate_id)
                at_text, tz = str(form.get("at") or "").strip(), str(form.get("tz") or "").strip()
                if kind != "interview" and at_text == today_local():  # the note form starts on today: that means now
                    at_text, tz = "", ""
                iv = interviews.form_fields(form) if kind == "interview" else {}
                if kind == "interview":
                    if job == "":  # no silent "No job": an interview with no job shows in no job's client update
                        mine = store.candidate_pipelines(candidate_id)
                        if len(mine) == 1:
                            job_id = mine[0]["job_id"]
                        elif len(mine) > 1:
                            raise ValueError("Pick which job this interview is for. Choose No job only if it should "
                                             "not show in any job's updates.")
                    all_day = str(form.get("all_day") or "") == "1"
                    if not at_text:  # a blank time would log the interview "now"
                        raise ValueError("Pick the day of the interview." if all_day else
                                         "Pick the date and time of the interview. A blank time would log it as "
                                         "happening right now.")
                    if all_day:  # a day with no time: all day, kept on that day
                        at_text, tz = at_text[:10], ""
                    if len(body.strip()) > interviews.SUMMARY_LIMIT:
                        raise ValueError(f"The interview note can be up to {interviews.SUMMARY_LIMIT} characters, and "
                                         f"this one has {len(body.strip()):,}. Nothing was saved. Put the session name "
                                         "here, like Onsite: coding, and the rest in a note.")
                    body = interviews.with_length(body, iv["minutes"])
                at = (f"{at_text} {tz}" if at_text and tz else at_text) or None  # the zone the time was typed in
                entry = store.log(candidate_id, "message" if reply else kind, body or ("Replied" if reply else None),
                                  at=at, job_id=job_id, source="App", **(
                                      {"interviewer": iv["interviewer"], "candidate_tz": iv["candidate_tz"],
                                       "interviewer_tz": iv["interviewer_tz"]} if kind == "interview" else {}))
                logged = True
                if kind == "interview":
                    interviews.save_form_people(store, iv)
                    notice = "Logged the interview for " + interviews.when_for(
                        entry["at"], iv["candidate_tz"] or store.candidate_zone(candidate_id),
                        bool(interviews._data(entry).get("all_day"))) + "."
                notes = " ".join(entry.get("when_notes") or [])
                if notes:
                    notice = (notice + " " if notice else "") + notes
                if reply:
                    outreach.mark_reply(store, entry["id"])
                    move = outreach.reply_stage(store, candidate_id, job_id) if job_id is not None else None
                    if move:
                        notice = f"Logged their reply. Move to {move['to']} is on Today when you're ready."
                elif job_id is not None:
                    moved = outreach.advance(store, candidate_id, job_id, entry["kind"], entry["at"])
                    if moved:
                        notice = f"Moved them from {moved['from']} to {moved['to']}."
            if day:
                actions.schedule_followup(store, candidate_id, day, job_id=job_id, note=body.strip() or None)
                notice = f"Follow-up added. It shows on Today from {actions.local_time(day.isoformat() + 'T12:00:00', '%a %b %-d')}."
        except (ValueError, NotFound) as exc:
            if not logged:  # show the page again with the error announced and what they typed still in the form
                typed = {k: str(form.get(k) or "") for k in (
                    "kind", "body", "at", "tz", "job_id", "follow_up", "interviewer", "interviewer_email", "minutes",
                    "interviewer_tz", "interviewer_hours", "candidate_tz")}
                return candidate_page(request, candidate_id, store.candidate_detail(candidate_id), log_error=str(exc),
                                      log_form=typed, status_code=400)
            return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'error': str(exc)})}#timeline",
                                    status_code=303)
        if day_error:  # keep what they wrote, and say what was wrong with the date
            msg = ("Saved, but the follow-up wasn't added. " if logged else "The follow-up wasn't added. ") + day_error
            return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'error': msg})}#timeline", status_code=303)
        return RedirectResponse(f"/candidates/{candidate_id}{'?' + urlencode({'notice': notice}) if notice else ''}#timeline",
                                status_code=303)

    @app.post("/candidates/{candidate_id}/interviews/{entry_id}")
    async def interview_form(request: Request, candidate_id: int, entry_id: int):
        """Reschedule, cancel, restore or record the outcome of an interview. Nothing is deleted."""
        cand_or_404(candidate_id)
        form = await request.form()
        op = str(form.get("op") or "")
        try:
            if op == "reschedule":
                at = str(form.get("at") or "").strip()
                if not at:
                    raise ValueError("Pick the new date and time.")
                reason = str(form.get("reason") or "").strip()
                tz = str(form.get("tz") or "").strip()
                iv = store.update_interview(entry_id, at=f"{at} {tz}" if tz else at, reason=reason or None,
                                            candidate_id=candidate_id)
                notice = f"Moved the interview to {_local(iv['at'], IV_TIME)}." + "".join(
                    " " + n for n in iv.get("when_notes") or [])
            elif op == "cancel":
                store.update_interview(entry_id, cancel=True, candidate_id=candidate_id)
                notice = "Interview cancelled. It stays on the timeline, marked cancelled."
            elif op == "restore":
                store.update_interview(entry_id, restore=True, candidate_id=candidate_id)
                notice = "Interview back on the schedule."
            elif op == "outcome":
                outcome = str(form.get("outcome") or "")
                if outcome not in INTERVIEW_OUTCOME_LABELS and outcome not in dict(INTERVIEW_FORM_CHOICES):
                    raise ValueError("Pick how the interview went.")
                iv = store.update_interview(entry_id, outcome=outcome, note=str(form.get("note") or ""),
                                            candidate_id=candidate_id)
                notice = f"Saved: {interview_label(iv['data']) or 'how it went'}."
            else:
                raise ValueError("Couldn't change that interview. Reload the page and try again.")
        except NotFound:
            raise HTTPException(404, "That interview isn't on this profile.")
        except ValueError as exc:
            return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'error': str(exc)})}#timeline",
                                    status_code=303)
        if str(form.get("next") or "") == "/":  # recorded from Today: back there
            return RedirectResponse("/?" + urlencode({"notice": f"{notice[:-1]} for {cand_or_404(candidate_id)['name']}."}),
                                    status_code=303)
        return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'notice': notice})}#timeline",
                                status_code=303)

    @app.post("/candidates/{candidate_id}/undo/{timeline_id}")
    def undo_change_form(candidate_id: int, timeline_id: int):
        cand_or_404(candidate_id)
        try:
            cand = store.undo_change(timeline_id, candidate_id=candidate_id, by="app")
        except NotFound:
            raise HTTPException(404, "That change isn't on this profile.")
        except ValueError as exc:
            return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'error': str(exc)})}#timeline",
                                    status_code=303)
        notice = f"Undid the change to {_labels(cand['_restored'])}."
        if cand["_skipped"]:
            notice += " Couldn't put back the " + " or the ".join(cand["_skipped"]) + "."
        return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'notice': notice})}#timeline",
                                status_code=303)

    @app.post("/candidates/{candidate_id}/timeline/{timeline_id}/strike")
    def strike_entry(candidate_id: int, timeline_id: int):
        """Strike out a note, call, email, message, meeting or interview the AI app logged. It stays, marked struck."""
        cand_or_404(candidate_id)
        try:
            store.strike_entry(timeline_id, candidate_id=candidate_id, by="app")
        except NotFound:
            raise HTTPException(404, "That entry isn't on this profile.")
        except ValueError as exc:
            return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'error': str(exc)})}#timeline",
                                    status_code=303)
        notice = "Struck it out. It stays on the timeline, but reports, search and your AI app leave it out."
        return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'notice': notice})}#timeline",
                                status_code=303)

    @app.post("/candidates/{candidate_id}/timeline/{timeline_id}/unstrike")
    def unstrike_entry(candidate_id: int, timeline_id: int):
        cand_or_404(candidate_id)
        try:
            store.unstrike_entry(timeline_id, candidate_id=candidate_id)
        except NotFound:
            raise HTTPException(404, "That entry isn't on this profile.")
        except ValueError as exc:
            return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'error': str(exc)})}#timeline",
                                    status_code=303)
        return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'notice': 'Put it back.'})}#timeline",
                                status_code=303)

    @app.post("/candidates/{candidate_id}/contacted")
    def mark_contacted(candidate_id: int):
        cand_or_404(candidate_id)
        job_id = outreach.job_for(store, candidate_id)
        notice = ""
        if outreach.logged_today(store, candidate_id):  # an InMail logged today already says so
            notice = "Outreach is already logged for today."
        else:
            entry = store.log(candidate_id, "message", "Marked as contacted", job_id=job_id, source="App")
            moved = outreach.advance(store, candidate_id, job_id, "message", entry["at"]) if job_id else None
            if moved:
                notice = f"Moved them from {moved['from']} to {moved['to']}."
        return RedirectResponse(f"/candidates/{candidate_id}" + (f"?{urlencode({'notice': notice})}" if notice else ""),
                                status_code=303)

    @app.post("/candidates/{candidate_id}/jobs")
    async def add_candidate_to_job(request: Request, candidate_id: int):
        cand_or_404(candidate_id)
        form = await request.form()
        job = str(form.get("job_id") or "")
        warning = add_with_warning(candidate_id, int(job)) if job.isdigit() else ""
        return RedirectResponse(f"/candidates/{candidate_id}" + (f"?{urlencode({'flash_error': warning})}" if warning else ""),
                                status_code=303)

    # ----------------------------------------------------------- paste
    @app.get("/paste", response_class=HTMLResponse)
    def paste_page(request: Request):
        return page(request, "paste.html", text="", prompt=recipes.save_from_text(""))

    @app.post("/paste", response_class=HTMLResponse)
    async def paste_preview(request: Request):
        form = await request.form()
        text = str(form.get("text") or "")
        if not text.strip():
            return page(request, "paste.html", text="", prompt=recipes.save_from_text(""),
                        error="Paste some profile or resume text first.")
        guess = importers.quick_parse(text)
        if not guess.get("name"):  # a note about someone: "Spoke with Marcus Lee, ..."
            noted = _name_in_note(text)
            if noted:
                guess["name"] = noted
        found, missing = duplicates.found_fields(guess)
        hints = importers.paste_hints(text, guess)
        history_text = _history_to_text(guess.pop("work_history", None) or [])
        dupe = duplicates.already_here(store, guess)
        if dupe and len(text.split()) == 1 and guess.get("linkedin_url"):  # just their link: open who has it
            return RedirectResponse(f"/candidates/{dupe['id']}?{urlencode({'notice': f'Already saved: {dupe['name']}.'})}",
                                    status_code=303)
        return page(request, "candidate_form.html", c=guess, history_text=history_text, error=None, job_id=None,
                    from_paste=True, dupe=dupe, prompt=recipes.save_from_text(text), found=found, missing=missing, hints=hints,
                    dupe_same_id=store.find_duplicate(guess.get("email"), guess.get("linkedin_url")) is not None,
                    dupe_name_differs=bool(dupe and guess.get("name") and store.find_duplicate(
                        guess.get("email"), guess.get("linkedin_url")) is not None
                        and not same_person_name(dupe["name"], guess["name"])))

    # ----------------------------------------------------------- csv
    @app.get("/import", response_class=HTMLResponse)
    def import_page(request: Request):
        return page(request, "import.html", step="upload")

    @app.post("/import", response_class=HTMLResponse)
    async def import_preview(request: Request):
        form = await request.form()
        upload = form.get("file")
        if upload is None or not getattr(upload, "filename", ""):
            return page(request, "import.html", step="upload", error="Choose a CSV file first.")
        data = await upload.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            return page(request, "import.html", step="upload", error="That file is over 10 MB. Split it and try again.")
        try:
            header, rows = importers.read_csv(importers.decode(data))
        except ValueError as exc:
            return page(request, "import.html", step="upload", error=str(exc))
        _sweep_uploads()
        token = secrets.token_hex(8)
        fd = os.open(imports_dir() / f"{token}.csv", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        mapping, prof = importers.mapping_for(store, header, rows)
        # A file from a different tool than the last import doesn't move stages unless the recruiter ticks it.
        return map_step(request, token, header, rows, mapping,
                        (prof or {}).get("source") or importers.default_source(header), _file_name(upload.filename),
                        add_stages=bool((prof or {}).get("add_stages", True)),
                        move_stages=importers.other_tool(store, header) is None, client=(prof or {}).get("client"),
                        replace_stages=bool((prof or {}).get("replace_stages", True)))

    def _file_name(name: Any) -> str:
        """The uploaded file's own name, without any folder, for Changes and the backup list."""
        return re.split(r"[\\/]", str(name or ""))[-1].strip()[:120]

    def _save_lists(token: str, which: str, result: dict[str, Any], text: str | None = None) -> None:
        """Keep an import's (or a dry run's) detail lists for an hour, for "Download the full list". With the
        file's text, also where each row sits in the file, for the skipped and blank-cell rows download."""
        lists: dict[str, Any] = {k: result.get(k) or [] for k, _ in importers.PANELS}
        if text is not None and (lists["skipped"] or lists["warnings"]):
            lists["_spans"] = {str(n): list(v) for n, v in importers.record_lines(text).items()}
        path = imports_dir() / f"{token}.{which}.json"
        try:
            fd = os.open(path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(lists, f)
        except OSError:
            pass  # the panels still show their first lines

    def _email_choices(form: Any) -> tuple[str | None, dict[int, str]]:
        """The changed-email choices from the form: one for all ("update" or "new", else automatic) and one per
        row (emailchg_<row>), which win over the one for all."""
        default = str(form.get("email_default") or "")
        picks = {int(k[9:]): str(v) for k, v in form.items()
                 if k.startswith("emailchg_") and k[9:].isdigit() and re.fullmatch(r"update|new|update:\d+", str(v))}
        return (default if default in ("update", "new") else None), picks

    def map_step(request: Request, token: str, header: list[str], rows: list[list[str]], mapping: list[str],
                 source: str, filename: str | None = None, error: str | None = None,
                 add_stages: bool = True, move_stages: bool = True, client: str | None = None,
                 reopen_jobs: bool = False, replace_stages: bool = True,
                 allow_backward: bool = False, email_default: str | None = None,
                 email_choices: dict[int, str] | None = None) -> HTMLResponse:
        has_name = any(m in ("name", "first_name", "last_name") for m in mapping)
        prof = importers.sync_profile(store, header)
        client = (client or "").strip()[:120]
        preview = None
        if has_name and len(rows) <= PREVIEW_MAX_ROWS:
            try:
                preview = importers.preview_import(store, header, rows, mapping, source=source, add_stages=add_stages,
                                                   move_stages=move_stages, profile={**(prof or {}), "client": client},
                                                   reopen_jobs=reopen_jobs, replace_stages=replace_stages,
                                                   allow_backward=allow_backward, email_default=email_default,
                                                   email_choices=email_choices)
            except Exception:  # a preview that can't be worked out never blocks the import
                preview = None
        up_path = imports_dir() / f"{token}.csv"
        raw = up_path.read_bytes() if up_path.is_file() else None
        text = importers.decode(raw) if raw is not None else None
        if preview:
            _save_lists(token, "preview", preview, text)
        return page(request, "import.html", step="map", token=token, line_note=importers.line_note(text, len(rows)) if text else "",
                    encoding_note=importers.encoding_note(raw, text) if raw is not None else "", header=header, rows=rows[:5], total=len(rows),
                    mapping=mapping, targets=importers.IMPORT_TARGETS, labels=importers.TARGET_LABELS,
                    years_cols={i for i, h in enumerate(header) if mapping[i] == "note"
                                and importers._norm_header(h) in importers._YEARS_HEADERS},
                    filename=filename, source=source, error=error, has_name=has_name, preview=preview,
                    export_phrase=importers.export_phrase(importers.detect_export(header)),
                    preview_lines=importers.preview_lines(preview) if preview else [],
                    panels=importers.result_panels(preview) if preview else [], big=len(rows) > BIG_IMPORT_ROWS,
                    button_label=importers.button_label(preview, len(rows)), add_stages=add_stages,
                    nothing_to_do=importers.nothing_to_do(preview), target_groups=importers.target_groups(),
                    stage_mapped=any(m in ("stage", "jobs") for m in mapping),
                    move_stages=move_stages, profile=prof, client=client, reopen_jobs=reopen_jobs,
                    replace_stages=replace_stages, no_client="job_title" in mapping and "job_company" not in mapping,
                    allow_backward=allow_backward, other_tool=importers.other_tool(store, header),
                    email_default=email_default or "", email_picks=email_choices or {}, email_changes=(preview or {}).get("email_changes") or [],
                    this_tool=importers.detect_export(header),
                    skipped_email=importers.skipped_email_columns(header, mapping))

    def _upload(form: Any) -> tuple[str, Path] | None:
        token = str(form.get("token") or "")
        _sweep_uploads()
        path = imports_dir() / f"{token}.csv"
        return (token, path) if token.isalnum() and path.exists() else None

    def _form_mapping(form: Any, header: list[str]) -> list[str]:
        mapping = [str(form.get(f"col{i}") or "") for i in range(len(header))]
        return [m if m in importers.IMPORT_TARGETS else "" for m in mapping]

    @app.post("/import/check", response_class=HTMLResponse)
    async def import_check(request: Request):
        """The map step again, with the dry run worked out for the columns as they're matched now."""
        form = await request.form()
        up = _upload(form)
        if up is None:
            return page(request, "import.html", step="upload", error="That upload expired. Choose the file again.")
        try:
            header, rows = importers.read_csv(importers.decode(up[1].read_bytes()))
        except ValueError as exc:
            return page(request, "import.html", step="upload", error=str(exc))
        return map_step(request, up[0], header, rows, _form_mapping(form, header),
                        str(form.get("source") or "CSV import"), _file_name(form.get("filename")),
                        add_stages=form.get("add_stages") == "1", move_stages=form.get("move_stages") == "1",
                        client=str(form.get("client") or ""), reopen_jobs=form.get("reopen_jobs") == "1",
                        replace_stages=form.get("replace_stages") == "1",
                        allow_backward=form.get("allow_backward") == "1",
                        email_default=_email_choices(form)[0], email_choices=_email_choices(form)[1])

    @app.post("/import/run", response_class=HTMLResponse)
    async def import_run(request: Request):
        form = await request.form()
        up = _upload(form)
        if up is None:
            return page(request, "import.html", step="upload", error="That upload expired. Choose the file again.")
        token, path = up
        raw = path.read_bytes()
        file_text = importers.decode(raw)
        enc_note = importers.encoding_note(raw, file_text)
        try:
            header, rows = importers.read_csv(file_text)
        except ValueError as exc:
            return page(request, "import.html", step="upload", error=str(exc))
        mapping = _form_mapping(form, header)
        source = str(form.get("source") or "CSV import").strip()[:80] or "CSV import"
        add_stages = form.get("add_stages") == "1"
        move_stages = form.get("move_stages") == "1"
        reopen_jobs, replace_stages = form.get("reopen_jobs") == "1", form.get("replace_stages") == "1"
        allow_backward = form.get("allow_backward") == "1"
        client = str(form.get("client") or "").strip()[:120]
        filename = _file_name(form.get("filename"))
        if not any(m in ("name", "first_name", "last_name") for m in mapping):
            return map_step(request, token, header, rows, mapping, source, filename,
                            error="Pick which column holds the name.", add_stages=add_stages,
                            move_stages=move_stages, client=client, reopen_jobs=reopen_jobs,
                            replace_stages=replace_stages, allow_backward=allow_backward)
        prof = importers.sync_profile(store, header) or {}
        pairs_before = {tuple(sorted((x["a"].lower(), x["b"].lower()))) for x in store.skill_lookalikes(1000)}
        counter: list[int] = []
        div_token = DIVERTED.set(counter)
        try:
            result = importers.import_rows(store, header, rows, mapping, source=source, add_stages=add_stages,
                                           file_name=filename or None, move_stages=move_stages,
                                           profile={**prof, "client": client}, reopen_jobs=reopen_jobs,
                                           replace_stages=replace_stages, allow_backward=allow_backward,
                                           email_default=_email_choices(form)[0],
                                           email_choices=_email_choices(form)[1])
        except ValueError as exc:  # the backup before importing failed, so nothing changed
            return page(request, "import.html", step="upload", error=str(exc))
        finally:
            DIVERTED.reset(div_token)
            path.unlink(missing_ok=True)  # our own private copy of the upload
        importers.save_sync_profile(store, header, mapping, result, file_name=filename, source=source,
                                    add_stages=add_stages, move_stages=move_stages, client=client,
                                    replace_stages=replace_stages)
        backups.record_import(store, result, filename, len(rows))
        if result.get("backup"):
            result["backup_name"] = Path(result["backup"]).name
        _save_lists(token, "result", result, file_text)
        ask = set(importers.openings_to_ask(store))
        new_jobs = [{**store.get_job(i), "hired": actions.job_numbers(store, i)["hired_all"]}
                    for i in result.get("new_job_ids") or [] if i in ask]
        return page(request, "import.html", step="done", result=result, token=token, private_moved=sum(counter),
                    headline=importers.result_headline(result, len(rows)),
                    line_note=importers.line_note(file_text, len(rows)), encoding_note=enc_note,
                    panels=importers.result_panels(result), new_jobs=new_jobs[:30],
                    closed_lines=importers.closed_job_lines(result),
                    new_skill_pairs=len({tuple(sorted((x["a"].lower(), x["b"].lower()))) for x in store.skill_lookalikes(1000)} - pairs_before))

    @app.get("/import/openings", response_class=HTMLResponse)
    def import_openings_page(request: Request):
        """Jobs an import made, asked once how many openings each has."""
        jobs = []
        for i in importers.openings_to_ask(store):
            try:
                jobs.append({**store.get_job(i), "hired": actions.job_numbers(store, i)["hired_all"]})
            except LookupError:
                continue
        return page(request, "import.html", step="openings", new_jobs=jobs[:50])

    @app.post("/import/openings")
    async def import_openings(request: Request):
        form = await request.form()
        answers: dict[int, int | None] = {}
        for key, value in form.items():
            if key.startswith("openings_") and key[9:].isdigit():
                v = str(value or "").strip()
                answers[int(key[9:])] = int(v) if v.isdigit() and 0 < int(v) < 1000 else None
        name = str(form.get("backup") or "")
        keep_undo = bool(name) and backups.import_undo_state(store, name) == "ok"
        n = importers.answer_openings(store, answers)
        if keep_undo:  # answering the import's own question doesn't take its Undo away
            backups.remember_import(store, name)
        what = f"Saved openings for {n} job{'' if n == 1 else 's'}." if n else "Okay, we won't ask about those again."
        return RedirectResponse("/jobs?" + urlencode({"notice": what}), status_code=303)

    @app.get("/import/{token}/{which}.csv")
    def import_list_csv(token: str, which: str, panel: str = ""):
        """One result panel in full, as a CSV. Kept for an hour after the import or dry run."""
        titles = dict(importers.PANELS)
        path = imports_dir() / f"{token}.{which}.json"
        if panel == "skipped_blank" and token.isalnum() and which in ("result", "preview") and path.is_file():
            try:  # the skipped rows and the blank-cell rows together, one line per row with the reason
                saved = json.loads(path.read_text(encoding="utf-8"))
                spans = {int(k): (int(v[0]), int(v[1])) for k, v in (saved.get("_spans") or {}).items()}
                body = importers.skipped_blank_csv([str(x) for x in saved.get("skipped") or []],
                                                   [str(x) for x in saved.get("warnings") or []], spans)
            except (OSError, ValueError, AttributeError, TypeError, IndexError):
                raise HTTPException(404, "That list is gone. Lists are kept for an hour after an import.") from None
            return Response(body, media_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": 'attachment; filename="import-skipped-and-blank-rows.csv"'})
        if not token.isalnum() or which not in ("result", "preview") or panel not in titles or not path.is_file():
            raise HTTPException(404, "That list is gone. Lists are kept for an hour after an import.")
        try:
            lines = [str(x) for x in json.loads(path.read_text(encoding="utf-8")).get(panel) or []]
        except (OSError, ValueError, AttributeError):
            raise HTTPException(404, "That list is gone. Lists are kept for an hour after an import.") from None
        name = f"import-{titles[panel].lower().replace(' ', '-').replace(',', '')}.csv"
        return Response(importers.panel_csv(titles[panel], lines), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/import/undo")
    async def import_undo(request: Request):
        """Put back the backup taken before an import, only while nothing else has changed since."""
        form = await request.form()
        return undo_import(str(form.get("backup") or ""))

    @app.post("/changes/import/{name}/undo")
    def undo_import_from_changes(name: str):
        return undo_import(name)

    def undo_import(name: str) -> RedirectResponse:
        state = backups.import_undo_state(store, name)
        if state == "changed":
            return RedirectResponse("/settings?" + urlencode({"flash_error": (
                "Something changed after that import (an edit, a note, a stage move or your AI app), so undoing it "
                "here would lose that too. To go back anyway, restore the backup from before the import below.")})
                + "#backups", status_code=303)
        if state != "ok":
            return RedirectResponse("/settings?" + urlencode({"flash_error": (
                "That import can't be undone here any more. Its backup may still be in the list below.")})
                + "#backups", status_code=303)
        try:
            _, saved, _kept = restore_backup(name)
        except ValueError as exc:
            return RedirectResponse("/settings?" + urlencode({"flash_error": str(exc)}) + "#backups", status_code=303)
        return RedirectResponse("/candidates?" + urlencode({"notice": (
            "Undid the import. Your data is back to how it was just before it. A copy with the import in it was "
            f"saved first as {saved.name}, in Settings under Automatic backups.")}), status_code=303)

    def _sweep_uploads() -> None:
        """Uploads nobody finished importing are deleted after an hour."""
        cutoff = time.time() - UPLOAD_TTL
        for f in [*imports_dir().glob("*.csv"), *imports_dir().glob("*.json")]:
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass

    @app.get("/export.csv")
    def export_csv():
        stamp = datetime.now().strftime("%Y-%m-%d")
        return Response(importers.export_csv_bytes(store, include_private=True), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="talent-search-{stamp}.csv"'})

    @app.get("/backup")
    def backup():
        stamp = datetime.now().strftime("%Y-%m-%d")
        fd, name = tempfile.mkstemp(prefix="download-", suffix=".db", dir=backups_dir())  # 0600, private folder
        os.close(fd)
        tmp = Path(name)
        store.backup_to(tmp)
        return FileResponse(tmp, filename=f"talent-search-backup-{stamp}.db", media_type="application/octet-stream",
                            background=BackgroundTask(lambda: tmp.unlink(missing_ok=True)))

    @app.post("/sample-data")
    def sample_data():
        load_sample_data(store)
        return RedirectResponse("/?sample=1", status_code=303)

    def removal_notice(r: dict[str, Any], what: str = "the sample data") -> str:
        """One line on what removing the sample data did, and what it kept because the recruiter worked with it."""
        people, jobs, kp, kj = r["people"], r["jobs"], r["kept_people"], r["kept_jobs"]
        dp, ds = r.get("deleted_people") or [], r.get("deleted_searches") or []
        kp = [n for n in kp if n not in dp]
        msg = (f"Removed {what}: {people} candidate{'' if people == 1 else 's'} and "
               f"{jobs} job{'' if jobs == 1 else 's'}.")
        kept = ([f"{len(kp)} sample {'person' if len(kp) == 1 else 'people'} you worked with ({', '.join(kp)})"]
                if kp else []) + ([f"the job{'' if len(kj) == 1 else 's'} {', '.join(kj)}"] if kj else [])
        if kept:
            msg += " Kept " + " and ".join(kept) + ". They are your own data now."
        if dp:
            msg += f" Also deleted {', '.join(dp)}."
        if ds:
            msg += (f" Also removed the saved search {ds[0]}, which only matched sample people." if len(ds) == 1 else
                    f" Also removed {len(ds)} saved searches that only matched sample people.")
        empty = [x["name"] for x in store.list_saved_searches(counts=True) if x["count"] == 0]
        if empty:
            msg += (f" {len(empty)} saved search{'' if len(empty) == 1 else 'es'} now match nobody ({', '.join(empty[:3])}"
                    f"{', and more' if len(empty) > 3 else ''}). Delete what you don't need under Manage saved searches.")
        return msg + " A backup was saved first."

    @app.post("/sample-data/clear")
    def sample_data_clear(request: Request):
        """Clear demo data (the banner on Today, and Settings): every demo person and job, also those the
        recruiter worked with. A backup comes first and the recruiter's own people are never touched."""
        try:
            r = remove_sample_data(store, everything=True)
        except ValueError as exc:  # the backup failed, so nothing was removed
            return back(request, error=str(exc))
        if not (r["people"] or r["jobs"]):
            return back(request, notice="There was no demo data to clear.")
        return RedirectResponse("/?" + urlencode({"notice": removal_notice(r, "the demo data")}), status_code=303)

    @app.post("/sample-data/remove")
    def sample_data_remove(request: Request):
        try:
            r = remove_sample_data(store)
        except ValueError as exc:  # the backup failed, so nothing was removed
            return back(request, error=str(exc))
        if not (r["people"] or r["jobs"] or r["kept_people"] or r["kept_jobs"]):
            return back(request, notice="There was no sample data to remove.")
        return back(request, notice=removal_notice(r))

    # ------------------------------------------------------------ updates (updates.py)
    @app.post("/update/now")
    async def update_now(request: Request):
        """Run the installer for the newest version: it closes this copy, replaces it and opens the new one."""
        b = updates.banner(store)
        if not b:
            return back(request, notice="You have the newest version.")
        if not b["can_update"]:
            return back(request, error="This copy can't update itself. Download the new version from the release "
                                       "page, or run the install command again.")
        try:
            updates.start_update(log_path=data_dir() / "update.log", tag=b["tag"])
        except (OSError, ValueError) as exc:
            return back(request, error=f"The update could not start: {exc}")
        return back(request, notice=f"Updating to {b['version']}. Talent Search closes and opens again in about a "
                                    "minute, in a new browser tab. Your data is kept.")

    @app.post("/update/dismiss")
    async def update_dismiss(request: Request):
        """Not now: hide the update line until the next version."""
        updates.dismiss(store, str((await request.form()).get("version") or ""))
        return back(request)

    @app.post("/update/check")
    def update_check(request: Request):
        """Check now, from Settings."""
        latest = updates.check(store)
        if latest is None:
            msg = "Could not reach GitHub to check. Try again later."
        elif updates.newer(latest):
            store.set_settings(update_dismissed="")  # asked on purpose: show it even if Not now hid it
            msg = f"Talent Search {latest} is out. You have {__version__}."
        else:
            msg = f"You have the newest version ({__version__})."
        return RedirectResponse("/settings?" + urlencode({"notice": msg}) + "#updates", status_code=303)

    @app.post("/settings/updates")
    async def set_updates(request: Request):
        on = (await request.form()).get("update_check") == "1"
        store.set_settings(update_check="1" if on else "0")
        msg = ("Talent Search checks for new versions once a day." if on else
               "Talent Search no longer checks for new versions. It contacts nothing at all.")
        return RedirectResponse("/settings?" + urlencode({"notice": msg}) + "#updates", status_code=303)

    # ------------------------------------------------------------ first-run tour
    def tour_for_page(request: Request) -> dict[str, Any] | None:
        """The tour to draw on this page, or None. A first run starts it; ?tour=short or ?tour=full starts a replay."""
        if request.method != "GET" or request.url.path.startswith(("/static/", "/api/")):
            return None
        try:
            asked = request.query_params.get("tour")
            if tour.state(store)["active"] and asked in tour.MODES:
                tour.restart(store, asked)  # a replay link starts over, even while a tour is running
            if not tour.state(store)["active"]:
                if request.url.path == "/connect" and request.query_params.get("tour") not in tour.MODES:
                    return None  # never over the install buttons on their own
                if request.query_params.get("tour") in tour.MODES:
                    tour.start(store, request.query_params["tour"])
                elif tour.should_autostart(store):
                    tour.start(store, tour.FULL)
            payload = tour.payload(store)
            if payload and request.url.path == "/connect":
                payload["app"] = fit_app()  # the tour's app menu starts on the app this computer has
            if payload and request.url.path == "/connect" and request.query_params.get("tour") not in tour.MODES:
                if payload["steps"][payload["step"]].get("path") != "/connect":
                    return None  # a tour running elsewhere doesn't cover the install buttons
            return payload
        except Exception:  # the tour must never break a page
            log.exception("tour state could not be read")
            return None

    def tour_start_path() -> str:
        p = tour.payload(store)
        return (p["steps"][p["step"]]["path"] if p else None) or "/"

    @app.post("/tour/start")
    async def tour_start(request: Request):
        """Start the tour (mode full or short) and go to its first page."""
        mode = str((await request.form()).get("mode") or tour.SHORT)
        if mode not in tour.MODES:
            raise HTTPException(422, "mode must be full or short")
        tour.start(store, mode)
        return RedirectResponse(tour_start_path(), status_code=303)

    @app.post("/tour/step")
    async def tour_step(request: Request):
        """Remember which step the user is on, so the tour carries across pages."""
        raw = str((await request.form()).get("step") or "")
        if not raw.lstrip("-").isdigit():
            raise HTTPException(422, "step must be a number")
        n = tour.set_step(store, int(raw))
        if n is None:
            return JSONResponse({"ok": False, "detail": "No tour is running."}, status_code=409)
        return {"ok": True, "step": n}

    @app.post("/tour/load")
    def tour_load(request: Request):
        """The tour's own button: add the demo people (full tour only), then show the next step."""
        added = tour.load_demo(store)
        if added is None:
            return back(request, error="The demo people are only added by the full tour.")
        return RedirectResponse(tour_start_path(), status_code=303)

    @app.post("/tour/skip")
    def tour_skip(request: Request):
        """End the tour now. Demo people stay until Clear demo data; nothing else is touched."""
        tour.end(store)
        return back(request)  # stay on the page the tour was ended from

    @app.post("/tour/finish")
    def tour_finish(request: Request):
        """The last step: close the tour and leave the demo people to explore."""
        tour.end(store)
        return back(request)

    # ------------------------------------------------------------ jobs
    @app.get("/jobs", response_class=HTMLResponse)
    def jobs_page(request: Request, status: str = ""):
        status = status if status in (*JOB_STATUSES, "all") else "open"  # open jobs first; All is one click away
        jobs = store.list_jobs(status if status in JOB_STATUSES else None)
        hints = actions.twin_hints(jobs)
        return page(request, "jobs.html", jobs=[{**j, "hint": hints.get(j["id"])} for j in jobs], status=status)

    @app.post("/jobs/wording")
    async def save_wording(request: Request):
        """'I hire for my own company': in-house wording (Hiring team passed, Where each team stands)."""
        form = await request.form()
        on = str(form.get("inhouse") or "") == "1"
        actions.set_inhouse(store, on)
        notice = ("Using in-house wording, since you hire for your own company." if on
                  else "Using agency wording, since you hire for clients.")
        go = str(form.get("next") or "")
        go = go if go in ("/", "/settings", "/jobs") else "/jobs"
        return RedirectResponse(go + "?" + urlencode({"notice": notice}), status_code=303)

    @app.get("/jobs/new", response_class=HTMLResponse)
    def new_job(request: Request, company: str = ""):
        # From a client's page: the company is filled in, so the new job lands on that client.
        return page(request, "job_form.html", j={"stage_set": actions.default_stage_set(store),
                                                 "company": company.strip()[:200] or None}, error=None,
                    stage_sets=actions.STAGE_SETS, copy_jobs=store.list_jobs(None))

    @app.post("/jobs", response_class=HTMLResponse)
    async def create_job(request: Request):
        form = await request.form()
        data = {k: str(form.get(k) or "") for k in ("title", "company", "location", "description", *JOB_EXTRA_FIELDS)}
        stages = [s for s in str(form.get("stages") or "").splitlines() if s.strip()]
        picked = str(form.get("stage_set") or "default")
        copy_from = str(form.get("copy_from") or "").strip()
        twins = store.similar_open_jobs(data["title"], data["company"])
        try:
            if stages:
                chosen = stages
            elif copy_from.isdigit():
                chosen = actions.new_job_stages(store, from_job_id=int(copy_from))
            else:
                chosen = actions.stage_set(picked)
            from_set = not stages and not copy_from.isdigit()
            stages, out_note = actions.with_out_stages(chosen)
            job = store.add_job(**data, stages=stages or None)
            if from_set:
                actions.apply_set_groups(store, job["id"], picked)
        except ValueError as exc:
            return page(request, "job_form.html", j={**data, "stages": str(form.get("stages") or ""),
                                                     "stage_set": picked, "copy_from": copy_from}, error=str(exc),
                        stage_sets=actions.STAGE_SETS, copy_jobs=store.list_jobs(None))
        notes = ["Created."] if twins or out_note else []
        if twins:
            ids = ", ".join(f"#{j['id']}" for j in twins)
            notes.append(f"Heads up: open job {ids} has the same title and company. If it's a duplicate, close one "
                         "of them.")
        if out_note:
            notes.append(out_note)
        if notes:
            return RedirectResponse(f"/jobs/{job['id']}?{urlencode({'notice': ' '.join(notes)})}", status_code=303)
        return RedirectResponse(f"/jobs/{job['id']}", status_code=303)

    @app.get("/today")
    def today_redirect():
        """Today is the front page: /today is only a way people guess at it."""
        return RedirectResponse("/", status_code=307)

    def job_hl_href(job_id: int, hl_map: dict[str, str], skill: str | None = None, clear: bool = False,
                    rid: Any = None) -> str:
        """The same toggle as hl_href, for the job table: it goes back to /jobs/<id>?view=table."""
        link = hl_href({"view": "table"}, hl_map, skill, clear=clear, rid=rid)
        return f"/jobs/{job_id}" + link[len("/candidates"):]

    env.globals["job_hl_href"] = job_hl_href

    def job_head(job_id: int) -> dict[str, Any]:
        """The numbers and copy text the job header shows on every tab: "4 active · 1 out" and Copy client update."""
        return {"nums": actions.job_numbers(store, job_id),
                "status_text": actions.job_status_text(store, job_id, omit_stages=actions.page_omit(store, job_id))}

    def pipeline_ctx(job_id: int, hl_raw: str = "", **extra: Any) -> dict[str, Any]:
        """What _pipeline.html needs: the stage groups with each person's skills, and with highlights picked, the
        people in each stage sorted by tiers (most picks first, then the earlier pick), the same as Candidates."""
        hl_map = dict(searchquery.parse_hl(hl_raw))
        groups = store.pipeline_by_stage(job_id)
        ids = [a["candidate_id"] for g in groups for a in g["candidates"]]
        tags: dict[int, list[str]] = {}
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            for r in store._rows("SELECT candidate_id, tag FROM candidate_tags WHERE candidate_id IN ("
                                 + ",".join("?" * len(part)) + ") ORDER BY tag COLLATE NOCASE", tuple(part)):
                tags.setdefault(r["candidate_id"], []).append(r["tag"])
        for g in groups:
            for a in g["candidates"]:
                a["tags"] = tags.get(a["candidate_id"], [])
            if hl_map:  # skills and title picks, aliases counted as one, the same tiers as Candidates
                def key(a: dict[str, Any]) -> tuple[int, ...]:
                    flags = _hits({"tags": a["tags"], "current_title": a.get("current_title")}, hl_map)
                    return (-sum(flags), *(not f for f in flags))
                g["candidates"] = sorted(g["candidates"], key=key)
        return dict(groups=groups, hl=hl_map, hl_param=searchquery.join_hl(hl_map.items()), hl_clear=job_hl_href(job_id, hl_map, clear=True),
                    hl_bar=[{"skill": h, "color": c, "n": i, "href": job_hl_href(job_id, hl_map, h),
                             "title": h.startswith("title:"), "label": h[6:].strip() if h.startswith("title:") else h}
                            for i, (h, c) in enumerate(hl_map.items(), start=1)], **extra)

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    def job_detail(request: Request, job_id: int, view: str = "", q: str = "", show: str = "", ask_cancel: str = "",
                   hl: str = ""):
        job = job_or_404(job_id)
        # ?omit= previews a choice without saving it; otherwise the job's remembered Leave out choice applies.
        omit = [o for o in request.query_params.getlist("omit") if o.strip()] or actions.page_omit(store, job_id)
        if view in ("board", "table"):
            store.set_settings(pipeline_view=view)
        view = view if view in ("board", "table") else store.setting("pipeline_view")
        add_results = []
        if q.strip():
            in_pipe = {a["candidate_id"] for a in store.pipeline(job_id)}
            add_results = [h.candidate for h in search.search(q, limit=8).hits if h.candidate["id"] not in in_pipe]
        status_text = actions.job_status_text(store, job_id, omit_stages=omit)
        ctx = dict(job=job, **pipeline_ctx(job_id, hl), stages=store.job_stages(job_id), view=view,
                   status_names=actions.status_names(store, job_id, status_text),
                   inject_warnings=injection.job_warnings(job),
                   q=q, add_results=add_results, prompt=recipes.source_for_job(job, guard=site_guard.enabled(store)),
                   next_iv=actions.next_interviews(store, job_id), omit=omit,
                   status_text=status_text,
                   hidden_note=actions.hidden_note(store, job_id, omit),
                   nums=actions.job_numbers(store, job_id), todos=_todos(job_id), show=show,
                   omit_default=not actions.has_saved_omit(store, job_id) and not request.query_params.getlist("omit"),
                   close=actions.close_out_plan(store, job_id),
                   shown_active=actions.job_numbers(store, job_id, actions._omitted(store, job_id, omit))["active"],
                   ask=actions.exit_interviews(store, limits.id_param(ask_cancel), job_id) if limits.id_param(ask_cancel) is not None else None)
        if is_htmx(request) and request.headers.get("HX-Target") == "add-results":
            return page(request, "_add_results.html", **ctx)
        return page(request, "job.html", **ctx)

    @app.post("/jobs/{job_id}", response_class=HTMLResponse)
    async def update_job(request: Request, job_id: int):
        job_or_404(job_id)
        form = await request.form()
        data = {k: str(form.get(k) or "") for k in ("title", "company", "location", "description", "status",
                                                    *JOB_EXTRA_FIELDS) if k in form}
        if not data.get("openings", "x").strip() and job_id in store.openings_unset_ids():
            data.pop("openings")  # left blank on an import-made job: still not set, rather than a made-up 1
        try:
            store.update_job(job_id, **data)
        except ValueError as exc:
            return page(request, "job_form.html", j={**store.get_job(job_id), **data}, error=str(exc),
                        **job_form_ctx(job_id))
        plan = actions.close_out_plan(store, job_id) if data.get("status") == "closed" else None
        if plan:
            n = plan["count"]
            notice = (f"Job closed. Its pipeline is kept. {n} {'person is' if n == 1 else 'people are'} still in "
                      "play; you can move them out below.")
            return RedirectResponse(f"/jobs/{job_id}?{urlencode({'notice': notice})}#close-out", status_code=303)
        if set(data) == {"status"} and data["status"] == "closed":
            return RedirectResponse(f"/jobs/{job_id}?{urlencode({'notice': 'Job closed. Its pipeline is kept.'})}",
                                    status_code=303)
        return RedirectResponse(f"/jobs/{job_id}", status_code=303)

    @app.post("/jobs/{job_id}/close-out")
    async def close_out_form(request: Request, job_id: int):
        """Move everyone still in play to Rejected (Position filled), cancel their upcoming interviews and,
        when "Also close the job" is ticked, close it. Changes lists it as one change with its own undo."""
        job_or_404(job_id)
        form = await request.form()
        try:
            done = actions.close_out(store, job_id, by="app", close_job=str(form.get("close_job") or "") == "1")
        except ValueError as exc:
            return RedirectResponse(f"/jobs/{job_id}?{urlencode({'flash_error': str(exc)})}", status_code=303)
        n, m = done["moved"], done["cancelled"]
        notice = (f"Moved {n} {'person' if n == 1 else 'people'} to {done['stage']} (Position filled)"
                  + (f" and cancelled {m} upcoming interview{'' if m == 1 else 's'}." if m else ".")
                  + (" The job is closed." if done["closed_job"] else "")
                  + " You can undo this close-out from Changes.")
        return RedirectResponse(f"/jobs/{job_id}?{urlencode({'notice': notice})}", status_code=303)

    @app.post("/jobs/{job_id}/cancel-interviews")
    async def cancel_interviews_form(request: Request, job_id: int):
        """The "Cancel it?" question after moving someone out or to hired."""
        job_or_404(job_id)
        form = await request.form()
        cid = str(form.get("candidate_id") or "")
        if not cid.isdigit():
            return RedirectResponse(f"/jobs/{job_id}", status_code=303)
        keep = {i["id"] for i in actions.upcoming_for(store, int(cid), job_id)}
        ids = [int(v) for v in form.getlist("interview_id") if str(v).isdigit() and int(v) in keep]
        for iv in ids:
            store.update_interview(iv, cancel=True, candidate_id=int(cid), by="app")
        notice = (f"Cancelled {'the interview' if len(ids) == 1 else f'{len(ids)} interviews'}. It stays on the "
                  "timeline, marked cancelled." if ids else "Nothing to cancel. It may already be cancelled.")
        return RedirectResponse(f"/jobs/{job_id}?{urlencode({'notice': notice})}", status_code=303)

    @app.post("/jobs/{job_id}/omit")
    async def save_omit(request: Request, job_id: int):
        """Remember which stages to leave out of this job's status update, here, on /jobs and for the AI."""
        job_or_404(job_id)
        form = await request.form()
        names = [str(v) for v in form.getlist("omit")]
        stages = {s["name"].lower(): s["name"] for s in store.job_stages(job_id)}
        kept = actions.save_omit(store, job_id, [stages[n.lower()] for n in names if n.lower() in stages])
        notice = ("Status updates for this job now leave out " + ", ".join(kept) + "." if kept
                  else "Status updates for this job now include every stage.")
        return RedirectResponse(f"/jobs/{job_id}/edit?{urlencode({'notice': notice})}#omit", status_code=303)

    def job_form_ctx(job_id: int) -> dict[str, Any]:
        return dict(stages=store.job_stages(job_id), outcomes=STAGE_OUTCOMES, statuses=JOB_STATUSES,
                    omit=actions.page_omit(store, job_id))

    @app.get("/jobs/{job_id}/edit", response_class=HTMLResponse)
    def edit_job(request: Request, job_id: int):
        j = {**job_or_404(job_id), "openings_unset": job_id in store.openings_unset_ids()}
        return page(request, "job_form.html", j=j, error=None, **job_form_ctx(job_id))

    @app.post("/jobs/{job_id}/stages", response_class=HTMLResponse)
    async def edit_stages(request: Request, job_id: int):
        job_or_404(job_id)
        form = await request.form()
        op = str(form.get("op") or "row")
        name = str(form.get("stage") or "")
        notice = ""
        picked = str(form.get("outcome") or "")
        if op == "row":  # Edit job's stage row: a new name, a new Counts as, or both
            new = str(form.get("new_name") or "").strip()
            cur_stage = next((s for s in store.job_stages(job_id) if s["name"].lower() == name.lower()), None)
            if cur_stage and new and new != cur_stage["name"]:
                op = "rename"
            elif cur_stage and picked:
                group = env.globals["stage_groups_of"](job_id).get(cur_stage["name"].lower())
                now = f"open:{group}" if cur_stage["outcome"] == "open" else cur_stage["outcome"]
                op = "outcome" if picked != now else "none"
            else:
                op = "none"
        try:
            if op != "add" and not name.strip():  # a blank name would otherwise mean the first stage
                raise ValueError("Pick which stage to change first. Nothing was changed.")
            if op == "add":
                store.add_stage(job_id, str(form.get("new_name") or ""), after=str(form.get("after") or "") or None)
            elif op == "rename":
                store.rename_stage(job_id, name, str(form.get("new_name") or ""),
                                   outcome=None if picked.startswith("open:") else (picked or None))
            elif op in ("up", "down"):
                names = [s["name"] for s in store.job_stages(job_id)]
                i = [n.lower() for n in names].index(name.lower())
                j = i - 1 if op == "up" else i + 1
                if 0 <= j < len(names):
                    names[i], names[j] = names[j], names[i]
                    store.reorder_stages(job_id, names)
            elif op == "outcome":
                picked = str(form.get("outcome") or "open")
                step = picked.split(":", 1)[1] if picked.startswith("open:") else None
                res = actions.change_stage_outcome(store, job_id, name, "open" if step else picked)
                notice = res["notice"]
                if step:  # In play, counted as this funnel step in client reports
                    got = reports.set_stage_group(store, job_id, name, step)
                    word = (reports.INHOUSE_LABELS if actions.inhouse(store) else reports.GROUP_LABELS)[step]
                    notice = " ".join(x for x in (notice, f"Reports now count {got['stage']} as {word}.") if x)
                if res["asks"]:  # people already in the stage who still have interviews: offer to cancel
                    return RedirectResponse(f"/jobs/{job_id}?{urlencode({'ask_cancel': res['asks'][0]['candidate_id'], 'notice': notice})}#pipeline",
                                            status_code=303)
            elif op == "remove":
                store.remove_empty_stage(job_id, name)
        except ValueError as exc:
            return page(request, "job_form.html", j=store.get_job(job_id), error=str(exc), **job_form_ctx(job_id))
        return RedirectResponse(f"/jobs/{job_id}/edit" + (f"?{urlencode({'notice': notice})}" if notice else "")
                                + "#stages", status_code=303)

    def resubmit_warning(candidate_id: int, job_id: int, before: str | None) -> str:
        """After an add or a move into a Submitted or Presented stage: the warning when the person was already
        submitted to this client in the last 12 months, else ''."""
        sub = reports.submittal_note(store, candidate_id, job_id)
        return (sub["warning"] or "") if sub and sub["stage"] != before else ""

    def add_with_warning(candidate_id: int, job_id: int) -> str:
        """add_to_pipeline (first stage), and the resubmit warning when that stage is a submittal."""
        before = next((p["stage"] for p in store.candidate_pipelines(candidate_id) if p["job_id"] == job_id), None)
        store.add_to_pipeline(candidate_id, job_id)
        elsewhere = None if before else outreach.other_clients_text(store, candidate_id, job_id)
        return " ".join(w for w in (resubmit_warning(candidate_id, job_id, before), elsewhere) if w)

    @app.post("/jobs/{job_id}/move", response_class=HTMLResponse)
    async def move(request: Request, job_id: int):
        job = job_or_404(job_id)
        form = await request.form()
        cid = str(form.get("candidate_id") or "")
        error, ask, resubmit = None, None, ""
        try:
            before = next((p["stage"] for p in store.candidate_pipelines(int(cid)) if p["job_id"] == job_id), None)
            store.move_stage(int(cid), job_id, str(form.get("stage") or ""), notes=str(form.get("notes") or "") or None,
                             by="app")
            ask = actions.exit_interviews(store, int(cid), job_id) or None
            resubmit = resubmit_warning(int(cid), job_id, before)
        except (ValueError, NotFound) as exc:
            error = str(exc)
        if is_htmx(request):
            view = str(form.get("view") or store.setting("pipeline_view"))
            return page(request, "_pipeline.html", job=job, **pipeline_ctx(job_id, str(form.get("hl") or "")),
                        stages=store.job_stages(job_id), view=view, error=error, ask=ask, resubmit=resubmit,
                        next_iv=actions.next_interviews(store, job_id))
        if ask:
            q = {"ask_cancel": cid, **({"flash_error": resubmit} if resubmit else {})}
            return RedirectResponse(f"/jobs/{job_id}?{urlencode(q)}#pipeline", status_code=303)
        return back(request, f"/jobs/{job_id}", error=error or resubmit)

    @app.post("/jobs/{job_id}/move-many", response_class=HTMLResponse)
    async def move_many(request: Request, job_id: int):
        """The job table's "Move N ticked to [stage]" bar: one action, one status line, one Undo (also on Changes)."""
        job = job_or_404(job_id)
        form = await request.form(max_fields=FORM_FIELDS_MAX)
        ids = [int(v) for v in form.getlist("candidate_ids") if str(v).isdigit()]
        stage = str(form.get("stage") or "").strip()
        error, status, batch_id = None, "", None
        if not ids:
            error = "Tick at least one person first. Nobody was moved."
        elif not stage:
            error = "Pick the stage to move them to. Nobody was moved."
        else:
            try:
                res = bulkmove.move_many(store, job_id, ids, stage, by="app")
                status, batch_id = bulkmove.summary(res), res["batch_id"]
            except ValueError as exc:
                error = f"{exc} Nobody was moved."
        if is_htmx(request):
            return page(request, "_pipeline.html", job=job, **pipeline_ctx(job_id, str(form.get("hl") or "")),
                        stages=store.job_stages(job_id), view="table", error=error, status=status, batch_id=batch_id,
                        next_iv=actions.next_interviews(store, job_id))
        if error:
            return back(request, f"/jobs/{job_id}?view=table", error=error)
        return back(request, f"/jobs/{job_id}?view=table", notice=status + (" You can undo it under Changes." if batch_id else ""))

    @app.post("/jobs/{job_id}/move-many/{batch_id}/undo", response_class=HTMLResponse)
    async def move_many_undo(request: Request, job_id: int, batch_id: int):
        job = job_or_404(job_id)
        form = await request.form()
        error, status = None, ""
        b = bulkmove.batch(store, batch_id)
        if b is None or b.get("job_id") != job_id:
            error = "That move is gone. Reload the page."
        else:
            try:
                status = bulkmove.undo(store, batch_id, by="app")
            except (NotFound, ValueError) as exc:
                error = str(exc)
        if is_htmx(request):
            return page(request, "_pipeline.html", job=job, **pipeline_ctx(job_id, str(form.get("hl") or "")),
                        stages=store.job_stages(job_id), view="table", error=error, status=status,
                        next_iv=actions.next_interviews(store, job_id))
        return back(request, f"/jobs/{job_id}?view=table", notice=status, error=error or "")

    @app.post("/changes/bulk-move/{batch_id}/undo")
    def undo_bulk_move(request: Request, batch_id: int):
        try:
            notice = bulkmove.undo(store, batch_id, by="app")
        except NotFound:
            return back(request, "/changes", error="That move is gone. Reload the page.")
        except ValueError as exc:
            return back(request, "/changes", error=str(exc))
        return back(request, "/changes", notice=notice)

    @app.get("/jobs/{job_id}/submit/{candidate_id}", response_class=HTMLResponse)
    def submit_page(request: Request, job_id: int, candidate_id: int, notes: str = "", contact: str = ""):
        """Submit to client: what happens, any heads up, and the write-up draft to send from their own mail. The
        write-up has no private notes and no email or phone unless the recruiter ticks them (notes=1, contact=1)."""
        job = job_or_404(job_id)
        cand = cand_or_404(candidate_id)
        gone = chase.out_of_job(store, candidate_id, job_id)
        if gone:  # rejected, withdrawn or not in this job: no write-up, nothing to send
            return page(request, "submit.html", job=job, cand=cand, gone=gone)
        app_row = next(p for p in store.candidate_pipelines(candidate_id) if p["job_id"] == job_id)
        target = chase.submit_stage(store, job_id)
        done = bool(target) and app_row["stage"].lower() == target["name"].lower()
        with_notes, with_contact = notes == "1", contact == "1"
        return page(request, "submit.html", job=job, cand=cand, gone=None, stage=app_row["stage"], target=target,
                    done=done, since=app_row["stage_changed_at"], with_notes=with_notes, with_contact=with_contact,
                    draft=chase.writeup(store, candidate_id, job_id, include_notes=with_notes,
                                        include_contact=with_contact),
                    warning=None if done else chase.earlier_to_client(store, candidate_id, job_id),
                    elsewhere=chase.other_clients(store, candidate_id, job_id))

    @app.post("/jobs/{job_id}/submit/{candidate_id}")
    def submit_form(job_id: int, candidate_id: int):
        job_or_404(job_id)
        cand_or_404(candidate_id)
        go = f"/jobs/{job_id}/submit/{candidate_id}"
        try:
            got = chase.submit(store, candidate_id, job_id, by="app")
        except (ValueError, NotFound) as exc:
            return RedirectResponse(f"{go}?{urlencode({'flash_error': str(exc)})}", status_code=303)
        notice = (f"Moved to {got['stage']}. Now email the write-up from your own mail." if got["moved"]
                  else f"Already in {got['stage']}, so nothing moved.")
        return RedirectResponse(f"{go}?{urlencode({'notice': notice})}#draft", status_code=303)

    @app.post("/jobs/{job_id}/delete")
    def delete_job_form(job_id: int):
        """App window only. The AI has no tool to delete a job."""
        job = job_or_404(job_id)
        try:
            importers.backup_before_import(store, reason="delete")
        except ValueError as exc:
            return RedirectResponse(f"/jobs/{job_id}?{urlencode({'flash_error': str(exc)})}", status_code=303)
        store.delete_job(job_id)
        return RedirectResponse("/jobs?" + urlencode({"notice": f"Deleted {actions.job_label(job['title'], job.get('company'))}. "
                                                      "The candidates are still saved."}), status_code=303)

    @app.post("/jobs/{job_id}/add")
    async def add_existing(request: Request, job_id: int):
        job_or_404(job_id)
        form = await request.form()
        cid = str(form.get("candidate_id") or "")
        if not cid.isdigit():
            return RedirectResponse(f"/jobs/{job_id}", status_code=303)
        cand = cand_or_404(int(cid))
        warning = add_with_warning(cand["id"], job_id)
        # From the same-name box on Add: fill the details they have empty with what was typed. Never replace one.
        fill = {f: str(form.get("fill_" + f)).strip() for f in FILL_FIELDS
                if str(form.get("fill_" + f) or "").strip() and not (cand.get(f) or "").strip()}
        skipped = []
        while fill:
            try:
                store.update_candidate(cand["id"], by="app", **fill)
                break
            except DuplicateValue as exc:
                skipped.append(exc.label)
                fill.pop(exc.field, None)
            except ValueError:
                fill = {}
        notice = f"Added {cand['name']} to this job"
        if fill:
            notice += " and filled in their " + _and([FIELD_LABELS.get(f, f).lower() for f in fill])
        notice += "."
        if skipped:
            notice += f" Didn't fill the {_and(skipped)}: another saved candidate has it."
        q = {"notice": notice, **({"flash_error": warning} if warning else {})}
        return RedirectResponse(f"/jobs/{job_id}?{urlencode(q)}", status_code=303)

    # ------------------------------------------------------------ shortlist
    def to_shortlist(job_id: int, notice: str = "", error: str = "") -> RedirectResponse:
        q = urlencode([(k, v) for k, v in (("notice", notice), ("flash_error", error)) if v])
        return RedirectResponse(f"/jobs/{job_id}/shortlist" + (f"?{q}" if q else ""), status_code=303)

    @app.get("/jobs/{job_id}/shortlist", response_class=HTMLResponse)
    def shortlist_page(request: Request, job_id: int, choose: str = ""):
        """People the AI app proposed for this job. Keep saves (or links) them and adds them to the first stage;
        Pass sets them aside with an optional reason, so they aren't proposed for this job again."""
        job = job_or_404(job_id)
        rows = shortlist.listed(store, job_id, "proposed")
        for r in rows:
            r["check_lines"] = shortlist.check_lines(r.get("checks") or {})
        decided = shortlist.listed(store, job_id, "all", with_checks=False)
        return page(request, "shortlist.html", job=job, rows=rows, counts=shortlist.counts(store, job_id),
                    kept=[r for r in decided if r["status"] == "kept"],
                    passed=[r for r in decided if r["status"] == "passed"],
                    first_stage=(store.job_stages(job_id) or [{"name": "the first stage"}])[0]["name"],
                    keep_stages=shortlist.keep_stages(store, job_id),
                    prompt=recipes.source_for_job(job, guard=site_guard.enabled(store)),
                    choose=limits.id_param(choose))

    @app.post("/jobs/{job_id}/shortlist/keep-all")
    async def shortlist_keep_all(request: Request, job_id: int):
        job_or_404(job_id)
        form = await request.form()
        try:
            done = shortlist.keep_all(store, job_id, stage=str(form.get("stage") or "") or None)
        except (ValueError, NotFound) as exc:
            return to_shortlist(job_id, error=str(exc))
        n, left, held = len(done["kept"]), done["left"], done.get("held") or []
        stage = done["kept"][0]["stage"] if done["kept"] else ""
        notice = (f"Kept {n} {'person' if n == 1 else 'people'}" + (f" and added them to {stage}" if n else "") + "."
                  + (" You can undo this on Changes." if n else "")
                  + (f" {len(left)} {'needs' if len(left) == 1 else 'need'} your choice first: {_and(left)}."
                     if left else "")
                  + (f" Left {len(held)} whose name reads like a sentence; keep them one at a time if they are "
                     "real people." if held else ""))
        warn = " ".join(k["elsewhere"] for k in done["kept"] if k.get("elsewhere"))
        return to_shortlist(job_id, notice=notice, error=warn)

    @app.post("/jobs/{job_id}/shortlist/pass-all")
    async def shortlist_pass_all(request: Request, job_id: int):
        job_or_404(job_id)
        form = await request.form()
        n = shortlist.pass_all(store, job_id, str(form.get("reason") or ""))
        return to_shortlist(job_id, notice=f"Passed on {n} {'person' if n == 1 else 'people'}. They won't be "
                                           "proposed for this job again." if n else "Nobody was waiting.")

    @app.post("/jobs/{job_id}/shortlist/{prospect_id}/keep")
    async def shortlist_keep(request: Request, job_id: int, prospect_id: int):
        job_or_404(job_id)
        form = await request.form()
        link = str(form.get("link_id") or "")
        try:
            done = shortlist.keep(store, job_id, prospect_id, link_id=int(link) if link.isdigit() else None,
                                  as_new=str(form.get("as_new") or "") == "1", stage=str(form.get("stage") or "") or None)
        except shortlist.NeedsChoice as exc:
            return RedirectResponse(f"/jobs/{job_id}/shortlist?{urlencode({'choose': prospect_id, 'flash_error': str(exc)})}"
                                    f"#p{prospect_id}", status_code=303)
        except (ValueError, NotFound) as exc:
            return to_shortlist(job_id, error=str(exc))
        c = done["candidate"]
        if done["already"]:
            notice = f"Kept {c['name']}. They were already in this job, in {done['stage']}."
        else:
            notice = (f"{'Saved' if done['created'] else 'Kept'} {c['name']} and added them to {done['stage']}"
                      + ("." if done["created"] else ", linked to the person you already had."))
        return to_shortlist(job_id, notice=notice, error=done.get("elsewhere") or "")

    @app.post("/jobs/{job_id}/shortlist/{prospect_id}/pass")
    async def shortlist_pass(request: Request, job_id: int, prospect_id: int):
        job_or_404(job_id)
        form = await request.form()
        try:
            p = shortlist.pass_on(store, job_id, prospect_id, str(form.get("reason") or ""))
        except (ValueError, NotFound) as exc:
            return to_shortlist(job_id, error=str(exc))
        return to_shortlist(job_id, notice=f"Passed on {p['name']}. They won't be proposed for this job again.")

    @app.post("/jobs/{job_id}/shortlist/{prospect_id}/put-back")
    def shortlist_put_back(job_id: int, prospect_id: int):
        job_or_404(job_id)
        try:
            p = shortlist.put_back(store, job_id, prospect_id)
        except (ValueError, NotFound) as exc:
            return to_shortlist(job_id, error=str(exc))
        return to_shortlist(job_id, notice=f"Put {p['name']} back on the Shortlist.")

    # ------------------------------------------------------------ follow-ups
    def followups_for(job_id: int) -> dict[str, Any]:
        """A job's follow-up sequence and where each person is in it, for the job page."""
        seq = outreach.sequence(store, job_id) or {}
        people = outreach.progress(store, job_id)
        for p in people:
            if p["status"] in ("due", "waiting"):
                p["due_text"] = outreach.due_text(p)
            elif p["status"] == "replied":
                move = outreach.reply_stage(store, p["candidate_id"], job_id)
                p["next_stage"] = move["to"] if move else None
        contact = outreach.contact_stage(store, job_id)
        return {"steps": seq.get("steps") or [], "since": seq.get("since"), "people": people,
                "defaults": list(outreach.DEFAULT_STEPS), "contact": contact["name"] if contact else None,
                "copy_from": outreach.sequence_jobs(store, exclude=job_id),
                "not_following": outreach.not_following(store, job_id) if seq else [],
                "preview": outreach.preview(seq.get("steps") or list(outreach.DEFAULT_STEPS)),
                "enrolled": len(seq.get("enrolled") or [])}

    @app.post("/jobs/{job_id}/sequence/enroll")
    async def enroll_existing(request: Request, job_id: int):
        """Enroll the people already messaged on this job into its follow-up steps (from today, or from their
        first message)."""
        job_or_404(job_id)
        form = await request.form()
        start = str(form.get("start") or "today")
        try:
            got = outreach.enroll_existing(store, job_id, None, start)
        except ValueError as exc:
            return back(request, f"/jobs/{job_id}/outreach#followups", error=str(exc))
        if not got:
            return back(request, f"/jobs/{job_id}/outreach#followups", notice="Nobody needed enrolling.")
        names = ", ".join(p["name"] for p in got[:3]) + (f" and {len(got) - 3} more" if len(got) > 3 else "")
        when = ("Their next follow-up counts from today." if start == "today" else
                "Their next follow-up comes due from their first message, so some may be due now.")
        return back(request, f"/jobs/{job_id}/outreach#followups", notice=(
            f"Enrolled {len(got)} {'person' if len(got) == 1 else 'people'} ({names}). {when}"))

    @app.post("/jobs/{job_id}/followups/batch")
    async def followups_batch(request: Request, job_id: int):
        """I sent them all: log the follow-up each ticked person is due, once each."""
        job_or_404(job_id)
        form = await request.form()
        ids = [int(v) for v in form.getlist("candidate_ids") if str(v).isdigit()]
        if not ids:
            return back(request, f"/jobs/{job_id}/outreach#followups", error="Nobody was picked.")
        try:
            got = outreach.log_sent_batch(store, job_id, ids)
        except NotFound as exc:
            return back(request, f"/jobs/{job_id}/outreach#followups", error=str(exc))
        n = len(got["logged"])
        notice = f"Logged the follow-up to {n} {'person' if n == 1 else 'people'}." if n else "Nothing new to log."
        if got["already"]:
            notice += f" Already logged today for {', '.join(got['already'][:3])}, so not again."
        return back(request, f"/jobs/{job_id}/outreach#followups", notice=notice)

    @app.get("/jobs/{job_id}/outreach", response_class=HTMLResponse)
    def outreach_page(request: Request, job_id: int):
        """Everyone messaged on a job: first message, step, next due, replied, source, and reply rates."""
        job = job_or_404(job_id)
        only = request.query_params.get("status") or None
        return page(request, "outreach.html", job=job, t=outreach.table(store, job_id, only=only),
                    not_following=len(outreach.not_following(store, job_id)))

    @app.post("/jobs/{job_id}/outreach/bulk")
    async def outreach_bulk(request: Request, job_id: int):
        """A bulk action on the people ticked on the Outreach tab: sent, replied, pause, resume or enroll."""
        job_or_404(job_id)
        form = await request.form()
        ids = [int(v) for v in form.getlist("candidate_ids") if str(v).isdigit()]
        try:
            notice = outreach.bulk_apply(store, job_id, str(form.get("action") or ""), ids,
                                         str(form.get("start") or "today"))
        except (ValueError, NotFound) as exc:
            return back(request, f"/jobs/{job_id}/outreach", error=str(exc))
        return back(request, f"/jobs/{job_id}/outreach", notice=notice)

    @app.post("/jobs/{job_id}/sequence/copy")
    async def copy_sequence(request: Request, job_id: int):
        """Copy steps from another job: the same cadence on a new req, with this job's title and client filled in."""
        job_or_404(job_id)
        form = await request.form()
        src = str(form.get("from_job_id") or "")
        try:
            if not src.isdigit():
                raise ValueError("Pick a job to copy the steps from.")
            steps = outreach.copy_sequence(store, job_id, int(src))
            name = store.get_job(int(src))["title"]
        except (ValueError, NotFound) as exc:
            return RedirectResponse(f"/jobs/{job_id}/outreach?{urlencode({'flash_error': str(exc), 'sequence': '1'})}#followups",
                                    status_code=303)
        notice = (f"Copied {len(steps)} steps from {name}. Follow-ups show on Today when they come due. "
                  "Check the text fits this job.")
        return RedirectResponse(f"/jobs/{job_id}/outreach?{urlencode({'notice': notice})}#followups", status_code=303)

    @app.post("/jobs/{job_id}/sequence")
    async def save_sequence(request: Request, job_id: int):
        job_or_404(job_id)
        form = await request.form()
        try:
            steps = outreach.save_sequence(store, job_id, [] if form.get("remove") else outreach.steps_from_form(form))
        except ValueError as exc:
            return RedirectResponse(f"/jobs/{job_id}/outreach?{urlencode({'flash_error': str(exc), 'sequence': '1'})}#followups",
                                    status_code=303)
        notice = (f"Saved {len(steps)} steps. Follow-ups show on Today when they come due." if steps
                  else "Follow-ups are off for this job.")
        return RedirectResponse(f"/jobs/{job_id}/outreach?{urlencode({'notice': notice})}#followups", status_code=303)

    @app.post("/jobs/{job_id}/followups/{candidate_id}/{op}")
    def followup_done(request: Request, job_id: int, candidate_id: int, op: str):
        """I sent it (logs the follow-up as a message on this job) or They replied (ends their follow-ups)."""
        job_or_404(job_id)
        cand = cand_or_404(candidate_id)
        if op not in ("sent", "replied"):
            raise HTTPException(404, "Not found")
        step = next((p for p in outreach.progress(store, job_id) if p["candidate_id"] == candidate_id), None)
        if op == "replied":
            entry = store.log(candidate_id, "message", "Replied", job_id=job_id, source="App")
            outreach.mark_reply(store, entry["id"])
            notice = f"Logged a reply from {cand['name']}. Their follow-ups for this job stop."
            move = outreach.reply_stage(store, candidate_id, job_id)
            if move:
                notice += f" They're still in {move['from']}: Move to {move['to']} is on Today when you're ready."
        else:
            label = step["label"] if step and step.get("label") else "Follow-up"
            store.log(candidate_id, "message", f"{label} sent", job_id=job_id, source="App")
            notice = f"Logged the {label.lower()} to {cand['name']}."
        return back(request, f"/jobs/{job_id}/outreach#followups", notice=notice)

    @app.get("/companies", response_class=HTMLResponse)
    def companies_page(request: Request, sort: str = "now"):
        """Every company people work at or worked at, and the open jobs there. A header click sorts by it."""
        rows = reports.companies(store)
        sort = sort if sort in ("company", "now", "before", "jobs") else "now"
        if sort == "company":
            rows = sorted(rows, key=lambda r: r["company"].lower())
        else:
            field = {"now": "now", "before": "before", "jobs": "open_jobs"}[sort]
            rows = sorted(rows, key=lambda r: (-(r[field] or 0), r["company"].lower()))
        return page(request, "companies.html", rows=rows, sort=sort)

    # ------------------------------------------------------------ clients
    @app.get("/clients", response_class=HTMLResponse)
    def clients_page(request: Request):
        rows = reports.overview(store)
        held = actions.held_jobs(store)
        return page(request, "clients.html", rows=rows, no_company=reports.no_company_jobs(store),
                    digest_text=actions.status_digest(store) if rows or held else "",
                    chase_n=len(chase.chase_list(store, days=chase.chase_days(store))) if rows else 0)

    @app.get("/clients/due", response_class=HTMLResponse)
    def clients_due_page(request: Request):
        """The Friday send-out: every update due this week, ready to copy, email and mark as sent."""
        due = reports.due_updates(store)
        return page(request, "due.html", due=due, num=reports._num,
                    split={p["key"]: reports.split_note(store, p["key"]) for p in due["parts"]})

    @app.post("/clients/new")
    async def new_client(request: Request):
        """A client before its first job: name, and if known its contacts, update day and time zone."""
        form = await request.form()
        fields = {k: str(form.get(k) or "") for k in ("contacts", "update_day", "time_zone")}
        try:
            got = reports.create_client(store, str(form.get("name") or ""), **fields)
        except ValueError as exc:
            return RedirectResponse("/clients?" + urlencode({"flash_error": str(exc)}), status_code=303)
        c = got["client"]
        notice = (f"Added {c['name']}. Add its first job when the req comes in." if got["created"]
                  else f"{c['name']} is already here, so nothing changed.")
        return RedirectResponse(f"/clients/{c['slug']}?{urlencode({'notice': notice})}", status_code=303)

    @app.get("/clients/chase", response_class=HTMLResponse)
    def chase_page(request: Request):
        """Everyone waiting on a client's feedback, per client and hiring manager, with a nudge for each."""
        days = chase.chase_days(store)
        left: dict[str, Any] = {}
        groups = chase.chase_list(store, days=days, left_out=left)
        for g in groups:  # a snoozed nudge says when it was chased and when it's next due, and isn't drafted again
            if g.get("next_on"):
                g["chased_line"] = chase.chased_line(g.get("chased_at"), g["next_on"])
        return page(request, "chase.html", groups=groups, days=days, slug=reports.slug, left_out=left,
                    shown=chase.PAGE_SHOWN, show_all=str(request.query_params.get("all") or "")[:200],
                    max_days=chase.chase_max_days(store), stage_choices=chase.stage_choices(store))

    @app.post("/clients/chase/days")
    async def chase_days_form(request: Request):
        form = await request.form()
        try:
            n = chase.set_chase_days(store, form.get("days"))
            top = chase.set_chase_max_days(store, form.get("max_days")) if "max_days" in form else \
                chase.chase_max_days(store)
        except ValueError as exc:
            return RedirectResponse("/clients/chase?" + urlencode({"flash_error": str(exc)}), status_code=303)
        span = f"{n} to {top} days" if top else f"{n} days or more"
        return RedirectResponse("/clients/chase?" + urlencode({"notice": f"Now listing people waiting {span}."}),
                                status_code=303)

    @app.post("/clients/chase/stages")
    async def chase_stages_form(request: Request):
        """Which client-facing stages the chase counts (Onsite and reference checks are left out by default)."""
        form = await request.form()
        chase.set_stage_picks(store, [str(x) for x in form.getlist("shown")][:200],
                              [str(x) for x in form.getlist("count")][:200])
        return RedirectResponse("/clients/chase?" + urlencode({"notice": "Saved which stages the chase counts."}),
                                status_code=303)

    opsreview.register_routes(app, store, page)  # /clients/review, before /clients/{slug}

    def client_or_404(slug: str) -> dict[str, Any]:
        try:
            return reports.client(store, reports.unslug(slug))
        except NotFound:
            raise HTTPException(404, "Client not found")

    def client_report_or_error(c: dict[str, Any], since: str, until: str,
                               manager: str | None = None) -> tuple[dict[str, Any], str]:
        try:
            return reports.report(store, c["key"], since or None, until or None, manager=manager), ""
        except ValueError as exc:
            return reports.report(store, c["key"], manager=manager), str(exc)

    def export_manager(request: Request) -> str | None:
        """The hiring manager an export is for (?manager=, a manager_key; '' for jobs with no hiring manager), or None
        for the whole client. Each manager's section on the client page links its own files, so a file never carries
        another manager's people."""
        if "manager" not in request.query_params:
            return None
        return reports.manager_key(str(request.query_params.get("manager") or ""))

    def export_name(c: dict[str, Any], manager: str | None) -> str:
        name = re.sub(r"[^A-Za-z0-9-]+", "-", c["slug"]).strip("-") or "client"
        if manager is None:
            return name
        return name + "-" + (re.sub(r"[^A-Za-z0-9-]+", "-", manager).strip("-") or "no-manager")

    @app.get("/clients/{slug}/desk", response_class=HTMLResponse)
    def client_desk_page(request: Request, slug: str):
        """One client's run sheet: the update, who to chase, feedback owed, offers and follow-ups, in work order."""
        c = client_or_404(slug)
        return page(request, "desk.html", c=c, d=desk.desk(store, c["key"]), max_items=desk.MAX_ITEMS)

    @app.get("/clients/{slug}", response_class=HTMLResponse)
    def client_page(request: Request, slug: str, until: str = "", edit: str = ""):
        c = client_or_404(slug)
        # The Period menu sends since="" (since the last update), a date a week back, or "custom" with two dates.
        picks = [str(v) for v in request.query_params.getlist("since")]
        period = "custom" if "custom" in picks or until else ""
        since = next((v for v in picks if v and v != "custom"), "")
        rep, error = client_report_or_error(c, since, until)
        # In-house with hiring managers named, one update per manager; else the one client update.
        span = (None, None) if error else (since or None, until or None)
        parts = reports.reports_for(store, c["key"], *span) if reports.managers(store, c["key"]) else [rep]
        sections = [{"rep": r, "text": (t := reports.report_text(r)), "email": (e := reports.email_link(r, t)),
                     "mailto": e["href"] if e else None, "notes": reports.recruiter_notes(r),
                     "cc_email": chase.cc_main_link(r, t)} for r in parts]
        early = c.get("update_day") if c.get("update_day") and reports._day_start(
            c.get("update_day"), datetime.now(timezone.utc)) is None else None
        return page(request, "client.html", c=c, rep=rep, sections=sections, error=error, since=since, until=until,
                    early=early, split_note=reports.split_note(store, c["key"]),
                    submittals=reports.submittals(store, c["key"]),
                    updates=reports.updates(store, c["key"]), groups=reports.GROUPS, days=reports.UPDATE_DAYS,
                    labels=rep.get("labels") or (reports.INHOUSE_LABELS if rep["inhouse"] else reports.GROUP_LABELS),
                    zones=reports.COMMON_ZONES, in_zone=reports.in_zone, due=bool(reports.due_parts(store, c["key"])),
                    num=reports._num, ai_moves=[m for x in sections for m in x["rep"]["ai_moves"]],
                    since_day=_local(rep["since"], "%Y-%m-%d"),
                    until_day=_local(rep["until"], "%Y-%m-%d"), period=period, editing=bool(edit),
                    week_ago=_local((datetime.now(timezone.utc) - timedelta(days=7)).isoformat(), "%Y-%m-%d"),
                    job_active={j["id"]: actions.job_numbers(store, j["id"])["active"] for j in c["jobs"]})

    @app.post("/clients/{slug}", response_class=HTMLResponse)
    async def save_client(request: Request, slug: str):
        c = client_or_404(slug)
        form = await request.form()
        fields = {k: str(form.get(k) or "") for k in ("name", "contacts", "notes", "update_day", "time_zone") if k in form}
        try:
            reports.save_client(store, c["key"], **fields)
        except ValueError as exc:
            return RedirectResponse(f"/clients/{c['slug']}?{urlencode({'flash_error': str(exc)})}#details",
                                    status_code=303)
        return RedirectResponse(f"/clients/{c['slug']}?{urlencode({'notice': 'Saved.'})}#details", status_code=303)

    @app.post("/clients/{slug}/sent")
    async def client_sent(request: Request, slug: str):
        """Mark this update as sent: keep a copy, and start the next one from now."""
        c = client_or_404(slug)
        form = await request.form()
        back = "/clients/due" if form.get("back") == "due" else f"/clients/{c['slug']}"
        manager = str(form["manager"]) if "manager" in form else None  # one hiring manager's update, in-house
        since, until = str(form.get("since") or "") or None, str(form.get("until") or "") or None
        try:
            # The confirm named the AI moves the page showed; one made since then stops it, so it's seen first.
            seen = {int(v) for v in str(form.get("ai_seen") or "").split(",") if v.strip().isdigit()}
            new = [m for m in reports.unreviewed_in(store, c["key"], manager, since, until)
                   if m["action_id"] not in seen]
            if new:
                it = "it" if len(new) == 1 else "them"
                raise ValueError(f"Not marked as sent: the update has {len(new)} move{'' if len(new) == 1 else 's'} "
                                 f"your AI app made that you haven't seen here yet: {reports.ai_moves_list(new)}. "
                                 f"Check {it} on this page, then mark the update as sent.")
            done = reports.mark_sent(store, c["key"], since, until, manager=manager)
        except ValueError as exc:
            return RedirectResponse(f"{back}?{urlencode({'flash_error': str(exc)})}", status_code=303)
        who = f"{done['manager']}'s update" if done.get("manager") else (
            "The update for jobs with no hiring manager" if manager is not None else "")
        if done.get("already"):
            notice = (f"Already marked as sent at {_local(done['sent_at'], '%-I:%M %p')}. Nothing new since, so "
                      "nothing changed.")
            return RedirectResponse(f"{back}?{urlencode({'notice': notice})}", status_code=303)
        if back == "/clients/due":
            notice = f"Marked {who or 'the update to ' + c['name']} as sent. A copy is kept on its page."
        else:
            notice = (f"Marked {who} as sent. A copy is kept below, and their next update starts from now." if who
                      else "Marked as sent. A copy is kept below, and the next update starts from now.")
        return RedirectResponse(f"{back}?{urlencode({'notice': notice})}", status_code=303)

    @app.post("/clients/{slug}/chased")
    async def client_chased(request: Request, slug: str):
        """The recruiter sent a hiring manager's nudge: Today stops asking until it's due again."""
        c = client_or_404(slug)
        form = await request.form()
        mk = reports.manager_key(str(form.get("manager") or ""))
        chase.mark_chased(store, c["key"], mk)
        who = str(form.get("manager_name") or "").strip()[:200] or c["name"]
        if form.get("back") == "desk":
            return RedirectResponse(f"/clients/{c['slug']}/desk?" + urlencode({"notice": f"Marked {who} as chased today."}),
                                    status_code=303)
        return RedirectResponse("/clients/chase?" + urlencode({"notice": f"Marked {who} as chased today."}),
                                status_code=303)

    @app.post("/clients/{slug}/chased-all")
    async def client_chased_all(request: Request, slug: str):
        """Mark the whole client chased, every hiring manager at once, and keep Today quiet for N days."""
        c = client_or_404(slug)
        form = await request.form()
        try:
            n = chase.snooze_days_from(form.get("snooze"))
        except ValueError as exc:
            return RedirectResponse("/clients/chase?" + urlencode({"flash_error": str(exc)}), status_code=303)
        chase.mark_client_chased(store, c["key"], n)
        span = f" Today stays quiet about them for {n} days." if n else ""
        return RedirectResponse("/clients/chase?" + urlencode({"notice": f"Marked {c['name']} as chased.{span}"}),
                                status_code=303)

    @app.post("/clients/{slug}/note")
    async def client_note_form(request: Request, slug: str):
        """The note that opens this client's next update (one per hiring manager when updates are split)."""
        c = client_or_404(slug)
        form = await request.form()
        manager = str(form["manager"]) if "manager" in form else None
        back = "/clients/due" if form.get("back") == "due" else f"/clients/{c['slug']}"
        try:
            text = reports.save_client_note(store, c["key"], str(form.get("note") or ""), manager)
        except ValueError as exc:
            return RedirectResponse(f"{back}?{urlencode({'flash_error': str(exc)})}", status_code=303)
        notice = ("Saved. The note opens the update, and Mark as sent clears it." if text
                  else "Took the note out of the update.")
        return RedirectResponse(f"{back}?{urlencode({'notice': notice})}#report", status_code=303)

    @app.post("/clients/{slug}/ai-reviewed")
    async def client_ai_reviewed(request: Request, slug: str):
        """The recruiter has looked at the AI's moves in this update: stop flagging them."""
        c = client_or_404(slug)
        form = await request.form()
        back = "/clients/due" if form.get("back") == "due" else f"/clients/{c['slug']}"
        n = reports.mark_ai_reviewed(store, [str(v) for v in form.getlist("action_id")])
        notice = (f"Marked {n} AI move{'' if n == 1 else 's'} as reviewed." if n
                  else "Those AI moves were already marked as reviewed.")
        return RedirectResponse(f"{back}?{urlencode({'notice': notice})}", status_code=303)

    @app.post("/clients/{slug}/updates/{update_id}/undo")
    def client_sent_undo(slug: str, update_id: int):
        c = client_or_404(slug)
        try:
            reports.undo_sent(store, c["key"], update_id)
        except ValueError as exc:
            return RedirectResponse(f"/clients/{c['slug']}?{urlencode({'flash_error': str(exc)})}", status_code=303)
        notice = "Took back that Mark as sent. The update starts where it did before."
        return RedirectResponse(f"/clients/{c['slug']}?{urlencode({'notice': notice})}", status_code=303)

    @app.get("/clients/{slug}/pipeline.csv")
    def client_csv(request: Request, slug: str, since: str = "", until: str = "", out: str = ""):
        c = client_or_404(slug)
        manager = export_manager(request)
        rep, _ = client_report_or_error(c, since, until, manager)
        stamp = datetime.now().strftime("%Y-%m-%d")
        name = export_name(c, manager)
        return Response(reports.pipeline_csv(rep, with_out=out == "1"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}-pipeline-{stamp}.csv"'})

    @app.get("/clients/{slug}/pipeline.xlsx")
    def client_xlsx(request: Request, slug: str, since: str = "", until: str = "", out: str = ""):
        c = client_or_404(slug)
        manager = export_manager(request)
        rep, _ = client_report_or_error(c, since, until, manager)
        head, rows = reports.pipeline_table(rep, with_out=out == "1", typed=True)
        name = export_name(c, manager)
        who = c["name"] + (f" ({rep['manager']})" if manager is not None and rep.get("manager") else "")
        return xlsx_response(xlsx_export.pipeline_workbook(head, rows, client=who),
                             f"{name}-pipeline-{datetime.now().strftime('%Y-%m-%d')}.xlsx")

    # ------------------------------------------------------- dashboard acts
    @app.post("/actions/interviews/out")
    async def exit_interviews_form(request: Request):
        """Today's "Dana is out of Backend but still has an interview" row: Cancel interview, or Keep it."""
        form = await request.form()
        cid, jid, op = (str(form.get(k) or "") for k in ("candidate_id", "job_id", "op"))
        group = next((g for g in actions.exit_prompts(store) if str(g["candidate_id"]) == cid
                      and str(g["job_id"]) == jid), None) if cid.isdigit() and jid.isdigit() else None
        if group is None or op not in ("cancel", "keep"):
            return back(request, notice="Nothing to change. That interview may already be cancelled or kept.")
        ids = [i["id"] for i in group["interviews"]]
        for iv in ids:
            if op == "cancel":
                store.update_interview(iv, cancel=True, candidate_id=int(cid), by="app")
            else:
                store.update_interview(iv, keep=True, candidate_id=int(cid), by="app")
        n = "the interview" if len(ids) == 1 else f"{len(ids)} interviews"
        notice = (f"Cancelled {n}. It stays on the timeline, marked cancelled." if op == "cancel"
                  else f"Kept {n}. It shows on Today as usual.")
        return back(request, notice=notice)

    @app.post("/actions/snooze")
    async def snooze(request: Request):
        form = await request.form()
        key = str(form.get("key") or "")
        days = str(form.get("days") or "7")
        if not key or not days.isdigit() or not 0 < int(days) < 3650:
            return back(request, error="Couldn't snooze that. Reload the page and try again.")
        store.snooze(key, int(days))
        return back(request, notice=f"Snoozed for {days} day{'' if days == '1' else 's'}.")

    @app.post("/actions/snooze-import")
    async def snooze_import(request: Request):
        """Snooze every stuck reminder about people one import or sync brought in."""
        form = await request.form()
        run = str(form.get("run") or "")[:40]
        n = actions.snooze_import(store, run) if run else 0
        if not n:
            return back(request, error="Nothing to snooze. Those reminders may be gone already.")
        return back(request, notice=f"Snoozed {n} stuck reminder{'' if n == 1 else 's'} from that import for "
                                    f"{actions.STUCK_SNOOZE_DAYS} days.")

    @app.post("/actions/todo")
    async def add_todo(request: Request):
        """Add a to-do to Today from Today or a job page, optionally about a job and from a day on."""
        form = await request.form()
        job = str(form.get("job_id") or "")
        due = str(form.get("due") or "").strip()
        try:
            job_id = int(job) if job.isdigit() else None
            if job_id is not None:
                store.get_job(job_id)
            s = actions.add_followup(store, str(form.get("text") or ""), due or None, job_id=job_id, source="App")
        except NotFound:
            return back(request, error="That job is gone. Reload the page and try again.")
        except ValueError as exc:
            msg = str(exc).replace("A suggestion needs some text.", "Write what the to-do is.")
            return back(request, error=msg)
        when = f" It shows on Today from {actions.local_time(s['due_on'] + 'T12:00:00', '%a %b %-d')}." \
            if s.get("due_on") and s["due_on"] > datetime.now().astimezone().date().isoformat() else ""
        return back(request, notice="To-do added." + when)

    @app.post("/actions/suggestions/{suggestion_id}/done")
    def suggestion_done(request: Request, suggestion_id: int):
        try:
            actions.complete_followup(store, suggestion_id)
        except NotFound:
            return back(request, error="That follow-up is already gone.")
        return back(request, notice="Marked done.")

    # ------------------------------------------------- deciding and interviews
    def _ids(raw: str) -> list[int]:
        return [i for i in map(limits.id_param, re.split(r"[,\s]+", raw or "")) if i is not None][:6]

    def _decide_back(job_id: int, error: str) -> RedirectResponse:
        """Always back to a fresh Decide form (never the page the stale form was sent from)."""
        return RedirectResponse(f"/jobs/{job_id}/decide?{urlencode({'flash_error': error})}", status_code=303)

    def _render_decide(request: Request, job_id: int, ids: str = "", warn: dict[str, Any] | None = None):
        job = job_or_404(job_id)
        try:
            d = decide.finalists(store, job_id, _ids(ids) or None)
        except ValueError as exc:
            return back(request, f"/jobs/{job_id}/decide", error=str(exc))
        return page(request, "decide.html", job=job, people=d["people"], more=d["more"], offer_stage=d["offer_stage"],
                    out_stage=d["out_stage"], ids=",".join(map(str, _ids(ids))), warn=warn,
                    pass_label="Hiring team passed" if actions.inhouse(store) else "Client passed")

    @app.get("/jobs/{job_id}/decide", response_class=HTMLResponse)
    def decide_page(request: Request, job_id: int, ids: str = ""):
        """The finalists side by side: every interview, who ran it, how it went and what each interviewer said."""
        return _render_decide(request, job_id, ids)

    @app.post("/jobs/{job_id}/decide")
    async def decide_form(request: Request, job_id: int):
        """Record a decision: offer to one, pass on the others. One change, undone as one under Changes. When
        feedback or an outcome is still missing for anyone in it, the page asks first (and can add nudge to-dos)."""
        job_or_404(job_id)
        form = await request.form()
        offer = str(form.get("offer") or "")
        if not offer.isdigit() and offer != "none":
            return _decide_back(job_id, "Pick who gets the offer, or No offer yet.")
        passed = [int(v) for v in form.getlist("pass") if str(v).isdigit()]
        offer_id = int(offer) if offer.isdigit() else None
        reason, note = str(form.get("reason") or "") or None, str(form.get("note") or "") or None
        if not form.get("confirmed"):
            missing = decide.missing_for(store, job_id, ([] if offer_id is None else [offer_id]) + passed)
            if missing:
                return _render_decide(request, job_id, str(form.get("ids") or ""), warn={
                    "lines": decide.warning_lines(missing), "offer": offer, "pass": passed, "reason": reason or "",
                    "note": note or "", "ids": str(form.get("ids") or ""),
                    "owed": bool(any(m["owed"] for m in missing))})
        try:
            res = decide.record_decision(store, job_id, offer_id, passed, reason=reason, note=note, by="app",
                                         nudge=bool(form.get("nudge")))
        except (ValueError, NotFound) as exc:
            if "in play" in str(exc):  # someone moved since the form was opened: a fresh form, not a bare error
                return RedirectResponse(f"/jobs/{job_id}/decide?" + urlencode(
                    {"notice": "Things changed since you opened this. Here's the latest."}), status_code=303)
            return _decide_back(job_id, str(exc))
        lets = res.get("todos", 0) - res.get("nudged", 0)
        notice = f"Recorded: {res['text']}." + (
            f" Cancelled {res['cancelled']} interview{'' if res['cancelled'] == 1 else 's'} still ahead." if res["cancelled"]
            else "") + (f" Added {lets} to-do{'' if lets == 1 else 's'} on Today to let them know." if lets > 0 else ""
                        ) + (f" Added {res['nudged']} to-do{'' if res['nudged'] == 1 else 's'} to ask for the missing "
                             "feedback." if res.get("nudged") else "") + " You can undo it under Changes."
        return RedirectResponse(f"/jobs/{job_id}?{urlencode({'notice': notice})}#pipeline", status_code=303)

    # ------------------------------------------------- the loop planner
    def _loop_page(request: Request, job_id: int, candidate: str = "", start: str = "", out: str = "",
                   cz: str = "", start_time: str = ""):
        job = job_or_404(job_id)
        tpl = loops.get_template(store, job_id)
        people = actions.in_play(store, job_id)
        plan, error = None, ""
        if candidate.isdigit() and tpl:
            try:
                plan = loops.plan(store, job_id, int(candidate),
                                  (f"{start}T{start_time}" if start and start_time.strip() else start) or None,
                                  interviews.interviewers(out),
                                  candidate_tz=cz or None)
            except (ValueError, NotFound) as exc:
                error = str(exc)
        return page(request, "loop.html", job=job, tpl=tpl, tpl_text=loops.template_text(tpl["sessions"]) if tpl else "",
                    hours=f"{tpl['hours'][0]}-{tpl['hours'][1]}" if tpl else "9-17", people=people,
                    cand_id=limits.id_param(candidate), start=start, start_time=start_time, out=out,
                    plan=plan, plan_error=error, cz=cz or (plan or {}).get("candidate_tz") or "")

    @app.get("/jobs/{job_id}/loop", response_class=HTMLResponse)
    def loop_page(request: Request, job_id: int, candidate: str = "", start: str = "", out: str = "",
                  cz: str = "", start_time: str = ""):
        """Plan a candidate's onsite loop from the job's template: slots, warnings and invite text to paste."""
        return _loop_page(request, job_id, candidate, start, out, cz, start_time)

    @app.post("/jobs/{job_id}/loop/template")
    async def loop_template_form(request: Request, job_id: int):
        job_or_404(job_id)
        form = await request.form()
        try:
            text = str(form.get("sessions") or "")
            if "s_name" in form:  # the Interview plan table: one row per session
                rows = zip(form.getlist("s_name"), form.getlist("s_min"), form.getlist("s_who"))
                text = "\n".join(" | ".join(str(v).replace("|", " ").strip() for v in r).rstrip(" |")
                                 for r in rows if str(r[0]).strip())
            saved = loops.save_template(store, job_id, text, str(form.get("hours") or ""))
        except ValueError as exc:
            return RedirectResponse(f"/jobs/{job_id}/loop?{urlencode({'flash_error': str(exc)})}", status_code=303)
        note = (f"Saved the interview plan: {len(saved['sessions'])} session{'' if len(saved['sessions']) == 1 else 's'}."
                if saved["sessions"] else "Removed the interview plan.")
        return RedirectResponse(f"/jobs/{job_id}/loop?{urlencode({'notice': note})}", status_code=303)

    @app.post("/jobs/{job_id}/loop/book")
    async def loop_book_form(request: Request, job_id: int):
        """Log the planned sessions as interviews (the same as logging each by hand). No calendar is written."""
        job_or_404(job_id)
        form = await request.form()
        cid = str(form.get("candidate_id") or "")
        names, ats = form.getlist("s_name"), form.getlist("s_at")
        mins, whos = form.getlist("s_min"), form.getlist("s_who")
        try:
            if not cid.isdigit() or not names or not len(names) == len(ats) == len(mins) == len(whos):
                raise ValueError("There is nothing to book. Plan the loop again.")
            tpl = {x["name"].casefold(): x["name"] for x in (loops.get_template(store, job_id) or {"sessions": []})["sessions"]}
            slots = [{"session": tpl[n.casefold()], "at": parse_when(a), "minutes": max(10, min(240, int(m))),
                      "interviewer": w or None}
                     for n, a, m, w in zip(names, ats, mins, whos) if n.casefold() in tpl and m.isdigit()][:loops.MAX_SESSIONS]
            if not slots:
                raise ValueError("There is nothing to book. Plan the loop again.")
            loops.book(store, int(cid), job_id, slots, by="app", candidate_tz=str(form.get("candidate_tz") or "") or None)
        except (ValueError, NotFound) as exc:
            return RedirectResponse(f"/jobs/{job_id}/loop?{urlencode({'flash_error': str(exc), 'candidate': cid})}",
                                    status_code=303)
        note = f"Logged {len(slots)} interview{'' if len(slots) == 1 else 's'}. You can see them under Interviews."
        return RedirectResponse(f"/jobs/{job_id}/loop?{urlencode({'notice': note})}", status_code=303)

    @app.post("/candidates/{candidate_id}/interviews/{entry_id}/feedback")
    async def feedback_form(request: Request, candidate_id: int, entry_id: int):
        """Add one interviewer's feedback to an interview, from the Decide view or the profile."""
        cand_or_404(candidate_id)
        form = await request.form()
        nxt = str(form.get("next") or "")
        nxt = nxt if safe_local_path(nxt.split("?", 1)[0]) else f"/candidates/{candidate_id}"
        verdict = str(form.get("verdict") or "").strip()
        who = str(form.get("interviewer") or "") or None
        try:
            if verdict:  # their own verdict too: the session's outcome rolls up from everyone's
                interviews.give_verdict(store, entry_id, verdict, who, str(form.get("text") or ""),
                                        candidate_id=candidate_id, by="app")
            else:
                store.add_interview_feedback(entry_id, str(form.get("text") or ""), who, candidate_id=candidate_id,
                                             by="app")
        except NotFound:
            raise HTTPException(404, "That interview isn't on this profile.")
        except ValueError as exc:
            return back(request, nxt, error=str(exc))
        sep = "&" if "?" in nxt else "?"
        left = interviews.owed_after(store.get_interview(entry_id))
        return RedirectResponse(f"{nxt}{sep}{urlencode({'notice': 'Feedback saved.' + left})}#iv-{entry_id}",
                                status_code=303)

    @app.post("/candidates/{candidate_id}/interviews/{entry_id}/verdict")
    async def verdict_form(request: Request, candidate_id: int, entry_id: int):
        """Record or change one interviewer's verdict on a session, from the Decide view."""
        cand_or_404(candidate_id)
        form = await request.form()
        nxt = str(form.get("next") or "")
        nxt = nxt if safe_local_path(nxt.split("?", 1)[0]) else f"/candidates/{candidate_id}"
        try:
            iv = interviews.give_verdict(store, entry_id, str(form.get("verdict") or ""),
                                         str(form.get("interviewer") or "") or None, candidate_id=candidate_id, by="app")
        except NotFound:
            raise HTTPException(404, "That interview isn't on this profile.")
        except ValueError as exc:
            return back(request, nxt, error=str(exc))
        notice = f"Saved. The session now reads {interview_label(iv['data']) or 'as recorded'}." + \
            interviews.owed_after(iv)
        sep = "&" if "?" in nxt else "?"
        return RedirectResponse(f"{nxt}{sep}{urlencode({'notice': notice})}#iv-{entry_id}", status_code=303)

    @app.get("/interviews/{interview_id}/job", response_class=HTMLResponse)
    def interview_job_page(request: Request, interview_id: int):
        """An interview logged with no job: pick which job it's for, so it lands in the right client's update."""
        try:
            got = chase.interview_jobs(store, interview_id)
        except NotFound:
            raise HTTPException(404, "Interview not found")
        return page(request, "interview_job.html", iv=got["interview"], jobs=got["jobs"])

    @app.post("/interviews/{interview_id}/job")
    async def interview_job_form(request: Request, interview_id: int):
        form = await request.form()
        jid = str(form.get("job_id") or "")
        try:
            iv = chase.set_interview_job(store, interview_id, int(jid) if jid.isdigit() else -1)
        except NotFound:
            raise HTTPException(404, "Interview not found")
        except ValueError as exc:
            return RedirectResponse(f"/interviews/{interview_id}/job?{urlencode({'flash_error': str(exc)})}",
                                    status_code=303)
        job = store.get_job(iv["job_id"])
        notice = f"That interview is now for {actions.job_label(job['title'], job.get('company'))}."
        return RedirectResponse(f"/candidates/{iv['candidate_id']}?{urlencode({'notice': notice})}#timeline",
                                status_code=303)

    @app.get("/interviews", response_class=HTMLResponse)
    def interviews_page(request: Request, week: str = "", view: str = "", month: str = ""):
        """The month calendar (the default), or with ?view=week or ?week=<day> the week: every session booked
        across all jobs, grouped into loops, with clashes and what's owed flagged."""
        calendar_prompt = recipes.log_calendar_interviews()
        if week or view == "week":
            try:
                day = interviews.week_day(week)
            except ValueError:
                day = None  # not a usable day: show this week
            return page(request, "interviews.html", w=interviews.week(store, day), calendar_prompt=calendar_prompt)
        try:
            first = interviews.month_first(month)
        except ValueError:
            first = interviews.month_first("")
        return page(request, "interviews_month.html", m=interviews.month(store, first), calendar_prompt=calendar_prompt)

    @app.get("/interviews.ics")
    def interviews_ics(month: str = "", cancelled: str = "", week: str = ""):
        """The month's (or week's) interviews, or every upcoming one, as a calendar file for the recruiter's own
        calendar app."""
        if week.strip():
            try:
                monday = interviews.week_start(interviews.week_day(week) or interviews.week_start())
                body = interviews.ics_for_week(store, monday)
            except ValueError as exc:
                raise HTTPException(400, str(exc))
            return Response(body, media_type="text/calendar; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="interviews-week-{monday.isoformat()}.ics"'})
        try:
            first = interviews.month_first(month) if month.strip() else None
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        name = f"interviews-{first.strftime('%Y-%m')}.ics" if first else "interviews-upcoming.ics"
        body = interviews.ics_for_month(store, first, True if cancelled == "1" else None)
        return Response(body, media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/candidates/{candidate_id}/interviews/{entry_id:int}.ics")
    def interview_ics(candidate_id: int, entry_id: int):
        """One interview as a calendar file (Add to calendar on the profile)."""
        try:
            body = interviews.ics_for_interview(store, candidate_id, entry_id)
        except LookupError:
            raise HTTPException(404, "Interview not found")
        return Response(body, media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="interview-{entry_id}.ics"'})

    @app.post("/candidates/{candidate_id}/interviews/{entry_id}/session")
    async def add_session_form(request: Request, candidate_id: int, entry_id: int):
        """Add another session on the same day and job as this interview, so an onsite loop can be built here."""
        cand_or_404(candidate_id)
        form = await request.form()
        try:
            iv = store.get_interview(entry_id, candidate_id)
        except NotFound:
            raise HTTPException(404, "That interview isn't on this profile.")
        at = str(form.get("time") or "").strip()
        try:
            if not re.fullmatch(r"\d{1,2}:\d{2}", at):
                raise ValueError("Pick a start time for the new session.")
            if iv["data"].get("all_day"):
                raise ValueError("That interview is all day, so there is no clock to add a session to. Give it a "
                                 "time first.")
            day = _local(iv["at"], "%Y-%m-%d")
            new = store.log(candidate_id, "interview", str(form.get("body") or ""), at=f"{day}T{at}",
                            job_id=iv.get("job_id"), source="App",
                            interviewer=str(form.get("interviewer") or "") or None)
        except ValueError as exc:
            return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'error': str(exc)})}#iv-{entry_id}",
                                    status_code=303)
        notice = (f"Added a session at {_local(new['at'], IV_TIME)}. It shows with the others as one loop."
                  + "".join(" " + n for n in new.get("when_notes") or []))
        return RedirectResponse(f"/candidates/{candidate_id}?{urlencode({'notice': notice})}#iv-{new['id']}",
                                status_code=303)

    offers.register_routes(app, store, page, back)  # the offer page, its answer and its one-click move
    plan.register_routes(app, store, page, back)  # the Hiring plan page

    @app.post("/changes/decision/{batch_id}/undo")
    def undo_decision_form(request: Request, batch_id: int):
        try:
            notice = decide.undo_decision(store, batch_id, by="app")
        except NotFound:
            return back(request, "/changes", error="That decision is gone. Reload the page.")
        except ValueError as exc:
            return back(request, "/changes", error=str(exc))
        return back(request, "/changes", notice=notice)

    @app.post("/actions/advance")
    async def advance(request: Request):
        form = await request.form()
        cid, jid, stage = (str(form.get(k) or "") for k in ("candidate_id", "job_id", "stage"))
        if not (cid.isdigit() and jid.isdigit() and stage):
            return back(request, error="Couldn't move that candidate. Reload the page and try again.")
        try:
            app_row = store.move_stage(int(cid), int(jid), stage, notes=str(form.get("notes") or "").strip() or None,
                                       by="app")
        except (ValueError, NotFound) as exc:
            return back(request, error=str(exc))
        return back(request, notice=f"Moved {app_row['candidate_name']} to {app_row['stage']}.")

    # ---------------------------------------------------------- AI changes
    def change_rows(who: str = "", since: str | None = None, limit: int = CHANGES_SHOWN) -> list[dict[str, Any]]:
        """Everything on Changes, newest first: profile edits by you or an import (kept on the timeline),
        and every write your AI app made (kept in its own log, with what each replaced)."""
        rows: list[dict[str, Any]] = []
        if who != "ai":
            where, params = ["t.kind = ?", "coalesce(t.source, '') <> ?"], [CHANGE_KIND, CHANGE_SOURCES["ai"]]
            if who in CHANGE_SOURCES:
                where.append("t.source = ?")
                params.append(CHANGE_SOURCES[who])
            if since:
                where.append("t.at >= ?")
                params.append(since)
            for r in store._rows(
                    f"""SELECT t.id, t.candidate_id, t.body, t.at, t.data, c.name AS candidate_name
                        FROM timeline t JOIN candidates c ON c.id = t.candidate_id WHERE {' AND '.join(where)}
                        ORDER BY t.at DESC, t.id DESC LIMIT ?""", (*params, limit)):
                d = _json_or_none(r["data"]) or {}
                lines = change_lines(d)
                rows.append({"at": r["at"], "who": d.get("by") if d.get("by") in CHANGE_WHO else "app",
                             "who_label": "You, on the Shortlist card in your AI app" if d.get("via") == "claude" else None,
                             "name": r["candidate_name"], "href": f"/candidates/{r['candidate_id']}#timeline",
                             "text": ("Undo: " if (r["body"] or "").startswith("Undid") else "")
                             + ("; ".join(lines) if lines else r["body"] or ""),
                             "undoable": bool(d.get("old")) and not d.get("undone_at") and not d.get("merged"),
                             "undone": bool(d.get("undone_at")), "undo_url": f"/changes/{r['id']}/undo",
                             "by_import": d.get("by") == "import"})
        if who in ("", "ai"):
            ai = store.ai_actions(since, limit)
            for a in ai:
                if a.get("batch_id"):  # one save_candidates call is one row: the batch's own, below
                    continue
                if a["candidate_id"]:
                    name, href = a["candidate_name"], f"/candidates/{a['candidate_id']}#timeline"
                elif a["job_id"]:
                    name, href = a["job_title"], f"/jobs/{a['job_id']}"
                elif a["kind"].startswith("client_"):
                    d = a.get("new_data") or {}
                    name, href = d.get("_client") or "Client", f"/clients/{reports.slug(d.get('_key') or '')}"
                elif a["kind"] == "saved_search":
                    name, href = "Saved search", "/candidates"
                else:
                    name, href = "To-do", "/"
                lines = change_lines(a["change_data"]) if a["kind"] == "profile" else []
                rows.append({"at": a["at"], "who": "ai", "name": name, "href": href,
                             "text": "; ".join(lines) if lines else ai_change_text(a), "undoable": a["undoable"],
                             "undone": bool(a["undone_at"]), "note": a.get("undo_note"),
                             "blocked": a.get("blocked"), "record": a.get("record"),
                             "undo_url": f"/changes/ai/{a['id']}/undo",
                             # newest first, so every newer AI change is already in this list
                             "from_count": sum(1 for b in ai if b["id"] >= a["id"] and b["undo_pending"])
                             if a["undo_pending"] else 0,
                             "undo_from_url": f"/changes/ai/{a['id']}/undo-from"})
                if a["kind"] in BATCH_KINDS and a.get("children"):  # "this and everything after" starts at its first save
                    first = min(a["children"])
                    rows[-1].update(undo_label="Undo this batch", undo_from_url=f"/changes/ai/{first}/undo-from",
                                    from_count=sum(1 for b in ai if b["id"] >= first and b["undo_pending"]))
        if who in ("", "app"):  # a Keep or Pass on Review (a kept change is also an AI row, with its Undo)
            for r in review.decided(store, since, limit):
                name, href = (r["candidate_name"], f"/candidates/{r['candidate_id']}#timeline") if r["candidate_id"] \
                    else (r["job_title"] or "AI change", f"/jobs/{r['job_id']}" if r["job_id"] else "/review")
                result = r.get("result") or ""
                verb = "Passed" if r["status"] == "passed" and not result.startswith("Couldn't") else "Kept"
                text = f"{verb} on Review: {r['summary']}" + (f". {result}" if result.startswith("Couldn't") else "")
                rows.append({"at": r["decided_at"], "who": "app", "name": name, "href": href, "text": text,
                             "undoable": False, "undone": False,
                             "hint": "Its change is listed as your AI app's, with Undo." if verb == "Kept" and
                             not result.startswith("Couldn't") else None})
        if who in ("", "import"):  # each import is one row, with Undo while its backup can still put it back
            rows.extend(import_change_rows(since)[:limit])
        if who in ("", "app"):  # a web close-out: one row for the whole batch, with its own undo
            for b in actions.close_out_batches(store, since)[:limit]:
                rows.append({"at": b["at"], "who": "app", "name": b["job_title"], "href": f"/jobs/{b['job_id']}",
                             "text": b["text"], "undoable": b["undoable"], "undone": not b["undoable"],
                             "undo_url": f"/changes/close-out/{b['id']}/undo", "undo_label": "Undo this close-out"})
        if who in ("", "app"):  # a bulk stage move from the job table: one row, one undo
            for b in bulkmove.batches(store, since)[:limit]:
                rows.append({"at": b["at"], "who": "app", "name": b["job_title"], "href": f"/jobs/{b['job_id']}?view=table",
                             "text": b["text"], "undoable": b["undoable"], "undone": not b["undoable"],
                             "undo_url": f"/changes/bulk-move/{b['id']}/undo", "undo_label": "Undo this move"})
        if who in ("", "app"):  # a Keep or Keep all on a Shortlist: one row each, with its own undo
            by_card = {r["target_id"] for r in store._rows("SELECT target_id FROM ai_actions WHERE kind = 'card_keep'")}
            for b in shortlist.keep_batches(store, since)[:limit]:
                if b["id"] in by_card:  # pressed on the card in Claude: listed as your AI app's, with Undo
                    continue
                rows.append({"at": b["at"], "who": "app", "name": b["job_title"], "href": f"/jobs/{b['job_id']}/shortlist",
                             "text": b["text"], "undoable": b["undoable"], "undone": not b["undoable"],
                             "note": b.get("note"), "undo_url": f"/changes/shortlist-keep/{b['id']}/undo",
                             "undo_label": "Undo this keep",
                             "confirm": "Undo this keep? They go back on the Shortlist and out of the job. People it "
                                        "saved are taken out again if nobody worked on them since; a backup is "
                                        "saved first."})
        if who in ("", "app"):  # a decision recorded in the Decide view: one row, with its own undo
            for b in decide.decision_batches(store, since)[:limit]:
                rows.append({"at": b["at"], "who": "app", "name": b["job_title"], "href": f"/jobs/{b['job_id']}/decide",
                             "text": b["text"], "undoable": b["undoable"], "undone": not b["undoable"],
                             "undo_url": f"/changes/decision/{b['id']}/undo", "undo_label": "Undo this decision",
                             "confirm": "Undo this decision? Everyone goes back to the stage they were in, and the "
                                        "interviews it cancelled are put back."})
        if who in ("", "app"):  # skill names treated as one, split, or answered "not the same"
            for e in store.skill_alias_log(since, limit):
                ns = e["names"]
                text = (f"Treated {_and(ns)} as {e['kept']}" if e["kind"] == "merge" else
                        f"Split {_and(ns)} from {e['kept']}" if e["kind"] == "split" else
                        f"Said {_and(ns)} are not the same skill")
                rows.append({"at": e["at"], "who": "app", "name": "Skill names", "href": "/settings/tags#skill-names",
                             "text": text, "undoable": not e["undone_at"], "undone": bool(e["undone_at"]),
                             "undo_url": f"/changes/skill-names/{e['id']}/undo",
                             "undo_label": "Suggest again" if e["kind"] == "reject" else "Undo"})
        if who in ("", "app"):  # what a stage counts as, changed in the app
            for c in actions.stage_outcome_changes(store, since)[:limit]:
                rows.append({"at": c["at"], "who": "app", "name": c["job_title"], "href": f"/jobs/{c['job_id']}/edit#stages",
                             "text": c["text"], "undoable": c["undoable"], "undone": not c["undoable"],
                             "undo_url": f"/changes/stage-outcome/{c['id']}/undo"})
        rows = tuck_import_rows(rows)
        rows.sort(key=lambda r: r["at"], reverse=True)  # stable, so each list keeps its own newest-first order
        return rows[:limit]

    def _and(names: list[str]) -> str:
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

    def import_change_rows(since: str | None) -> list[dict[str, Any]]:
        out = []
        for e in backups.import_log(store):
            if since and e["at"] < since:
                continue
            name = e.get("backup") or ""
            state = backups.import_undo_state(store, name) if name else "none"
            hint = None
            if state == "changed":
                hint = ("Something changed since, so it can't be undone here. Its backup is under Automatic backups "
                        "in Settings.")
            elif state == "gone" and backups.backup_file(name):
                hint = "Its backup is under Automatic backups in Settings."
            out.append({"at": e["at"], "who": "import", "name": "CSV import", "href": "/settings#backups",
                        "text": backups.import_text(e), "undoable": state == "ok", "undone": False, "hint": hint,
                        "undo_url": f"/changes/import/{name}/undo", "undo_label": "Undo this import",
                        "span": (e.get("started") or e["at"], e["at"]),
                        "confirm": "Undo this import? Your data goes back to how it was just before it. A copy with "
                                   "the import in it is backed up first."})
        return out

    def since_iso(since: str) -> str | None:
        """A start time from the Changes form: 1, 7 or 30 (days back), epoch seconds, or ISO with a zone
        (a '+' that a hand-built form turned into a space still works)."""
        since = (since or "").strip()
        if since in CHANGE_SINCE:
            return (datetime.now(timezone.utc) - timedelta(days=int(since))).replace(microsecond=0).isoformat()
        try:
            if since.isdigit():
                dt = datetime.fromtimestamp(int(since), timezone.utc)
            else:
                dt = to_dt(re.sub(r" (\d{2}:?\d{2})$", r"+\1", since)) if since else None
        except (ValueError, OverflowError, OSError):
            return None
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat() if dt else None

    @app.get("/changes", response_class=HTMLResponse)
    def changes_page(request: Request, who: str = "", since: str = ""):
        who = who if who in CHANGE_WHO else ""
        since = since if since in CHANGE_SINCE else ""
        start = since_iso(since)
        rows = change_rows(who, start)
        ai_since = start or since_iso("1")
        ai_pending = sum(1 for a in store.ai_actions(ai_since, limit=1_000_000)
                         if a["undo_pending"] and not a.get("confirmed_at"))
        ai_waiting = store._row("SELECT count(*) AS n FROM ai_review WHERE status = 'pending' AND created_at >= ?",
                                (ai_since,))["n"]
        return page(request, "changes.html", rows=rows, who=who, since=since, who_options=CHANGE_WHO,
                    ai_waiting=ai_waiting, ai_sessions=sessions.listing(store) if who in ("", "ai") else [],
                    since_options=CHANGE_SINCE, ai_since=ai_since, ai_pending=ai_pending, limit=CHANGES_SHOWN,
                    undo_last=last_undo_ai(), ai_allowance=ai_caps.allowance(store),
                    ai_since_epoch=int(to_dt(ai_since).timestamp()), undo_windows=UNDO_WINDOWS,
                    undo_window={"1": "24", "7": "168", "30": "720"}.get(since, "24"))

    @app.post("/changes/{timeline_id}/undo")
    def undo_from_changes(request: Request, timeline_id: int):
        try:
            cand = store.undo_change(timeline_id, by="app")
        except NotFound:
            return back(request, "/changes", error="That change is gone. Reload the page.")
        except ValueError as exc:
            return back(request, "/changes", error=str(exc))
        notice = f"Undid the change to {cand['name']}'s {_labels(cand['_restored'])}."
        if cand["_skipped"]:
            notice += " Couldn't put back the " + " or the ".join(cand["_skipped"]) + "."
        return back(request, "/changes", notice=notice)

    def ai_backup():
        """Undoing a person or job the AI added deletes it, so back up first, once per request, as Delete does."""
        done: list[Path] = []

        def run() -> None:
            if not done:
                done.append(importers.backup_before_import(store, reason="delete"))
        return run

    def undo_ai_batch(request: Request, todo: list[dict[str, Any]], none_left: str, waiting_since: str | None = None,
                      include_kept: bool = False):
        """Undo these AI changes, newest first, skipping ones already undone, and say what happened. With
        waiting_since, what the AI app left waiting on Review since then is passed too. Changes the recruiter
        kept (on Review, or with Yes on Today) stay unless include_kept."""
        undone, skipped = [], []
        kept = [a for a in todo if a.get("confirmed_at") and a["undo_pending"]]
        if not include_kept:
            todo = [a for a in todo if not a.get("confirmed_at")]
        queued = (store._row("SELECT count(*) AS n FROM ai_review WHERE status = 'pending' AND created_at >= ?",
                             (waiting_since,))["n"] if waiting_since else 0)
        saved = None
        if any(a["undo_pending"] for a in todo) or queued:  # always keep a copy from just before
            try:
                saved = importers.backup_before_import(store, reason="undo-ai")
            except ValueError as exc:
                return back(request, "/changes", error=str(exc))
        backup = lambda: None  # noqa: E731 (that copy also covers people and jobs it takes out)
        passed = review.pass_since(store, waiting_since) if queued else 0
        for a in sorted(todo, key=lambda a: a["id"], reverse=True):  # newest first, so older values come back last
            if a["undone_at"] or a.get("record") or a["kind"] in BATCH_KINDS:  # a batch's saves are undone one by one
                continue
            try:
                undone.append(store.undo_ai_action(a["id"], by="app", before_delete=backup))
            except NotFound:
                continue  # went with a person or job taken out just before
            except ValueError as exc:
                skipped.append(f"{a['summary']} ({str(exc).rstrip('.')})")
        if not undone and not skipped and not passed:
            return back(request, "/changes", notice=none_left)
        notice = f"Undid {len(undone)} AI change{'' if len(undone) == 1 else 's'}" + (
            ": " + _listed(undone) if undone else "") + "."
        if passed:
            notice += f" Passed {passed} change{'' if passed == 1 else 's'} that waited on Review."
        if skipped:
            notice += f" Left {len(skipped)} as {'it is' if len(skipped) == 1 else 'they are'}: {_listed(skipped)}."
        if kept and not include_kept:
            notice += (f" Left {len(kept)} you kept on Review or on Today as {'it is' if len(kept) == 1 else 'they are'}.")
        if saved is not None:
            notice += " A backup from just before is under Automatic backups in Settings."
        remember_undo_ai(notice)
        return back(request, "/changes", notice=notice)

    def remember_undo_ai(notice: str) -> None:
        """Keep what an Undo all AI did, so Changes still says so if the one-time message didn't arrive."""
        at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        with store._write():
            store._conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE"
                                " SET value = excluded.value", (UNDO_AI_LAST, json.dumps({"at": at, "notice": notice})))

    def last_undo_ai() -> dict[str, str] | None:
        """The last Undo all AI, from the last 24 hours ({"at", "notice"}), or None."""
        try:
            last = json.loads(store.setting(UNDO_AI_LAST) or "null")
            fresh = isinstance(last, dict) and to_dt(last.get("at")) > datetime.now(timezone.utc) - timedelta(days=1)
        except (TypeError, ValueError):
            return None
        return {"at": str(last["at"]), "notice": str(last.get("notice") or "")} if fresh else None

    @app.post("/changes/stage-outcome/{change_id}/undo")
    def undo_stage_outcome(request: Request, change_id: int):
        try:
            notice = actions.undo_stage_outcome(store, change_id)
        except NotFound:
            return back(request, "/changes", error="That change is gone. Reload the page.")
        except ValueError as exc:
            return back(request, "/changes", error=str(exc))
        return back(request, "/changes", notice=notice)

    @app.post("/changes/close-out/{batch_id}/undo")
    def undo_close_out(request: Request, batch_id: int):
        try:
            notice = actions.undo_close_out(store, batch_id, by="app")
        except NotFound:
            return back(request, "/changes", error="That close-out is gone. Reload the page.")
        except ValueError as exc:
            return back(request, "/changes", error=str(exc))
        return back(request, "/changes", notice=notice)

    @app.post("/changes/shortlist-keep/{batch_id}/undo")
    def undo_shortlist_keep(request: Request, batch_id: int):
        try:
            notice = shortlist.undo_keep(store, batch_id, before_delete=ai_backup())
        except NotFound:
            return back(request, "/changes", error="That keep is gone. Reload the page.")
        except ValueError as exc:
            return back(request, "/changes", error=f"Couldn't undo that. {exc}")
        return back(request, "/changes", notice=notice)

    @app.post("/changes/ai/{action_id}/undo")
    def undo_ai_action(request: Request, action_id: int):
        try:
            what = store.undo_ai_action(action_id, before_delete=ai_backup())
        except NotFound:
            return back(request, "/changes", error="That change is gone. Reload the page.")
        except ValueError as exc:
            return back(request, "/changes", error=f"Couldn't undo that. {exc}")
        return back(request, "/changes", notice=f"Undid: {what}.")

    @app.post("/changes/ai/{action_id}/undo-from")
    def undo_ai_from(request: Request, action_id: int):
        """Undo this AI change and every AI change made after it."""
        try:
            store.ai_action(action_id)
        except NotFound:
            return back(request, "/changes", error="That change is gone. Reload the page.")
        todo = [a for a in store.ai_actions(limit=1_000_000) if a["id"] >= action_id]
        return undo_ai_batch(request, todo, "Those AI changes were already undone.",
                             waiting_since=store.ai_action(action_id)["at"])

    @app.post("/changes/undo-ai")
    async def undo_ai_since(request: Request):
        form = await request.form()
        window = str(form.get("window") or "")
        if window in UNDO_WINDOWS:  # the window picked next to the button
            start = (datetime.now(timezone.utc) - timedelta(hours=int(window))).replace(microsecond=0).isoformat()
        else:
            start = since_iso(str(form.get("since") or ""))
        if not start:
            return back(request, "/changes", error="Couldn't tell which changes to undo. Reload the page and try again.")
        return undo_ai_batch(request, store.ai_actions(start, limit=1_000_000),
                             "There were no AI changes to undo in that time.", waiting_since=start,
                             include_kept=form.get("include_kept") == "1")

    @app.post("/changes/session/roll-back")
    async def roll_back_session(request: Request):
        """App window only (the AI app has no tool for it): undo one AI session's writes and pass what it left
        waiting on Review."""
        form = await request.form()
        sid = str(form.get("session") or "")
        try:
            res = sessions.roll_back(store, sid)
        except NotFound as exc:
            return back(request, "/changes", error=str(exc))
        except ValueError as exc:  # the backup failed, so nothing changed
            return back(request, "/changes", error=str(exc))
        notice = sessions.notice(res, _listed)
        remember_undo_ai(notice)
        return back(request, "/changes", notice=notice)

    @app.post("/jobs/{job_id}/ai-email/{action_id}/keep")
    def keep_ai_email(request: Request, job_id: int, action_id: int):
        """Keep on "Set by your AI app" next to a job's hiring manager email: it stays, and nothing asks again."""
        try:
            review.keep_email(store, action_id)
        except NotFound as exc:
            return back(request, f"/jobs/{job_id}", error=str(exc))
        except ValueError as exc:
            return back(request, f"/jobs/{job_id}", error=str(exc))
        return back(request, f"/jobs/{job_id}", notice="Kept the hiring manager email.")

    @app.post("/changes/ai/{action_id}/confirm")
    def confirm_ai_action(request: Request, action_id: int):
        """Yes on Today's "Your AI app marked X hired. Right?" (or a job it closed): it stays, and Today stops asking."""
        try:
            a = store.confirm_ai_action(action_id)
        except NotFound:
            return back(request, "/", error="That change is gone. Reload the page.")
        except ValueError as exc:
            return back(request, "/", error=str(exc))
        return back(request, "/", notice=f"Kept: {a['summary']}.")

    # ---------------------------------------------------------- AI review queue
    @app.get("/review", response_class=HTMLResponse)
    def review_page(request: Request):
        return page(request, "review.html", groups=review.sessions(store), cautious=review.cautious(store),
                    kinds=review.KINDS)

    def _review_done(request: Request, res: dict[str, list[str]], kept: bool, none: str):
        done, left = res["done"], res["left"]
        if not done and not left:
            return back(request, "/review", notice=none)
        verb = "Kept" if kept else "Passed"
        notice = f"{verb} {len(done)} change{'' if len(done) == 1 else 's'}" + (": " + _listed(done) if done else "") + "."
        if left:
            notice += f" Left {len(left)}: {_listed(left)}."
        return back(request, "/review", notice=notice)

    @app.post("/review/{review_id}/keep")
    def review_keep(request: Request, review_id: int):
        try:
            what = review.keep(store, review_id)
        except NotFound as exc:
            return back(request, "/review", error=str(exc))
        except ValueError as exc:
            return back(request, "/review", error=str(exc))
        return back(request, "/review", notice=f"Kept: {what}. You can still undo it on Changes.")

    @app.post("/review/{review_id}/pass")
    def review_pass(request: Request, review_id: int):
        try:
            what = review.pass_(store, review_id)
        except NotFound as exc:
            return back(request, "/review", error=str(exc))
        except ValueError as exc:
            return back(request, "/review", error=str(exc))
        return back(request, "/review", notice=f"Passed: {what}. Nothing was changed.")

    @app.post("/review/{op}-session")
    async def review_session(request: Request, op: str):
        """Keep all or Pass all of one AI session's waiting changes."""
        if op not in ("keep", "pass"):
            raise HTTPException(404)
        form = await request.form()
        session = str(form.get("session") or "")
        ids = [r["id"] for r in review.pending(store, session=session)] if session else \
            [r["id"] for r in review.pending(store) if not r.get("session")]
        if op == "keep" and ids:  # many changes at once: keep a copy from just before
            try:
                importers.backup_before_import(store, reason="keep-all")
            except ValueError as exc:
                return back(request, "/review", error=str(exc))
        return _review_done(request, review.decide_many(store, ids, op == "keep"), op == "keep",
                            "Nothing from that session waits for review.")

    @app.post("/settings/cautious")
    async def set_cautious(request: Request):
        form = await request.form()
        on = form.get("ai_cautious") == "1"
        review.set_cautious(store, on)
        review.set_options(store, **{k: form.get(k) == "1" for k in review.OPTIONS})
        msg = ("Cautious mode is on. Your AI app's overwrites, moves into Hired or out, job, client and interview "
               "changes, and notes now wait on Review." if on else "Cautious mode is off. Your AI app's changes apply straight away again.")
        if on:
            msg += review.extra_holds_text(store)
        return RedirectResponse("/settings?" + urlencode({"notice": msg}) + "#cautious", status_code=303)

    @app.post("/settings/ai-apps")
    async def set_ai_apps(request: Request):
        """How far each AI app that has connected is trusted, and what a new one starts as."""
        form = await request.form()
        trust.set_new_apps(store, "suggest" if form.get("new_apps") == "suggest" else "trusted")
        if form.get("hired_shown"):  # the switch sits in both forms: ticked or not
            store.set_settings(**{review.TRUSTED_HIRED: "1" if form.get(review.TRUSTED_HIRED) == "1" else "0"})
        changed = 0
        for a in trust.apps(store):
            level = str(form.get(f"trust_{a['id']}") or "")
            if level in trust.LEVELS and level != a["trust"]:
                trust.set_trust(store, a["id"], level)
                changed += 1
        msg = ("Saved. " + (f"{changed} AI app{'' if changed == 1 else 's'} changed. " if changed else "")
               + ("New AI apps start at Suggest only." if trust.new_apps_level(store) == "suggest"
                  else "New AI apps start as Trusted.")
               + (" Trusted AI apps can mark people Hired and close jobs." if store.setting(review.TRUSTED_HIRED) == "1"
                  else " Hired and closing a job wait on Review."))
        return RedirectResponse("/settings?" + urlencode({"notice": msg}) + "#ai-apps", status_code=303)

    # ---------------------------------------------------------- skill names that mean the same skill
    def _skill_next(raw: str, fallback: str) -> str:
        """Where to go back to after a skill-name change: a Candidates or Settings page of this server, else Settings."""
        nxt = str(raw or "")
        return nxt if re.match(r"^/(candidates|settings|settings/tags)(\?|#|$)", nxt) and not nxt.startswith("//") and "\\" not in nxt else fallback

    def _skill_back(msg: str, nxt: str = "/settings/tags#skill-names", error: bool = False) -> RedirectResponse:
        """Back to Settings: the message goes in its own heading inside Skill names, which takes focus on load."""
        key = "flash_error" if error else "skill_notice"
        # the #fragment names the message itself: a fragment that names the whole section would make the browser drop focus
        return RedirectResponse("/settings/tags?" + urlencode({key: msg}) + "#skill-result", status_code=303)

    # ---------------------------------------------------------- private tags (never leave this computer)
    def _private_back(msg: str, tag: str = "", error: bool = False) -> RedirectResponse:
        """Back to Settings: the message sits in its own status line inside Private tags, with Undo when a tag moved."""
        params = {"flash_error": msg} if error else {"private_notice": msg}
        if tag and not error:
            params["private_undo"] = tag
        return RedirectResponse("/settings/tags?" + urlencode(params) + "#private-result", status_code=303)

    @app.post("/settings/private-tags/make")
    async def private_tags_make(request: Request):
        """'Make private': move one tag out of everyone's Skills into their Private tags, and remember the name."""
        form = await request.form()
        try:
            r = store.make_tag_private(str(form.get("tag") or ""))
        except ValueError as exc:
            return _private_back(str(exc), error=True)
        n = r["changed"]
        return _private_back(f"Made {r['tag']} private. {n} {'person' if n == 1 else 'people'} changed. It is no longer "
                             "in their Skills, and new saves of it go to Private tags too.", r["tag"])

    @app.post("/settings/private-tags/undo")
    async def private_tags_undo(request: Request):
        """'Make a skill again' (and Undo after Make private): move it back for everyone and drop it from the list."""
        form = await request.form()
        try:
            r = store.make_tag_skill(str(form.get("tag") or ""))
        except ValueError as exc:
            return _private_back(str(exc), error=True)
        n = r["changed"]
        return _private_back(f"{r['tag']} is a skill again. {n} {'person' if n == 1 else 'people'} changed.")

    @app.post("/candidates/{candidate_id}/private-tags")
    async def candidate_private_tag(request: Request, candidate_id: int):
        """'Make private' on one person's skill: moves it for this person only."""
        cand_or_404(candidate_id)
        form = await request.form()
        tag = str(form.get("tag") or "")
        try:
            store.make_private_for(candidate_id, tag, private=str(form.get("to") or "private") != "skill")
        except ValueError as exc:
            return back(request, default=f"/candidates/{candidate_id}?edit=1", error=str(exc))
        word = "skill" if str(form.get("to") or "") == "skill" else "private tag"
        return back(request, default=f"/candidates/{candidate_id}?edit=1", notice=f"{tag} is now one of their {word}s.")

    @app.post("/settings/skill-names/merge")
    async def skill_names_merge(request: Request):
        """'Treat as one': alias and kept are two skill names; saved skills on profiles are not changed. From
        Settings: a group of names (names, with the one to keep), a pair (a, b) or two names typed (alias, kept)."""
        form = await request.form()
        alias, kept = " ".join(str(form.get("alias") or "").split()), " ".join(str(form.get("kept") or "").split())
        names = [" ".join(str(n).split()) for n in form.getlist("names") if str(n).strip()]
        if form.get("a") and form.get("b"):  # Settings: the two names and the one to keep
            a, b = str(form.get("a")), str(form.get("b"))
            kept = kept if kept in (a, b) else a
            alias = b if kept == a else a
        nxt = _skill_next(str(form.get("next") or ""), "/settings/tags#skill-names")
        if len(names) >= 2:  # a group of look-alikes: every other spelling counts as the one to keep
            kept = kept if kept in names else names[0]
            others = [n for n in names if n != kept]
        else:
            others = [alias]
        done: list[str] = []
        try:
            for o in others:
                store.add_skill_alias(o, kept)
                done.append(o)
        except ValueError as exc:
            if not done:
                return _skill_back(str(exc), error=True)
        if nxt.startswith("/candidates"):
            return RedirectResponse(nxt.split("#")[0] + "#hlmerged", status_code=303)
        who = (", ".join(done[:-1]) + " and " + done[-1]) if len(done) > 1 else (done[0] if done else alias)
        return _skill_back(f"Now {who} count{'s' if len(done) == 1 else ''} as {kept}. Nobody's saved skills changed. Split undoes it.")

    @app.post("/settings/skill-names/reject")
    async def skill_names_reject(request: Request):
        """'Not the same': remembered, never suggested again (until Suggest again)."""
        form = await request.form()
        names = [" ".join(str(n).split()) for n in form.getlist("names") if str(n).strip()]
        alias = str(form.get("alias") or form.get("a") or "")
        kept = str((form.get("kept") if form.get("alias") else form.get("b")) or "")
        nxt = _skill_next(str(form.get("next") or ""), "/settings/tags#skill-names")
        if len(names) >= 2:
            for i, x in enumerate(names):
                for y in names[i + 1:]:
                    store.reject_skill_pair(x, y)
            alias, kept = ", ".join(names[:-1]), names[-1]
        else:
            store.reject_skill_pair(alias, kept)
        if nxt.startswith("/candidates"):
            return RedirectResponse(nxt.split("#")[0] + "#hlrejected", status_code=303)
        return _skill_back(f"Okay. We won't suggest {alias} and {kept} as the same skill again. They are under Hidden suggestions if you change your mind.")

    @app.post("/settings/skill-names/unreject")
    async def skill_names_unreject(request: Request):
        """'Suggest again': take a pair off the Hidden suggestions list."""
        form = await request.form()
        a, b = str(form.get("a") or ""), str(form.get("b") or "")
        n = store.unreject_skill_pair(a, b)
        return _skill_back(f"Okay. {a} and {b} can be suggested as the same skill again." if n else f"{a} and {b} were not hidden.")

    @app.post("/settings/skill-names/split")
    async def skill_names_split(request: Request):
        """Split: undo a 'Treat as one' (one name, or the whole group when it is the kept name)."""
        form = await request.form()
        name = str(form.get("name") or "")
        n = store.split_skill_alias(name)
        return _skill_back(f"Split {name}: the names count as separate skills again." if n else f"{name} was not treated as another skill.")

    @app.post("/changes/skill-names/{log_id}/undo")
    def undo_skill_names(request: Request, log_id: int):
        try:
            notice = store.undo_skill_log(log_id)
        except NotFound:
            return back(request, "/changes", error="That change is gone. Reload the page.")
        except ValueError as exc:
            return back(request, "/changes", error=str(exc))
        return back(request, "/changes", notice=notice)

    @app.post("/settings/time-zone")
    async def set_time_zone(request: Request):
        """The recruiter's own time zone, for when it isn't this computer's (blank: this computer's)."""
        form = await request.form()
        home = str(form.get("next") or "") == "/"  # the banner on Today: back there
        try:
            # the banner's one-click button sends use_zone (this browser's zone); the box sends time_zone
            name = reports.save_user_zone(store, str(form.get("use_zone") or form.get("time_zone") or ""))
        except ValueError as exc:
            if home:
                return back(request, "/", error=str(exc))
            return RedirectResponse("/settings?" + urlencode({"flash_error": str(exc)}) + "#time-zone", status_code=303)
        msg = f"Times now show in {name}." if name else "Times now show in this computer's time zone."
        if home:
            return RedirectResponse("/?" + urlencode({"notice": msg}), status_code=303)
        return RedirectResponse("/settings?" + urlencode({"notice": msg}) + "#time-zone", status_code=303)

    # ---------------------------------------------------------- settings etc
    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, saved: bool = False):
        return render_settings(request, saved=saved)

    @app.get("/settings/tags", response_class=HTMLResponse)
    def settings_tags_page(request: Request):
        """Private tags and skill names that mean the same skill: rare setup, one click from Settings."""
        q = request.query_params
        pg = q.get("private_page", "1")
        return page(request, "settings_tags.html", skill_rows=store.skill_lookalike_groups(30),
                    skill_groups=store.skill_alias_groups(), skill_hidden=store.hidden_skill_pairs(),
                    private=private_tags.settings_view(store, q.get("private_q", ""), limits.bounded_int(pg, 1, 1, limits.MAX_PAGE) if pg.isdigit() else 1))

    def render_settings(request: Request, saved: bool = False, s: dict[str, str] | None = None,
                        errors: dict[str, str] | None = None, status_code: int = 200) -> HTMLResponse:
        people, jobs = sample_ids(store)
        return page(request, "settings.html", status_code=status_code, s=s or store.settings(), flags=actions.FLAGS,
                    thresholds=actions.THRESHOLDS, saved=saved, errors=errors or {},
                    chase_import=chase.from_import_day(store), sample_people=len(people),
                    sample_jobs=len(jobs), candidate_count=store.count_candidates(), data_folder=str(data_dir().resolve()), db_file=str(db_path().resolve()),
                    backup_count=len(_backup_files()), backup_folder=str(backups_dir().resolve()),
                    backup_list=backups.list_backups(), typesense=env_status(), ai_apps=trust.apps(store),
                    new_apps_level=trust.new_apps_level(store), trust_levels=trust.LABELS, trust_explain=trust.EXPLAIN,
                    skill_rows=store.skill_lookalike_groups(30), skill_groups=store.skill_alias_groups(),
                    skill_hidden=store.hidden_skill_pairs(),
                    private=private_tags.settings_view(store, request.query_params.get("private_q", ""),
                                                       int(request.query_params.get("private_page", "1") or 1)
                                                       if request.query_params.get("private_page", "1").isdigit() else 1))

    def _backup_files() -> list[Path]:
        return [f for f in backups_dir().iterdir() if f.is_file() and f.name.endswith(".db")]

    def restore_backup(name: str) -> tuple[dict[str, Any], Path, int]:
        """Restore a backup (a fresh one is taken first), then let Typesense catch up if it's in use."""
        r = backups.restore(store, name)
        if search.index is not None:
            try:
                search.index.rebuild(store)
            except Exception as exc:  # built-in search already has the restored data
                log.warning("Typesense rebuild after a restore failed: %s", exc)
        return r["restored"], r["saved"], r.get("private_kept", 0)

    @app.post("/settings/backups/restore")
    async def restore_from_settings(request: Request):
        """App window only (the AI has no restore tool). Saves the data as it is now, then swaps the backup in."""
        form = await request.form()
        try:
            info, saved, kept = restore_backup(str(form.get("name") or ""))
        except ValueError as exc:
            return RedirectResponse("/settings?" + urlencode({"flash_error": str(exc)}) + "#backups", status_code=303)
        people, jobs = info["people"], info["jobs"]
        msg = (f"Restored the backup from {_local(info['when'])} ({info['why'].lower()}): {people} "
               f"{'person' if people == 1 else 'people'} and {jobs} job{'' if jobs == 1 else 's'}. Your data from "
               f"just before was saved first as {saved.name}, at the top of the list below, so you can go back to it. "
               "Your Cautious mode and AI app settings stayed as they are now.")
        if kept:
            msg += f" {kept} {'label' if kept == 1 else 'labels'} kept in Private tags."
        return RedirectResponse("/settings?" + urlencode({"notice": msg}) + "#backups", status_code=303)

    @app.post("/settings/backups/delete")
    def delete_backups(request: Request):
        """App window only: remove the automatic backups (copies taken before imports, deletes and merges)."""
        removed = 0
        for f in _backup_files():
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
        store.checkpoint()
        left = len(_backup_files())
        msg = (f"Deleted {removed} backup{'' if removed == 1 else 's'}." if removed else "There were no backups to delete.")
        if left:
            msg += f" {left} couldn't be deleted. Close other apps using them and try again."
        return RedirectResponse("/settings?" + urlencode({"notice": msg}), status_code=303)

    @app.post("/settings", response_class=HTMLResponse)
    async def save_settings(request: Request):
        form = await request.form()
        values: dict[str, str] = {}
        errors: dict[str, str] = {}
        whole = bool(form.get("flags_shown"))  # the Settings page sends its Today boxes, ticked or not
        for key, _, _ in actions.FLAGS:  # anyone else changes only the boxes they send
            if whole or key in form:
                values[key] = "1" if str(form.get(key) or "") not in ("", "0", "false", "off") else "0"
        for key, _ in actions.THRESHOLDS:
            raw = str(form.get(key) or "").strip()
            if not raw:
                continue  # left blank: keep what was there
            if raw.isdigit() and 0 < int(raw) < 10000:
                values[key] = str(int(raw))
            else:
                values[key] = raw
                errors[key] = "Use a whole number from 1 to 9999."
        if form.get("pipeline_view") in ("board", "table"):
            values["pipeline_view"] = str(form.get("pipeline_view"))
        if whole or site_guard.SETTING in form:  # the switch: ticked or not on the Settings page
            values[site_guard.SETTING] = ("1" if str(form.get(site_guard.SETTING) or "") not in ("", "0", "false", "off")
                                          else "0")
        if str(form.get("theme") or "") in {t[0] for t in THEMES}:  # anything else is ignored
            values["theme"] = str(form.get("theme"))
        if errors:
            return render_settings(request, s={**store.settings(), **values}, errors=errors, status_code=400)
        if form.get("hiring_for") in ("own", "clients"):
            actions.set_inhouse(store, form.get("hiring_for") == "own")
        store.set_settings(**values)
        if whole:  # the Settings page sends this box ticked or not
            chase.set_from_import_day(store, str(form.get("chase_from_import") or "") not in ("", "0", "false", "off"))
        return RedirectResponse("/settings?saved=1", status_code=303)

    @app.get("/recipes", response_class=HTMLResponse)
    def recipes_page(request: Request):
        guard = site_guard.enabled(store)
        items = [(r, recipes.render(r.key, guard=guard)) for r in recipes.RECIPES]
        return page(request, "recipes.html", items=items, jobs=store.list_jobs("open"),
                    job_prompts={j["id"]: recipes.source_for_job(j, guard=guard) for j in store.list_jobs("open")})

    @app.get("/privacy", response_class=HTMLResponse)
    def privacy(request: Request):
        ts = env_status()
        remote = None
        if ts and not ts["refused"] and ts["has_key"]:  # candidates leave this computer when the index is elsewhere
            from .typesense_index import _loopback
            host = (urlsplit(os.environ.get("TYPESENSE_URL", "").strip()).hostname or "").lower()
            remote = host if host and not _loopback(host) else None
        return page(request, "privacy.html", data_folder=str(data_dir().resolve()), typesense=ts,
                    folder_private=paths.data_dir_private(), search_remote=remote,
                    backup_folder=str(backups_dir().resolve()), backup_days=importers.BACKUP_MAX_DAYS)

    @app.get("/report", response_class=HTMLResponse)
    def report_page(request: Request, where: str = ""):
        return page(request, "report.html", link=None, where=where, env_line=recipes.environment_line())

    @app.post("/report", response_class=HTMLResponse)
    async def report_build(request: Request):
        form = await request.form()
        summary = str(form.get("summary") or "").strip()
        if not summary:
            return page(request, "report.html", link=None, error="Say in a few words what went wrong.",
                        env_line=recipes.environment_line(), where=str(form.get("where") or ""))
        details, where = str(form.get("details") or ""), str(form.get("where") or "app")
        private = recipes.report_private(store)
        report = recipes.issue_report(summary, details, where=where, private=private)
        return page(request, "report.html", link=report["url"], summary=summary, env_line=recipes.environment_line(),
                    where=str(form.get("where") or ""), preview_title=report["title"], preview_body=report["body"],
                    removed_line=recipes.removed_line(report["removed"]))

    # ----------------------------------------------------- AI app setup
    def fit_app(status: dict[str, Any] | None = None) -> str:
        """The AI app this computer has, for the tour's app menu."""
        status = status or integrations.claude_status()
        return ("claude" if status["installed"] else "codex" if integrations.codex_config_path().parent.is_dir()
                else "lmstudio" if integrations.lmstudio_config_path().parent.is_dir() else "claude")

    @app.get("/connect", response_class=HTMLResponse)
    def connect_page(request: Request):
        status = integrations.claude_status()
        return page(
            request,
            "connect.html",
            claude=status,
            claude_on=status["connected"],
            claude_entry_json=json.dumps(status["entry"], indent=2) if status["entry"] else "",
            claude_quit=integrations.quit_instruction(),
            codex_on=integrations.codex_connected(),
            lmstudio_on=integrations.lmstudio_connected(),
            codex_installed=integrations.codex_config_path().parent.is_dir(),
            lmstudio_installed=integrations.lmstudio_config_path().parent.is_dir(),
            json_snippet=integrations.generic_json_snippet(),
            codex_snippet=integrations.codex_snippet(),
            stdio_command=integrations.mcp_launch_spec().command,
            stdio_args=" ".join(integrations.mcp_launch_spec().args),
            stdio_data_dir=integrations.mcp_launch_spec().env.get("TALENT_DATA_DIR", ""),
            claude_code_command=integrations.claude_code_command(),
            claude_code_shell=integrations.claude_code_shell(),
            skill_status=[skills.status(t) for t in skills.TARGETS],
            skill_names=skills.skill_names(),
            skills_source=str(skills.source_dir()),
            detected=skills.detected_targets(),
            skill_plan_missing=[{"target": t, "label": skills.TARGET_LABELS[t]} for t in skills.TARGETS
                                if not skills.detect(t)],
            skill_info=skills.skill_info(),
            plugin_commands=skills.CLAUDE_CODE_SLASH_COMMANDS,
            restarts=integrations.restart_supported(),
        )

    def _found_ctx() -> dict[str, Any]:
        """What the 'Claude Code: found. No skills yet.' list needs, so an install can refresh it in place."""
        return {"skill_status": [skills.status(t) for t in skills.TARGETS], "detected": skills.detected_targets()}

    @app.post("/connect/skills/add", response_class=HTMLResponse)
    def skills_add(request: Request):
        """The optional one click: the skills as files into Claude Code and Codex where they are found."""
        try:
            r = skills.add_everywhere()
        except Exception as exc:  # never a 500 or a traceback in the window
            integrations.log_failure(exc)
            return page(request, "_skills_add_result.html", error=integrations.friendly_error(exc))
        return page(request, "_skills_add_result.html", r=r, **_found_ctx())

    @app.post("/connect/skills/all/{action}", response_class=HTMLResponse)
    async def connect_skills_all(request: Request, action: str):
        """One preview and one confirm for every AI app found on this computer (or the ones named in 'targets')."""
        if action not in ("preview-install", "install"):
            raise HTTPException(404)
        form = await request.form()
        named = [t for t in str(form.get("targets") or "").split(",") if t in skills.TARGETS]
        try:
            if action == "preview-install":
                result = skills.plan_all(named or None)
            else:
                result = skills.install_all(named or skills.detected_targets())
        except Exception as exc:
            integrations.log_failure(exc)
            return page(request, "_skills_all_result.html", action="error", error=integrations.friendly_error(exc))
        return page(request, "_skills_all_result.html", action=action, result=result,
                    labels=skills.TARGET_LABELS, targets_csv=",".join(result["targets"]), **_found_ctx())

    @app.post("/connect/skills/{target}/{action}", response_class=HTMLResponse)
    def connect_skills(request: Request, target: str, action: str):
        """Add or remove the Talent Search skills. 'preview-*' only lists the files; nothing is written until
        the person presses the confirm button, which posts 'install' or 'remove'."""
        if target not in skills.TARGETS or action not in ("preview-install", "install", "preview-remove", "remove"):
            raise HTTPException(404)
        try:
            if action == "preview-install":
                result = skills.plan_install(target)
            elif action == "install":
                result = skills.install(target)
            elif action == "preview-remove":
                result = skills.plan_remove(target)
            else:
                result = skills.remove(target)
        except Exception as exc:  # never a 500 or a traceback in the window
            integrations.log_failure(exc)
            return page(request, "_skills_result.html", action="error", target=target,
                        error=integrations.friendly_error(exc))
        return page(request, "_skills_result.html", action=action, target=target, result=result, **_found_ctx())

    @app.post("/connect/claude/report", response_class=HTMLResponse)
    def connect_report(request: Request):
        """Everything we know about the Claude Desktop hookup, with a fresh test, as text to paste into a bug report."""
        try:
            try:
                private = recipes.report_private(store)
            except Exception:  # noqa: BLE001  the database's words must never stop the report
                private = None
            text = integrations.claude_report(private=private)
        except Exception as exc:
            integrations.log_failure(exc)
            text = "We couldn't put the report together: " + integrations.friendly_error(exc)
        return page(request, "_connect_report.html", report=text)

    @app.post("/connect/claude/restart")
    def connect_claude_restart(request: Request):
        """The restart toast: quit Claude Desktop and open it again so it loads Talent Search."""
        result = integrations.restart_claude()
        if result["ok"]:
            return back(request, notice=result["message"])
        return back(request, error=result["message"] or integrations.quit_instruction())

    @app.post("/connect/{target}", response_class=HTMLResponse)
    def connect(request: Request, target: str):
        fn = getattr(integrations, f"connect_{target}", None) if target in ("claude", "codex", "lmstudio") else None
        if fn is None:
            raise HTTPException(404)
        try:
            result = fn()
            check = None
            if result.get("ok") and target in ("claude", "lmstudio") and result.get("entry"):
                check = integrations.test_launch(result["entry"], timeout=45)
                check["line"] = integrations.result_line(check)
            restart = None
            if (target == "claude" and check and check["ok"] and result.get("installed", True)
                    and integrations.restart_supported()):
                restart = integrations.restart_claude()  # one click: quit Claude if open, open it again
        except Exception as exc:  # never a 500 or a traceback in the window
            integrations.log_failure(exc)
            return page(request, "_connect_result.html", ok=False, target=target, error=integrations.friendly_error(exc))
        return page(request, "_connect_result.html", ok=True, target=target, result=result, check=check,
                    restart=restart, quit_text=integrations.quit_instruction(), look_text=integrations.claude_where_to_look(),
                    healthy_line=(integrations.ALREADY_HEALTHY_LINE if result.get("already_connected")
                                  else integrations.HEALTHY_LINE),
                    restarts=integrations.restart_supported(), claude_running=bool(integrations.app_running("claude")))

    @app.post("/connect/{target}/test", response_class=HTMLResponse)
    def connect_test(request: Request, target: str):
        if target not in ("claude", "lmstudio", "codex"):
            raise HTTPException(404)
        try:
            entry = integrations.entry_for(target)
            check = None
            if entry is not None:
                check = integrations.test_launch(entry)
                check["line"] = integrations.result_line(check)
            problems = integrations.check_entry(entry) if entry else []
        except Exception as exc:
            integrations.log_failure(exc)
            return page(request, "_connect_result.html", ok=False, target=target, error=integrations.friendly_error(exc))
        return page(request, "_connect_test.html", target=target, entry=entry, check=check, problems=problems,
                    quit_text=integrations.quit_instruction(), look_text=integrations.claude_where_to_look(),
                    test_ok_line=integrations.TEST_OK_LINE, restarts=integrations.restart_supported())

    # ------------------------------------------------------------ JSON
    @app.get("/api/health")
    def health(request: Request, nonce: str = ""):
        """Open without the key so a second launch can find the running app. Says nothing about the data.
        With a nonce it also answers `proof` (paths.health_proof), so the launcher can tell this app from
        another program on the port before it sends a launch code. The proof is bound to the port this
        request really arrived on (the socket's, not a header), so a relay on another port can't use it."""
        out: dict[str, Any] = {"ok": True, "version": __version__}
        server = request.scope.get("server") or ()
        if nonce and len(nonce) <= 128 and len(server) == 2 and isinstance(server[1], int):
            out["proof"] = paths.health_proof(key, nonce, server[1])
        if request.state.unlocked:
            out.update(search=search.engine, candidates=store.count_candidates())
        return out

    @app.get("/api/candidates")
    def api_search(q: str = "", location: str | None = None, title: str | None = None, tag: str | None = None,
                   limit: int = 25, offset: int = 0):
        r = search.search(q, location=location, title=title, tag=tag, limit=max(1, min(limit, 200)),
                          offset=max(0, offset))
        return {"total": r.total, "engine": r.engine, "exact_total": r.exact_total, "suggestion": r.suggestion,
                "corrected": r.corrected,
                "results": [{**h.candidate, "snippet": plain_snippet(h.snippet), "closest": h.closest, "reason": h.reason}
                            for h in r.hits]}

    @app.post("/api/candidates", status_code=201)
    def api_create(body: CandidateIn):
        try:
            cand, created = store.upsert_candidate(**body.model_dump(exclude_none=True))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return JSONResponse({"created": created, "candidate": cand}, status_code=201 if created else 200)

    @app.get("/api/candidates/{candidate_id}")
    def api_get(candidate_id: int):
        try:
            return store.candidate_detail(candidate_id)
        except NotFound:
            raise HTTPException(404, "Candidate not found")

    @app.patch("/api/candidates/{candidate_id}")
    def api_update(candidate_id: int, body: CandidateIn):
        try:
            return store.update_candidate(candidate_id, **body.model_dump(exclude_unset=True))
        except NotFound:
            raise HTTPException(404, "Candidate not found")
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @app.get("/api/today")
    def api_today():
        return actions.action_items(store)

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": getattr(exc, "detail", "Not found")}, status_code=404)
        detail = getattr(exc, "detail", None)
        return page(request, "message.html", status_code=404, title="Not found",
                    message=detail if detail and detail != "Not Found" else "That page doesn't exist.")

    @app.exception_handler(OverflowError)
    async def number_too_big(request: Request, exc: OverflowError):
        """A number in the address too big for SQLite (an id or a count typed by hand): a plain 400, never a 500.
        The search routes clamp theirs first (limits.py); this catches any other."""
        log.info("A number too big to use on %s: %s", request.url.path, exc)
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "A number in the request is too big."}, status_code=400)
        return page(request, "message.html", status_code=400, title="That link isn't right",
                    message="A number in that address is too big. Go back and try again.")

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        """The API keeps FastAPI's 422 details. In the app window a bad id in the address is Not found."""
        if request.url.path.startswith("/api/"):
            return await request_validation_exception_handler(request, exc)
        if any((e.get("loc") or ("",))[0] == "path" for e in exc.errors()):
            return page(request, "message.html", status_code=404, title="Not found", message="That page doesn't exist.")
        return page(request, "message.html", status_code=400, title="That link isn't right",
                    message="Something in that address isn't right. Go back and try again.")

    for route in app.routes:  # HEAD works wherever GET does (link checkers, curl -I)
        if isinstance(route, APIRoute) and "GET" in route.methods and route.path != "/launch":  # HEAD never spends a code
            route.methods.add("HEAD")
    return app


def _hostname(host_header: str) -> str:
    """'127.0.0.1:8765' -> '127.0.0.1', '[::1]:8765' -> '[::1]', 'localhost' -> 'localhost'."""
    if host_header.startswith("["):
        return host_header.split("]", 1)[0] + "]"
    return host_header.rsplit(":", 1)[0] if host_header.count(":") == 1 else host_header


def ai_status_note(store: Store, job_id: int) -> str:
    """'Closed by your AI app on Nov 5' while the job still has the status the AI app gave it, else ''."""
    change = store.ai_status_change(job_id)
    if not change:
        return ""
    verb = {"closed": "Closed", "on_hold": "Put on hold", "open": "Reopened"}.get(change["status"], "Changed")
    return f"{verb} by your AI app on {_local(change['at'], '%b %-d')}"


def _listed(items: list[str], shown: int = 6) -> str:
    """'A; B; C and 4 more' for a notice that must stay one readable line."""
    head = "; ".join(items[:shown])
    return head + (f"; and {len(items) - shown} more" if len(items) > shown else "")


def _json_or_none(text: str | None) -> Any:
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


FILL_FIELDS = ("email", "phone", "current_company", "current_title", "location")  # same-name "Add them" fills these


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _split_emails(raw: Any) -> list[str]:
    """The Other emails box: one address per line (commas and semicolons work too)."""
    return [e for e in (x.strip() for x in re.split(r"[\n,;]+", str(raw or ""))) if e]


_EMAIL_OK = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>.]{2,}")
_NOTE_WORD = r"[A-Z][a-z]+(?:[-'][A-Z][a-z]+)?"
_NOTE_NAME = re.compile(rf"\b({_NOTE_WORD}(?:[ \t]+{_NOTE_WORD}){{1,2}})\b")
_NOTE_CUE = re.compile(r"(?:\bname\s*[:=-]|\bcandidate\s*[:=-]|\b(?:met|meet|met with|spoke with|spoke to|talked to|talked with|"
                       r"chatted with|call with|caught up with|heard from|referral:?|referred|intro(?:duced)? to|"
                       r"about|re:?|for)\b)[ \t]+", re.I)
_NOTE_SKIP = {"the", "this", "that", "these", "those", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
              "sunday", "january", "february", "march", "april", "may", "june", "july", "august", "september",
              "october", "november", "december", "senior", "junior", "staff", "principal", "lead", "head", "chief",
              "software", "data", "product", "machine", "full", "front", "back", "great", "good", "nice", "strong",
              "looks", "seems", "email", "phone", "call", "note", "notes", "linkedin", "github", "talent", "search",
              "san", "new", "los", "las", "hi", "hello", "dear", "thanks", "thank", "best", "regards", "please"}


def _name_in_note(text: str) -> str | None:
    """A person's name in a free-text note ("Spoke with Marcus Lee about the backend role"): the name after a cue
    like "name:", "met", "spoke with" or "about", else the first two or three capitalized words in a row. None when
    nothing reads like a name."""
    def ok(name: str) -> bool:
        words = name.split()
        return 2 <= len(words) <= 3 and words[0].lower() not in _NOTE_SKIP and importers._is_name(name)

    for m in _NOTE_CUE.finditer(text):
        n = _NOTE_NAME.match(text, m.end())
        if n and ok(n.group(1)):
            return " ".join(n.group(1).split())
    for line in text.splitlines()[:12]:
        for n in _NOTE_NAME.finditer(line):
            if ok(n.group(1)):
                return " ".join(n.group(1).split())
    return None


def _bad_email_fields(data: dict[str, Any], others: list[str]) -> dict[str, str]:
    """A typed email (or an Other emails line) that isn't an address: {field: message}. Blank is fine."""
    out: dict[str, str] = {}
    email = str(data.get("email") or "").strip()
    if email and not _EMAIL_OK.fullmatch(email):
        out["email"] = (f"{email[:60]!r} doesn't look like an email address. Use a name@company.com address, or "
                        "leave it blank.")
    wrong = [e for e in others if not _EMAIL_OK.fullmatch(e)]
    if wrong:
        out["other_emails"] = f"{wrong[0][:60]!r} doesn't look like an email address. Fix that line or delete it."
    return out


def _odd_email_line(sent: Any, saved: Any) -> str:
    """A notice (the save still goes through) when the email just saved isn't one plain address, so the page shows
    it as text and makes no mail link of it. "" otherwise."""
    sent = str(sent or "").strip()
    if not sent or str(saved or "").strip().casefold() != sent.casefold() or mail_href(sent):
        return ""
    return (f"Saved. The email {sent[:60]!r} isn't one plain address (it has characters such as ? & % or /), so "
            "it shows as text, not as a link to write to them. Check it.")


def _bad_link_fields(data: dict[str, Any]) -> dict[str, str]:
    """An Other links line that isn't a web address, or too many: {"links": message}. Blank is fine."""
    try:
        clean_links(data.get("links"), exclude=(data.get("linkedin_url"), data.get("website")))
    except ValueError as exc:
        return {"links": str(exc)}
    return {}


def _form_fields(form: Any, keep_blank: bool = False) -> dict[str, Any]:
    out = {}
    for f in CANDIDATE_FIELDS:
        if f in form:
            v = str(form[f])
            if v.strip() or keep_blank:
                out[f] = v
    return out


__all__ = ["create_app", "DEFAULT_SETTINGS", "split_tags"]
