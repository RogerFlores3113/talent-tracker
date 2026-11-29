"""In-chat views for MCP Apps hosts (Claude and others that support `text/html;profile=mcp-app`).

The view code lives in static/mcp_views/ (kit.css, kit.js, people.css and one <view>.js each, some with a <view>.css), is read when a view
is asked for, and is put together into one self-contained page here.

Each view is a self-contained HTML page with no external requests. It talks to
the host over postMessage (JSON-RPC): `ui/initialize`, then waits for the
`ui/notifications/tool-result` carrying the tool's structuredContent, and
renders it with DOM calls only (never innerHTML with data), so candidate text
can't inject markup. Hosts without MCP Apps just show the tool's text content.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import __version__
from .links import labels_json

MIME = "text/html;profile=mcp-app"
# Six views. Each tool keeps its text answer; its view is one of these (find_duplicates has none: text only).
URIS = {
    "agenda": "ui://talent-search/agenda.html",  # list_action_items, list_interviews, list_followups, list_feedback_owed
    "people": "ui://talent-search/people.html",  # search, a candidate, saves, saved searches
    "jobs": "ui://talent-search/jobs.html",  # list_jobs, job_pipeline
    "compare": "ui://talent-search/compare.html",  # compare_candidates, compare_finalists
    "shortlist": "ui://talent-search/shortlist.html",  # propose_candidates, list_prospects
    "status": "ui://talent-search/status.html",  # status_digest, client_report
}

# The older view names, and the view that took each one over (view_html and saved links keep working).
ALIASES = {"candidate": "people", "results": "people", "saved": "people", "searches": "people",
           "today": "agenda", "interviews": "agenda", "followups": "agenda", "owed": "agenda",
           "pipeline": "jobs", "decide": "compare", "digest": "status"}
# The older, unversioned page addresses saved chats and older hosts may still ask for.
LEGACY_PAGES = {"candidate": "people", "search-results": "people", "batch-save": "people", "saved-searches": "people",
                "action-items": "agenda", "interviews": "agenda", "followups": "agenda", "feedback-owed": "agenda",
                "pipeline-board": "jobs", "finalists": "compare", "digest": "status"}
# Views that draw the people table (or one like it) also load people.css.
WITH_TABLE = ("people", "shortlist")
# The People view offers Compare from its table, so it carries the compare view's code and styles.
WITH_COMPARE = ("people",)
# The host draws a border around the view (it sits inside the chat like a card).
RESOURCE_META = {"ui": {"prefersBorder": True}}
_DIR = Path(__file__).parent / "static" / "mcp_views"


def _read(name: str) -> str:
    return (_DIR / name).read_text(encoding="utf-8")


# The app's theme token each view token takes (the rest are passed through under their own names).
THEME_MAP = (("--page", "--bg"), ("--surface", "--surface"), ("--text", "--text"), ("--muted", "--muted"),
             ("--line", "--line"), ("--accent", "--accent"), ("--on-accent", "--accent-text"), ("--chip", "--surface-2"),
             ("--focus", "--accent"), ("--ok", "--ok"), ("--danger", "--bad"), ("--warn", "--warn"), ("--mark", "--mark"),
             ("--head-from", "--head-from"), ("--head-mid", "--head-mid"), ("--head-to", "--head-to"),
             ("--head-end", "--head-end"), ("--btn-from", "--btn-from"), ("--btn-to", "--btn-to"),
             ("--btn-text", "--btn-text"), ("--rule-from", "--rule-from"), ("--rule-to", "--rule-to"),
             ("--tint", "--tint"), ("--shadow-rgb", "--shadow-rgb"), ("--ai", "--ai"), ("--ai-text", "--ai-text"),
             ("color-scheme", "color-scheme"))
THEME_NAMES = ("sunset", "forest-night", "ocean", "midnight", "classic")


def theme_blocks() -> dict[str, dict[str, str]]:
    """{'sunset': {token: value}, 'sunset-dark': ...} read from the '/* theme: name */' blocks of the app's style.css."""
    css = (_DIR.parent / "style.css").read_text(encoding="utf-8")
    out = {}
    for name, body in re.findall(r"/\* theme: (\S+) \*/[^{]*\{([^}]*)\}", css):
        out[name] = {k: v.strip() for k, v in re.findall(r"(--[\w-]+|color-scheme):\s*([^;]+);", body)}
    return out


