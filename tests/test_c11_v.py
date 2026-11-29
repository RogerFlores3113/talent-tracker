"""c11 V: the view kit (files under static/mcp_views), the People view, candidate_cards, paging and ?ids=."""
import re

import anyio
import pytest
from mcp.types import CallToolResult

from conftest import local_client
from talent.mcp_server import build_server
from talent.mcp_views import RESOURCE_META, URIS, tool_meta, versioned_uri, view_html


def call(server, tool, **args):
    async def go():
        return await server.call_tool(tool, args)
    return anyio.run(go)


def data(res):
    return res.structuredContent if isinstance(res, CallToolResult) else res[1].get("result", res[1])


def tools(server):
    return {t.name: t for t in anyio.run(server.list_tools)}


def test_views_have_no_external_urls_or_unsafe_dom_calls():
    for name in URIS:
        html = view_html(name)
        assert not re.findall(r"""(?:src|href)\s*=\s*['"]?https?://""", html), name
        assert "innerHTML" not in html and "outerHTML" not in html and "document.write" not in html, name
        assert "fetch(" not in html and "XMLHttpRequest" not in html and "importScripts" not in html, name
        assert "—" not in html and "–" not in html, name
        assert "ui/initialize" in html and "availableDisplayModes" in html, name


def test_the_kit_is_in_files_and_documented():
    from talent.mcp_views import _DIR
    for f in ("kit.css", "kit.js", "people.js", "people.css", "agenda.js", "jobs.js", "jobs.css", "compare.js",
              "compare.css", "shortlist.js", "status.js"):
        assert (_DIR / f).is_file(), f
    for gone in ("pipeline.js", "today.js", "saved.js", "decide.js", "digest.js", "duplicates.js", "searches.js",
                 "interviews.js", "owed.js", "followups.js"):
        assert not (_DIR / gone).exists(), gone  # folded into the six views
    head = (_DIR / "kit.js").read_text().split("*/")[0]
    for word in ("header(", "personCard(", "peopleTable(", "linksRow(", "jobLink(", "openLink(", "askClaude(",
                 "tellClaude(", "emptyState"):
        assert word in head, word


def test_aliases_serve_the_people_view():
    assert view_html("candidate") == view_html("people") == view_html("results") == view_html("searches")
    assert view_html("today") == view_html("agenda") and view_html("pipeline") == view_html("jobs")
    assert view_html("decide") == view_html("compare") and view_html("digest") == view_html("status")
    assert tool_meta("people")["ui"]["resourceUri"] == versioned_uri("people")
    assert tool_meta("people")["ui/resourceUri"] == versioned_uri("people")  # the older flat key
    assert RESOURCE_META["ui"]["prefersBorder"] is True


def test_every_view_tool_points_at_its_view(store):
    t = tools(build_server(store))
    for name, uri in (("search_candidates", "people"), ("run_saved_search", "people"), ("get_candidate", "people"),
                      ("save_candidate", "people"), ("job_pipeline", "jobs"), ("list_action_items", "agenda"),
                      ("save_candidates", "people"), ("propose_candidates", "shortlist")):
        assert t[name].meta["ui"]["resourceUri"] == versioned_uri(uri), name


def test_resources_ask_for_a_border(store):
    server = build_server(store)
    for r in anyio.run(server.list_resources):
        assert (r.meta or {}).get("ui", {}).get("prefersBorder") is True, r.uri


