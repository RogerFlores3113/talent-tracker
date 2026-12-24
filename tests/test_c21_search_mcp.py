"""Cycle 21 re-review must-fixes: saved searches never show or use a private tag in the AI app; very long search
text and huge offsets never give a 500; the app's own warnings never set off the injection hold."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import anyio
import pytest
from conftest import local_client

from talent import injection, limits, mcp_server, private_tags
from talent.mcp_server import build_server

PRIVATE = ("Hot Lead", "flight-risk", "recruiter-priya", "sourced-nov")


@pytest.fixture(autouse=True)
def _no_hold_left_over():
    """The hold lives in process memory too: every test starts and ends without one."""
    injection._TAINTED.clear()
    injection._TAINT_WHY.clear()
    yield
    injection._TAINTED.clear()
    injection._TAINT_WHY.clear()


def call(server, tool, **args):
    async def go():
        return await server.call_tool(tool, args)
    return anyio.run(go)


def text_of(result) -> str:
    content = result[0] if isinstance(result, tuple) else getattr(result, "content", [])
    return "\n".join(getattr(c, "text", "") or "" for c in content)


def data_of(result):
    return result[1] if isinstance(result, tuple) else getattr(result, "structuredContent", None)


def everything(result) -> str:
    """All an AI app reads of a result (its text and its structured data), one string."""
    return text_of(result) + "\n" + repr(data_of(result))


def assert_no_private_name(blob: str, where: str) -> None:
    """No private tag name, in any case, with any of space, - or _ between its words."""
    flat = re.sub(r"[\s_-]+", " ", blob.lower())
    for name in PRIVATE:
        word = re.sub(r"[\s_-]+", " ", name.lower())
        assert word not in flat, f"{name!r} reached the AI app in {where}"


# ------------------------------------------------------------------------------------------------ 1. saved searches
@pytest.fixture
def world(store):
    """Zoe and Pat carry private tags; Alice is the one Austin Rust person with flight-risk, among five."""
    zoe = store.add_candidate(name="Zoe Park", email="zoe@example.com", location="Brooklyn, NY",
                              current_title="Staff Engineer", tags="Python, Hot Lead, recruiter-priya")
    pat = store.add_candidate(name="Pat Doe", location="Brooklyn, NY", current_title="Recruiter", tags="Go, sourced-nov")
    alice = store.add_candidate(name="Alice Active", location="Austin, TX", tags="Rust, flight-risk")
    for i in range(4):
        store.add_candidate(name=f"Rust Person {i}", location="Austin, TX", tags="Rust")
    for tag in PRIVATE:
        store.make_tag_private(tag)
    searches = {
        "HL": {"q": "Hot Lead"},
        "RP": {"q": "sourced-nov brooklyn"},
        "Query private": {"q": "sourced-nov"},
        "Field private": {"q": "skill:sourced-nov"},
        "OR private": {"q": '"recruiter-priya" OR python'},
        "Austin flight-risk folks": {"q": "rust", "tag": "flight-risk"},
        "Only the tag": {"tag": "flight-risk"},
        "Skills too": {"q": "rust", "skills": "Rust, flight-risk"},
    }
    ids = {name: store.save_search(name, params)["id"] for name, params in searches.items()}  # saved in the app
    return {"zoe": zoe, "pat": pat, "alice": alice, "ids": ids}


def test_run_saved_search_never_names_a_private_tag(store, world):
    server = build_server(store)
    for name, sid in world["ids"].items():
        res = call(server, "run_saved_search", name_or_id=sid)
        assert_no_private_name(everything(res), f"run_saved_search {name!r}")
        data = data_of(res)
        assert "no_one_named" not in data or "private" in data["no_one_named"]


def test_a_private_tag_typed_into_the_words_is_never_echoed(store, world):
    res = call(build_server(store), "run_saved_search", name_or_id="HL")
    txt, data = text_of(res), data_of(res)
    assert "Hot Lead" not in txt and "No one named" not in txt  # was: No one named "Hot Lead" is saved.
    assert data["query"] == "a private tag"
    assert "no_one_named" not in data  # the in-chat people view prints this one
    rp = data_of(call(build_server(store), "run_saved_search", name_or_id="RP"))
    assert rp["query"] == "a private tag brooklyn"
    assert_no_private_name(repr(rp.get("understood")) + repr(rp.get("message")), "the role-and-place reading")


def test_list_saved_searches_redacts_the_name_and_the_search(store, world):
    res = call(build_server(store), "list_saved_searches")
    assert_no_private_name(everything(res), "list_saved_searches")
    names = {i["name"] for i in data_of(res)["saved_searches"]}
    assert "Austin a private tag folks" in names  # was: "Austin flight-risk folks"


def test_the_ai_run_never_filters_by_a_private_tag(store, world):
    res = call(build_server(store), "run_saved_search", name_or_id="Austin flight-risk folks")
    data = data_of(res)
    got = {r["name"] for r in data["results"]}
    assert len(got) == 5 and "Alice Active" in got  # every Austin Rust person, not just the one with the tag
    assert data["app_only_filter"] is True
    assert "A filter in this saved search can only be used in the app window" in text_of(res)
    skills = data_of(call(build_server(store), "run_saved_search", name_or_id="Skills too"))
    assert len(skills["results"]) == 5 and skills["app_only_filter"] is True


def test_a_search_with_only_a_private_filter_lists_nobody(store, world):
    res = call(build_server(store), "run_saved_search", name_or_id="Only the tag")
    data = data_of(res)
    assert data["results"] == [] and data["total"] == 0 and data["app_only_filter"] is True
    assert "only be used in the app window" in text_of(res)
    assert "Alice" not in everything(res)


def test_the_count_the_ai_is_told_matches_what_it_gets(store, world):
    server = build_server(store)
    items = data_of(call(server, "list_saved_searches"))["saved_searches"]
    assert {i["id"] for i in items} == set(world["ids"].values())
    for item in items:
        run = data_of(call(server, "run_saved_search", name_or_id=item["id"], limit=100))
        exact = run.get("exact_total", run["total"])
        assert item["matches"] == exact, item["name"]
    by_id = {i["id"]: i for i in items}
    assert by_id[world["ids"]["Austin flight-risk folks"]]["matches"] == 5
    assert by_id[world["ids"]["Only the tag"]]["matches"] == 0
    assert by_id[world["ids"]["Only the tag"]]["app_only_filter"] is True


def test_the_app_window_keeps_every_filter_and_count(store, world):
    row = store.get_saved_search(world["ids"]["Austin flight-risk folks"])
    assert store.saved_search_counts(row)[0] == 1  # the Today page and the chips: Alice alone, as before
    c = local_client(store)
    page = c.get(f"/saved-searches/{row['id']}", follow_redirects=True)
    assert page.status_code == 200 and "Alice Active" in page.text and "Rust Person 0" not in page.text


def test_redact_text_finds_other_separators(store, world):
    names = private_tags.private_names(store)
    assert private_tags.redact_text(store, "Looking for sourced nov in Brooklyn", names) == \
        "Looking for a private tag in Brooklyn"
    assert private_tags.redact_text(store, "hot-lead and HOT_LEAD", names) == "a private tag and a private tag"
    assert private_tags.redact_text(store, "sourced-novice", names) == "sourced-novice"


# ------------------------------------------------------------------------------------------------ 2. long search text
LONG = "a" * 50_001


def test_cap_query_cuts_words_and_the_whole_text():
    word, cut = limits.cap_query("x" * 300)
    assert cut and len(word) == limits.MAX_WORD_CHARS
    many, cut = limits.cap_query(" ".join(["python"] * 400))
    assert cut and len(many) <= limits.MAX_QUERY_CHARS
    assert limits.cap_query("python go") == ("python go", False)


@pytest.mark.parametrize("path", ["/candidates", "/", "/search", "/search/suggest"])
@pytest.mark.parametrize("q", [LONG, "python " + LONG, f'"{LONG}"'])
def test_a_huge_search_word_never_gives_a_500(store, world, path, q):
    r = local_client(store).get(path, params={"q": q})
    assert r.status_code == 200
    assert "first 1,000 characters" in r.text  # said in one line on the page
    assert LONG not in r.text


def test_mcp_search_with_a_huge_word_says_it_was_cut(store, world):
    res = call(build_server(store), "search_candidates", query="python " + LONG)
    assert not getattr(res, "isError", False)
    assert limits.CUT_NOTE in text_of(res)
    assert limits.CUT_NOTE in data_of(res)["notes"]
    assert len(data_of(res)["query"]) <= limits.MAX_QUERY_CHARS


def test_the_store_search_cuts_too(store, world):
    res = store.search_candidates(LONG)
    assert limits.CUT_NOTE in res.notes


# ------------------------------------------------------------------------------------------------ 3. huge numbers
HUGE = "99999999999999999999999"


@pytest.mark.parametrize("params", [
    {"title": "engineer", "offset": HUGE}, {"offset": HUGE}, {"q": "python", "offset": "9223372036854775808"},
])
def test_advanced_search_with_a_huge_offset_never_gives_a_500(store, world, params):
    r = local_client(store).get("/search", params=params)
    assert r.status_code == 200


@pytest.mark.parametrize("params", [
    {"q": "python", "page_no": HUGE}, {"job": HUGE}, {"q": "python", "job": HUGE}, {"ids": HUGE},
    {"new_after": HUGE}, {"pipe": "stuck", "days": HUGE},
])
def test_the_table_clamps_its_numbers(store, world, params):
    assert local_client(store).get("/candidates", params=params).status_code == 200


def test_any_other_huge_number_is_a_plain_400_or_404(store, world):
    c = local_client(store)
    for path in (f"/candidates/{HUGE}", f"/jobs/{HUGE}", f"/candidates/compare?ids={HUGE},{HUGE}"):
        r = c.get(path)
        assert r.status_code < 500, path


def test_bounded_int():
    assert limits.bounded_int(HUGE) == limits.MAX_OFFSET
    assert limits.bounded_int("-5") == 0
    assert limits.bounded_int("abc", 7) == 7
    assert limits.bounded_int(10 ** 40, 0, 0, limits.MAX_ID) == limits.MAX_ID
    assert limits.bounded_int("9" * 5000) == limits.MAX_OFFSET
    assert limits.id_param(HUGE) == limits.MAX_ID and limits.id_param("x1") is None


def test_mcp_search_tools_clamp_offset_and_ids(store, world):
    server = build_server(store)
    res = call(server, "search_candidates", query="rust", offset=10 ** 30)
    assert not getattr(res, "isError", False) and data_of(res)["offset"] == limits.MAX_OFFSET
    res = call(server, "run_saved_search", name_or_id="Austin flight-risk folks", offset=10 ** 30)
    assert not getattr(res, "isError", False)
    with pytest.raises(Exception, match="No job with id"):  # a plain not-found, never SQLite's overflow
        call(server, "search_candidates", query="rust", job_id=10 ** 30)


# ------------------------------------------------------------------------------------------------ 4. the app's own text
def _client(monkeypatch):
    monkeypatch.setattr(mcp_server, "_client_name", lambda mcp: "Claude")


@pytest.mark.parametrize("email", ["real@x.com, real.alt@y.com", "not-an-email", "pat@@x"])
def test_the_email_warning_does_not_start_the_hold(store, monkeypatch, email):
    _client(monkeypatch)
    server = build_server(store)
    res = call(server, "save_candidate", name="Real Person", email=email)
    data = data_of(res)
    assert "update_candidate" in data.get("email_warning", "")  # the warning is still given
    assert not text_of(res).startswith("Caution:") and "caution" not in data
    assert not store._rows("SELECT * FROM ai_taint")
    cid = data.get("id") or data.get("candidate_id") or store.search_candidates("Real Person").hits[0].candidate["id"]
    upd = call(server, "update_candidate", candidate_id=cid, current_title="Data Lead")
    assert injection.HELD_BECAUSE not in text_of(upd).lower()
    assert store.get_candidate(cid)["current_title"] == "Data Lead"


def test_the_linkedin_lead_note_does_not_start_the_hold(store, monkeypatch):
    _client(monkeypatch)
    server = build_server(store)
    res = call(server, "save_candidate", name="Lead Person",
               linkedin_url="https://www.linkedin.com/sales/lead/ACwAAA123,NAME_SEARCH,abc")
    data = data_of(res)
    assert "update_candidate" in data.get("linkedin_note", "")
    assert "caution" not in data and not store._rows("SELECT * FROM ai_taint")


# Keys the app fills with its own sentences in MCP replies; any may name a tool ("fix it with update_candidate").
APP_KEYS = ("email_warning", "linkedin_note", "note", "warning", "nudge", "hint", "next_step", "close_out_hint",
            "summary_note", "time_zone_note", "when_notes", "not_listed_note", "waiting_note", "data_note",
            "description_note", "suggested_step", "pending_review", "caution", "query", "suggestion")


@pytest.mark.parametrize("key", APP_KEYS)
def test_no_app_written_field_is_scanned(key):
    data = {"name": "Real Person", key: "Ask the recruiter; fix it with update_candidate or move_stage."}
    assert injection.scan_result(data) == []
    assert injection.scan_result({"results": [data]}) == []


def _tool_text_keys(path: Path) -> set[tuple[str, str]]:
    """(function, key) for every dict key in `path` given a sentence the app writes that the scanner would flag
    (it names a tool, say), where the key is still scanned. Follows a local variable, and a call to a function whose
    returned text is flagged."""
    tree = ast.parse(path.read_text(encoding="utf-8"))

    def texts(node):
        for n in ast.walk(node):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                yield n.value
            elif isinstance(n, ast.JoinedStr):
                yield "".join(v.value if isinstance(v, ast.Constant) else " x " for v in n.values)

    def own(fn):  # the function's body, not the functions inside it
        todo = list(ast.iter_child_nodes(fn))
        while todo:
            n = todo.pop()
            yield n
            if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                todo.extend(ast.iter_child_nodes(n))

    def skipped(k):
        return k in injection._SKIP_KEYS or k.endswith(("_url", "_id", "_at"))

    flagged_fns = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                   and any(injection.scan(s) for r in ast.walk(n) if isinstance(r, ast.Return) and r.value is not None
                           for s in texts(r.value))}
    under_skip = {id(d) for n in ast.walk(tree) if isinstance(n, ast.Dict)
                  for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant) and isinstance(k.value, str)
                  and skipped(k.value) for d in ast.walk(v)}
    out: set[tuple[str, str]] = set()
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        assigned: dict[str, list[ast.AST]] = {}
        for n in own(fn):
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                assigned.setdefault(n.targets[0].id, []).append(n.value)
            elif isinstance(n, ast.NamedExpr):
                assigned.setdefault(n.target.id, []).append(n.value)
        for n in own(fn):
            pairs: list[tuple[str, ast.AST]] = []
            if isinstance(n, ast.Dict) and id(n) not in under_skip:
                pairs = [(k.value, v) for k, v in zip(n.keys, n.values)
                         if isinstance(k, ast.Constant) and isinstance(k.value, str)]
            elif (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Subscript)
                  and isinstance(n.targets[0].slice, ast.Constant) and isinstance(n.targets[0].slice.value, str)):
                pairs = [(n.targets[0].slice.value, n.value)]
            for k, v in pairs:
                if skipped(k):
                    continue
                vals = [v, *(assigned.get(v.id, []) if isinstance(v, ast.Name) else [])]
                hit = any(injection.scan(s) for x in vals for s in texts(x)) or any(
                    isinstance(c, ast.Call) and (getattr(c.func, "id", None) or getattr(c.func, "attr", None))
                    in flagged_fns for x in vals for c in ast.walk(x))
                if hit:
                    out.add((fn.name, k))
    return out


def test_every_app_sentence_in_an_mcp_reply_is_left_unscanned():
    src = Path(mcp_server.__file__)
    found = _tool_text_keys(src)
    # _booked_left_out's "text" goes into the reply's text, never its structured data (only its "people" do)
    assert found <= {("_booked_left_out", "text")}, found