def theme_css() -> str:
    """The view's colors, one rule set per Talent Search theme, generated from style.css so they can't drift.

    The theme name is in data-tt on <html> (the server says it in _meta["talent/theme"]); none yet means sunset.
    Sunset and Classic follow the chat app's light or dark: data-theme=dark or light (what the host said), and
    with no word from the host, the computer's setting. Forest night and Midnight are always dark, Ocean always light.
    """
    blocks = theme_blocks()

    def body(key: str) -> str:
        tokens = blocks[key]
        return ";".join(f"{mine}:{tokens[theirs]}" for mine, theirs in THEME_MAP) + ";"

    out = [f":root,:root[data-tt=sunset]{{{body('sunset')}}}"]
    out.append(f":root[data-theme=dark]:not([data-tt]),:root[data-tt=sunset][data-theme=dark]{{{body('sunset-dark')}}}")
    out.append(f"@media (prefers-color-scheme:dark){{:root:not([data-theme]):not([data-tt]),:root[data-tt=sunset]:not([data-theme]){{{body('sunset-dark')}}}}}")
    out.append(f":root[data-tt=classic]{{{body('classic')}}}")
    out.append(f":root[data-tt=classic][data-theme=dark]{{{body('classic-dark')}}}")
    out.append(f"@media (prefers-color-scheme:dark){{:root[data-tt=classic]:not([data-theme]){{{body('classic-dark')}}}}}")
    for fixed in ("forest-night", "ocean", "midnight"):
        out.append(f":root[data-tt={fixed}]{{{body(fixed)}}}")
    return "/* theme (generated from style.css) */\n" + "\n".join(out) + "\n"


def view_html(name: str) -> str:
    name = ALIASES.get(name, name)
    if name not in URIS:
        raise KeyError(name)
    own = _DIR / (name + ".css")  # a view may bring its own styles (jobs.css ...)
    css = (theme_css() + _read("kit.css") + ("\n" + _read("people.css") if name in WITH_TABLE else "")
           + ("\n" + _read("compare.css") if name in WITH_COMPARE else "")
           + ("\n" + own.read_text(encoding="utf-8") if own.exists() and own.name != "people.css" else ""))
    kit = (_read("kit.js").replace("__VERSION__", json.dumps(__version__))
           .replace("__LINK_LABELS__", labels_json()))  # one table of link names, shared with the app
    # compare.js comes first in the People view: its plain render() is replaced by people.js's, which calls
    # renderCompare itself for a compare result.
    scripts = (_read("compare.js") + "\n" if name in WITH_COMPARE else "") + _read(name + ".js")
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
        "<title>Talent Search</title>"
        f"<style>{css}</style></head><body><div id='notice' role='status'></div><main id='main'><p class='empty'>Loading...</p></main>"
        "<div id='drawer' hidden></div><div id='linknote'></div>"
        "<div id='live' class='sr' role='status' aria-live='polite'></div>"
        f"<script>{kit}\n{scripts}</script></body></html>"
    )


def versioned_uri(name: str) -> str:
    """The current address of a view: ui://talent-search/v-<8 hex of the built page>/<file>.html.

    The hash is of the page as built, so it changes whenever the HTML, JS, CSS or app version changes, and a chat app
    that caches views by address picks up the new one after an update (OpenAI advises exactly this). The version is
    in the path, not a query, so no host can drop it. It is only a name: nothing is fetched from it.
    """
    old = URIS[name]
    digest = hashlib.sha256(view_html(name).encode("utf-8")).hexdigest()[:8]
    head, _, tail = old.rpartition("/")
    return f"{head}/v-{digest}/{tail}"


def versioned_uris() -> dict[str, str]:
    return {name: versioned_uri(name) for name in URIS}


# Older, unversioned addresses stay readable (saved chats and older hosts); they are not listed.
LEGACY_TEMPLATE = "ui://talent-search/{page}.html"


def legacy_name(uri: str) -> str | None:
    """The view an older, unversioned address names: one of URIS, or a page an older version had."""
    for name, old in URIS.items():
        if old == uri:
            return name
    m = re.fullmatch(r"ui://talent-search/([\w-]+)\.html", uri or "")
    return LEGACY_PAGES.get(m.group(1)) if m else None


def tool_meta(name: str) -> dict:
    uri = versioned_uri(name)
    # "ui/resourceUri" is the older flat key some hosts still read.
    # "openai/outputTemplate" is the alias ChatGPT reads; other hosts ignore it.
    return {"ui": {"resourceUri": uri}, "ui/resourceUri": uri, "openai/outputTemplate": uri}