def test_candidate_cards_is_app_only_and_lean(store, monkeypatch):
    from talent import mcp_server
    monkeypatch.setattr(mcp_server, "_client_apps", lambda mcp: True)  # cycle 11 X: hidden from clients without Apps
    server = build_server(store)
    job = store.add_job("Staff Backend", "Acme")
    a = store.add_candidate(name="Ana Ruiz", email="ana@x.com", current_title="Engineer", current_company="Stripe",
                            website="https://ana.dev", about="x" * 900, source="Referral", tags=["python"])
    store.add_to_pipeline(a["id"], job["id"])
    for i in range(4):
        store.log(a["id"], "note", f"note {i}")
    t = tools(server)["candidate_cards"]
    assert t.meta["ui"]["visibility"] == ["app"] and t.annotations.readOnlyHint
    out = data(call(server, "candidate_cards", candidate_ids=[a["id"], 9999]))
    assert out["missing"] == [9999]
    c = out["cards"][0]
    assert c["name"] == "Ana Ruiz" and c["website"] == "https://ana.dev" and c["email"] == "ana@x.com"
    assert len(c["about"]) < 410 and len(c["activity"]) == 3
    assert c["jobs"][0]["app_url"].endswith(f"/jobs/{job['id']}") and c["app_url"].endswith(f"/candidates/{a['id']}")


def test_candidate_cards_caps_at_twenty_and_reads_links(store):
    server = build_server(store)
    ids = [store.add_candidate(name=f"Person {i}")["id"] for i in range(25)]
    assert len(data(call(server, "candidate_cards", candidate_ids=ids))["cards"]) == 20
    from talent.mcp_server import _card_links
    got = _card_links({"links": [f"https://github.com/u{i}" for i in range(14)]})
    assert len(got) == 10 and got[0] == {"url": "https://github.com/u0", "label": "GitHub"}
    assert _card_links({"links": '["https://x.dev"]'}) == [{"url": "https://x.dev", "label": "Portfolio"}]


def test_the_view_names_links_with_the_apps_own_table():
    from talent.links import LINK_LABELS
    html = view_html("people")
    assert "__LINK_LABELS__" not in html and '"scholar.google.com":"Google Scholar"' in html
    assert len(LINK_LABELS) > 20


def test_search_is_lean_and_pages_with_offset(store):
    server = build_server(store)
    for i in range(7):
        store.add_candidate(name=f"Rust Dev {i}", current_title="Rust engineer", email=f"r{i}@x.com")
    first = data(call(server, "search_candidates", query="rust", limit=3))
    assert len(first["results"]) == 3 and first["total"] == 7 and first["offset"] == 0
    row = first["results"][0]
    assert row["has_email"] is True and "created_at" in row and "about" not in row and "work_history" not in row
    second = data(call(server, "search_candidates", query="rust", limit=3, offset=3))
    assert second["offset"] == 3
    assert not {c["id"] for c in first["results"]} & {c["id"] for c in second["results"]}
    # The link to the app carries the query and the filters.
    filt = data(call(server, "search_candidates", query="rust", location="Austin"))
    assert "/candidates?" in filt["app_url"] and "q=rust" in filt["app_url"] and "location=Austin" in filt["app_url"]


def test_candidates_page_shows_exactly_these_ids_ticked(store):
    a = store.add_candidate(name="Aa One")["id"]
    b = store.add_candidate(name="Bb Two")["id"]
    store.add_candidate(name="Cc Three")
    page = local_client(store).get(f"/candidates?ids={a},{b}").text
    assert "Aa One" in page and "Bb Two" in page and "Cc Three" not in page
    assert page.count(" checked ") + page.count(" checked\n") >= 2 or page.count("checked") >= 2


def test_people_view_reads_both_shapes_and_keeps_the_old_states():
    js = view_html("people")
    for bit in ("Array.isArray(c.results)", "c.candidate", "notSaved", "Did you mean ", "Showing results for ",
                "No one named", "saved_status", "possible_duplicates", "candidate_cards", "Load next ",
                "aria-roledescription", "Show as table", "Show as cards", "ui/update-model-context"):
        assert bit in js or bit.replace("ui/update-model-context", "tellClaude") in js, bit
    kit = view_html("people")
    for bit in ("ui/open-link", "ui/message", "ui/request-display-mode", "tool-cancelled", "tool-input-partial",
                "styles", "size-changed", "aria-sort", "Select all"):
        assert bit in kit, bit
