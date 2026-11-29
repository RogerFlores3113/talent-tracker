"""The six in-chat views (Agenda, People, Jobs, Compare, Shortlist, Status): which tool shows which, the Agenda tab each
tool opens on, the Jobs timeline's columns and marks, find_duplicates in text only, and older addresses."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import anyio
import pytest
from mcp.types import CallToolResult

from talent import actions
from talent.mcp_server import TIMELINE_COLUMNS, build_server
from talent.mcp_views import ALIASES, LEGACY_PAGES, URIS, legacy_name, versioned_uri, view_html

VIEWS = Path(__file__).resolve().parent.parent / "src" / "talent" / "static" / "mcp_views"
INHOUSE = list(actions.STAGE_SETS["inhouse"][1])

TOOL_VIEW = {
    "list_action_items": "agenda", "list_interviews": "agenda", "list_followups": "agenda", "list_feedback_owed": "agenda",
    "search_candidates": "people", "get_candidate": "people", "run_saved_search": "people", "save_candidate": "people",
    "save_candidates": "people", "list_saved_searches": "people",
    "list_jobs": "jobs", "job_pipeline": "jobs",
    "compare_candidates": "compare", "compare_finalists": "compare",
    "propose_candidates": "shortlist", "list_prospects": "shortlist",
    "status_digest": "status", "client_report": "status",
}


def call(server, tool, **args):
    return anyio.run(lambda: server.call_tool(tool, args))


def sc(res):
    return res.structuredContent if isinstance(res, CallToolResult) else res[1].get("result", res[1])


def txt(res):
    content = res.content if isinstance(res, CallToolResult) else res[0]
    return "\n".join(c.text for c in content)


def _at(days: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0).isoformat()


def test_six_views_and_which_tool_shows_which(store):
    assert set(URIS) == {"agenda", "people", "jobs", "compare", "shortlist", "status"}
    tools = {t.name: t for t in anyio.run(build_server(store).list_tools)}
    for tool, view in TOOL_VIEW.items():
        assert tools[tool].meta["ui"]["resourceUri"] == versioned_uri(view), tool
    shown = {t for t, x in tools.items() if (x.meta or {}).get("ui")}
    assert shown == set(TOOL_VIEW)  # no other tool has a view


def test_find_duplicates_answers_in_text_with_the_duplicates_page(store):
    server = build_server(store)
    tool = next(t for t in anyio.run(server.list_tools) if t.name == "find_duplicates")
    assert not (tool.meta or {}).get("ui") and "ui/resourceUri" not in (tool.meta or {})
    assert "/candidates/duplicates" in txt(call(server, "find_duplicates"))  # nobody saved twice
    store.add_candidate(name="Dana Cho", email="dana@x.com", current_company="Acme")
    store.add_candidate(name="Dana Cho", email="d.cho@home.com", current_company="Acme")
    assert "/candidates/duplicates" in txt(call(server, "find_duplicates"))


def test_older_view_names_and_addresses_still_open(store):
    for old, new in ALIASES.items():
        assert view_html(old) == view_html(new), old
    for page, new in LEGACY_PAGES.items():
        assert legacy_name(f"ui://talent-search/{page}.html") == new, page
    for name, uri in URIS.items():
        assert legacy_name(uri) == name
    assert legacy_name("ui://talent-search/duplicates.html") is None  # that view is gone: the answer is text
    server = build_server(store)
    html = anyio.run(lambda: server.read_resource("ui://talent-search/action-items.html"))
    assert "function tabOf" in list(html)[0].content


def test_no_view_puts_data_into_markup():
    for name in URIS:
        html = view_html(name)
        assert "innerHTML" not in html and "outerHTML" not in html and "insertAdjacentHTML" not in html, name
        assert "document.write" not in html and "fetch(" not in html, name


# ------------------------------------------------------------------ Agenda
@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_each_agenda_tool_opens_on_its_own_tab(store):
    jid = store.add_job("Staff Backend", "Acme", stages=INHOUSE)["id"]
    cid = store.add_candidate(name="Dana Cho")["id"]
    store.add_to_pipeline(cid, jid, "Interviews")
    store.log(cid, "interview", "Panel", at=_at(1), job_id=jid, interviewer="Priya Shah")
    server = build_server(store)
    js = (VIEWS / "agenda.js").read_text(encoding="utf-8")
    fn = js[js.index("function tabOf"):js.index("\n", js.index("function tabOf"))]
    want = {"list_action_items": "today", "list_interviews": "interviews", "list_followups": "followups",
            "list_feedback_owed": "owed"}
    for tool, tab in want.items():
        data = json.dumps(sc(call(server, tool)))
        out = subprocess.run(["node", "-e", fn + f";console.log(tabOf({data}))"], capture_output=True, text=True)
        assert out.stdout.strip() == tab, (tool, out.stdout, out.stderr)
    for label in ('"Today"', '"Interviews"', '"Follow-ups"', '"Feedback owed"'):
        assert label in js
    assert 'class:"seg"' in js and '"aria-current"' in js


def test_agenda_keeps_the_today_titles_and_marks_ai_only_on_what_next():
    js = (VIEWS / "agenda.js").read_text(encoding="utf-8")
    assert "i.title" in js and "row(ROWCLS[i.kind],kindLine(i),i.title," in js  # the title as list_action_items wrote it
    assert '"What next?"' in js and 'label==="What next?"?" ai"' in js and 'label==="Snooze"?" ghost"' in js


# ------------------------------------------------------------------ Jobs timeline
def _timeline_job(store):
    jid = store.add_job("Staff Backend", "Acme", stages=INHOUSE)["id"]
    ana = store.add_candidate(name="Ana Ruiz")["id"]
    bo = store.add_candidate(name="Bo Lee")["id"]
    cy = store.add_candidate(name="Cy Park")["id"]
    dee = store.add_candidate(name="Dee Fox")["id"]
    for c in (ana, bo, cy, dee):
        store.add_to_pipeline(c, jid, "Applied")
    store.log(ana, "interview", "Phone screen", at=_at(-6), job_id=jid)  # before any move: Screening
    store.log(ana, "interview", "Onsite", at=_at(-5), job_id=jid)  # an onsite, by its name: Interviewing
    store.move_stage(ana, jid, "Interviews")
    store.log(ana, "interview", "Team chat", at=_at(2), job_id=jid)  # booked while in Interviews
    store.move_stage(bo, jid, "Offer")
    store.move_stage(cy, jid, "Hired")
    store.log(dee, "interview", "Phone screen", at=_at(-4), job_id=jid)
    store.move_stage(dee, jid, "Rejected")
    return jid, ana, bo, cy, dee


def test_the_timeline_has_only_the_four_columns_and_marks_each_stage(store):
    jid, ana, bo, cy, dee = _timeline_job(store)
    server = build_server(store)
    tl = sc(call(server, "job_pipeline", job_id=jid))["timeline"]
    assert tl["columns"] == list(TIMELINE_COLUMNS) == ["Screening", "Interviewing", "Offer", "Hired"]
    assert tl["opened_at"]
    by = {p["candidate_id"]: p for p in tl["people"]}
    assert [(m["col"], m["what"]) for m in by[ana]["marks"]] == [(0, "Phone screen"), (1, "Onsite"), (1, "Team chat")]
    assert by[ana]["marks"][-1]["upcoming"] and not by[ana]["marks"][0]["upcoming"]
    assert [(m["col"], m["kind"]) for m in by[bo]["marks"]] == [(2, "offer")]
    assert [(m["col"], m["kind"]) for m in by[cy]["marks"]] == [(3, "hired")] and by[cy]["hired"]
    assert by[dee]["out"] and not by[ana]["out"] and by[dee]["marks"][0]["col"] == 0
    assert all(0 <= m["col"] < 4 for p in tl["people"] for m in p["marks"])
    # list_jobs carries the same timeline for each job; neither text answer mentions it
    jobs = sc(call(server, "list_jobs"))["jobs"]
    assert jobs[0]["timeline"]["people"] and jobs[0]["created_at"]
    assert "timeline" not in txt(call(server, "list_jobs")) and "timeline" not in txt(call(server, "job_pipeline", job_id=jid))
    assert sc(call(server, "job_pipeline", job_id=jid, stage="Interviews"))["timeline"]["columns"] == list(TIMELINE_COLUMNS)


def test_the_timeline_draws_an_x_for_people_who_left_and_no_lines():
    js = (VIEWS / "jobs.js").read_text(encoding="utf-8")
    css = (VIEWS / "jobs.css").read_text(encoding="utf-8")
    assert 'x.p.out?el("span",{class:"xm"' in js and "\\u2715" in js  # an X, not a circle
    assert 'p.out?el("span",{class:"xi"' in js  # and in the name chip
    assert "<svg" not in js and "polyline" not in js and ".seg-line" not in css  # no connecting lines
    assert '"aria-pressed":JS.dim.has(key)' in js and ".tl .dot.dim" in css  # name chips gray a person out
    assert '"Applicants"' in js and '"Job info"' in js and '"Job description"' in js
    assert "Notes" not in js and "add a note" not in js  # job notes don't exist yet
    assert '"Today, "' in js and "border-top:2px dashed var(--accent)" in css


# ------------------------------------------------------------------ the others
def test_compare_adds_the_job_rows_and_decide_buttons_for_finalists():
    js = (VIEWS / "compare.js").read_text(encoding="utf-8")
    for word in ('"Interviews"', '"Verdicts"', '"Feedback owed"', '"Make an offer"', '"Pass"', "menu-wrap", '"Export \\u25be"'):
        assert word in js, word
    assert "Any people" not in js and "finalists" in js  # no demo switch


def test_people_view_has_the_strip_arrows_table_toggle_and_ask_claude():
    js = (VIEWS / "people.js").read_text(encoding="utf-8")
    kit = (VIEWS / "kit.js").read_text(encoding="utf-8")
    assert 'class:"strip",role:"tablist"' in js and "ini(p,i)" in js
    assert '"Previous person"' in js and '"Next person"' in js and "\\u25a6" in js
    assert '"Ask Claude about "+firstName(nm)' in kit and '"Recent activity"' in kit and 'class:"facts2"' in kit
    assert "listView(" in js and "batchView(" in js  # saved searches and batch saves fold into People


def test_shortlist_and_status_follow_the_design():
    sl = (VIEWS / "shortlist.js").read_text(encoding="utf-8")
    assert '"Keep all"' in sl and '"Pass on all"' in sl and "Keep into " in sl and '"Keep both"' in sl
    st = (VIEWS / "status.js").read_text(encoding="utf-8")
    assert '"Copy update"' in st and '"Not in the update ("' in st and 'class:"paper preview"' in st
