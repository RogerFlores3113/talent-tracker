"""c20 round 1 must-fixes: the hiring manager comparison is about one job, saved searches never name a private tag
to the AI app (and count what opening them shows), shared files never name a private tag, and the advanced search's
"Open in table" keeps every filter."""
from __future__ import annotations

import json
import re
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import anyio
from conftest import local_client
from test_c13_c import read_xlsx

from talent.mcp_server import build_server

ROOT = Path(__file__).resolve().parent.parent
STAGES = ["Sourced", "Screening", "Submitted", "Interview", "Hired", "Rejected", "Withdrawn"]


def call(server, tool, **args):
    async def go():
        return await server.call_tool(tool, args)
    return anyio.run(go)


def dump(result) -> str:
    """Everything an AI app reads from a tool result: its text and its structured data."""
    if isinstance(result, tuple):
        content, data = result
    else:
        content, data = getattr(result, "content", []), getattr(result, "structuredContent", None)
    return "\n".join(getattr(c, "text", "") or "" for c in content) + "\n" + json.dumps(data, default=str)


def data_of(result):
    return result[1] if isinstance(result, tuple) else result.structuredContent


def hm(store, ids, extra=""):
    return local_client(store).get(f"/candidates/compare?ids={','.join(map(str, ids))}&view=hm{extra}").text


# ------------------------------------------------------------------ 1. hiring manager comparison: one job
def world(store):
    acme = store.add_job("Staff Data Engineer", "Acme Corp", stages=STAGES)
    bright = store.add_job("Product Designer", "Brightline", stages=STAGES)
    jordan = store.add_candidate(name="Jordan Lee", tags="python", about="About Jordan")["id"]
    gina = store.add_candidate(name="Gina Goodfit", tags="python, sql", about="About Gina")["id"]
    rita = store.add_candidate(name="Rita Passed", tags="python", about="About Rita")["id"]
    omar = store.add_candidate(name="Omar Other", tags="figma", about="About Omar")["id"]
    pia = store.add_candidate(name="Pia Nojob", tags="go", about="About Pia")["id"]
    store.add_to_pipeline(jordan, acme["id"], "Submitted")
    store.add_to_pipeline(jordan, bright["id"], "Sourced")
    store.add_to_pipeline(gina, acme["id"], "Interview")
    store.add_to_pipeline(rita, acme["id"], "Rejected")
    store.add_to_pipeline(rita, bright["id"], "Sourced")
    store.add_to_pipeline(omar, bright["id"], "Screening")
    return acme["id"], bright["id"], jordan, gina, rita, omar, pia


def test_hm_view_with_a_job_shows_only_that_jobs_people_and_no_other_job(store):
    acme, bright, jordan, gina, rita, omar, pia = world(store)
    html = hm(store, [jordan, gina, rita, omar, pia], f"&job={acme}")
    assert 'Hiring manager comparison: <span id="hm-job">Staff Data Engineer</span>' in html
    assert "<title>Hiring manager comparison: Staff Data Engineer" in html
    assert "Jordan Lee" in html and "Gina Goodfit" in html
    for gone in ("Rita", "Omar", "Pia", "About Rita", "Brightline", "Product Designer", "Jobs and stages",
                 "Submitted", "Sourced", "Rejected", 'data-row="jobs"'):
        assert gone not in html, gone
    line = unescape(re.search(r'id="hm-left-out"[^>]*>([^<]+)<', html).group(1))
    assert line == ("3 people left out of this view: 2 are not in this job and 1 is no longer in play in it "
                    "(rejected or withdrawn).")
    assert f'name="job" value="{acme}"' in html  # the Hide About form keeps the job
    assert f"job={acme}" in html.split('id="hm-about"')[1].split(">")[0]


def test_hm_view_without_a_job_uses_the_one_job_everyone_shares(store):
    acme, bright, jordan, gina, rita, omar, pia = world(store)
    html = hm(store, [gina, jordan])  # Jordan is in two jobs, Gina only in Acme's: they share one
    assert '<span id="hm-job">Staff Data Engineer</span>' in html and "Product Designer" not in html
    assert "Brightline" not in html and "Jobs and stages" not in html and "Gina Goodfit" in html


def test_hm_view_without_a_job_and_two_shared_jobs_asks_which_and_shows_nobody(store):
    acme, bright, jordan, gina, rita, omar, pia = world(store)
    html = hm(store, [jordan, rita])  # both are in Acme's and Brightline's jobs
    assert 'id="hm-choose"' in html and "Which job is this page for?" in html
    assert f"job={acme}" in html and f"job={bright}" in html
    assert "Staff Data Engineer (Acme Corp)" in html and "Product Designer (Brightline)" in html
    for gone in ("Jordan Lee", "Rita Passed", "About Jordan", 'id="compare-table"', "At a glance", "python"):
        assert gone not in html, gone
    picked = local_client(store).get(re.search(rf'href="([^"]*job={bright}[^"]*)"', html).group(1).replace("&amp;", "&")).text
    assert '<span id="hm-job">Product Designer</span>' in picked and "Jordan Lee" in picked
    assert "Rita Passed" in picked and "Acme" not in picked and "Staff Data Engineer" not in picked


def test_hm_view_chooser_lists_every_job_when_none_is_shared(store):
    acme, bright, jordan, gina, rita, omar, pia = world(store)
    html = hm(store, [gina, omar])
    assert "share no job" in html and f"job={acme}" in html and f"job={bright}" in html
    assert "Gina Goodfit" not in html and "Omar Other" not in html
    none = hm(store, [pia, store.add_candidate(name="Zed Nojob")["id"]])
    assert "None of these people is in a job yet" in none and "Pia Nojob" not in none
    gone = hm(store, [jordan, rita], "&job=9999")
    assert "That job is not saved any more." in gone and "Jordan Lee" not in gone


def test_hm_links_carry_the_job_on_the_compare_page_and_in_chat(store):
    acme, bright, jordan, gina, rita, omar, pia = world(store)
    c = local_client(store)
    full = c.get(f"/candidates/compare?ids={gina},{jordan}").text  # one shared job: the link names it
    assert re.search(rf'id="hm-view" href="[^"]*view=hm&amp;job={acme}"', full)
    two = c.get(f"/candidates/compare?ids={jordan},{rita}").text  # two shared: the page will ask
    assert "job=" not in re.search(r'id="hm-view" href="([^"]*)"', two).group(1)
    picked = c.get(f"/candidates/compare?ids={jordan},{rita}&job={bright}").text  # a job given: kept
    assert re.search(rf'id="hm-view" href="[^"]*job={bright}"', picked)

    s = build_server(store)
    d = data_of(call(s, "compare_candidates", candidate_ids=[jordan, rita], job_id=bright))
    assert parse_qs(urlsplit(d["hm_url"]).query)["job"] == [str(bright)] and d["job_id"] == bright
    d = data_of(call(s, "compare_candidates", candidate_ids=[gina, jordan]))
    assert parse_qs(urlsplit(d["hm_url"]).query)["job"] == [str(acme)]
    d = data_of(call(s, "compare_candidates", candidate_ids=[jordan, rita]))
    assert "job" not in parse_qs(urlsplit(d["hm_url"]).query)
    # the in-chat views pass the job on: the people view from its search, the compare view when one is removed
    people_js = (ROOT / "src/talent/static/mcp_views/people.js").read_text(encoding="utf-8")
    compare_js = (ROOT / "src/talent/static/mcp_views/compare.js").read_text(encoding="utf-8")
    assert "cargs.job_id=ARGS.job_id" in people_js and "args.job_id=d.job_id" in compare_js


def test_hm_view_never_names_a_private_tag_highlight(store):
    acme, bright, jordan, gina, rita, omar, pia = world(store)
    store.make_private_for(gina, "sql")
    store.update_candidate(jordan, tags="python, hold-dec")
    store.make_private_for(jordan, "hold-dec")
    html = hm(store, [gina, jordan], f"&job={acme}&hl=hold-dec:red,python:yellow")
    assert "hold-dec" not in html and "python" in html


# ------------------------------------------------------------------ 2. saved searches and private tags
def private_world(store):
    c = local_client(store)
    pat = store.add_candidate(name="Pat Hold", tags="python, sourced-nov, private-hold")["id"]
    store.add_candidate(name="Sam Plain", tags="python")
    kara = store.add_candidate(name="Kara Lee", tags="python, kara-only")["id"]
    r = c.post("/settings/private-tags/make", data={"tag": "sourced-nov"}, follow_redirects=False)
    assert r.status_code == 303
    r = c.post("/settings/private-tags/make", data={"tag": "private-hold"}, follow_redirects=False)
    assert r.status_code == 303
    store.make_private_for(kara, "kara-only")  # private on one person only, not on the remembered list
    for form in ({"search_name": "Nov batch", "tag": "sourced-nov"},
                 {"search_name": "Hold list", "q": "python", "tag": "private-hold"},
                 {"search_name": "Kara list", "tag": "kara-only", "hl": "kara-only:red,python:yellow"}):
        assert c.post("/saved-searches", data=form, follow_redirects=False).status_code == 303
    return pat, kara


def test_saved_searches_never_name_or_use_a_private_tag_for_the_ai(store):
    # Cycle 21 decision: the AI app's run of a saved search never filters by a private tag (it is dropped, and the
    # reply says a filter only works in the app window), so it can't learn who has the tag. Its counts match its run.
    pat, kara = private_world(store)
    s = build_server(store)
    listed = call(s, "list_saved_searches")
    out = dump(listed)
    for name in ("sourced-nov", "private-hold", "kara-only"):
        assert name not in out, name
    by = {i["name"]: i for i in data_of(listed)["saved_searches"]}
    assert by["Nov batch"]["search"] == "skill a private tag" and by["Nov batch"]["matches"] == 0
    assert by["Hold list"]["search"] == "python, skill a private tag" and by["Hold list"]["matches"] == 3
    assert "a private tag" in by["Kara list"]["search"] and by["Kara list"]["matches"] == 0
    assert all(i["app_only_filter"] for i in by.values())
    for name, people in (("Nov batch", set()), ("Hold list", {"Pat Hold", "Sam Plain", "Kara Lee"}),
                         ("Kara list", set())):
        res = call(s, "run_saved_search", name_or_id=name)
        ran = dump(res)
        assert "sourced-nov" not in ran and "private-hold" not in ran and "kara-only" not in ran
        assert "skill a private tag" in ran and "only be used in the app window" in ran
        assert {r["name"] for r in data_of(res)["results"]} == people


def test_saved_search_count_matches_opening_it_wherever_it_was_counted_first(store):
    pat, kara = private_world(store)
    # counted first outside the app window (as the AI app's server does), then shown on Today
    assert {r["name"]: r["count"] for r in store.list_saved_searches(counts=True)} == {
        "Nov batch": 1, "Hold list": 1, "Kara list": 1}
    c = local_client(store)
    today = c.get("/").text
    assert re.search(r'Nov batch <span class="fine">1 person', today)
    nov = next(r for r in store.list_saved_searches() if r["name"] == "Nov batch")
    opened = c.get(f"/saved-searches/{nov['id']}", follow_redirects=True).text
    assert "Pat Hold" in opened and "Sam Plain" not in opened


def test_a_search_the_ai_saved_does_not_find_private_tags_for_it(store):
    pat, kara = private_world(store)
    s = build_server(store)
    call(s, "save_search", name="AI guess", tag="sourced-nov")
    ran = dump(call(s, "run_saved_search", name_or_id="AI guess"))
    assert "Pat Hold" not in ran and "sourced-nov" not in ran


def test_shared_files_never_name_a_private_tag_highlight(store):
    pat, kara = private_world(store)
    c = local_client(store)
    res = c.post("/candidates/share", data={"ids": f"{pat},{kara}", "hl": "kara-only:red,python:yellow"})
    about = {r[0]: r[1] for r in read_xlsx(res.content)["About this file"]["rows"][1:] if len(r) > 1}
    assert about["Highlighted picks"] == "python (yellow)"
    assert b"kara-only" not in res.content
    only = c.post("/candidates/share", data={"ids": f"{pat},{kara}", "hl": "kara-only:red"})
    rows = read_xlsx(only.content)["About this file"]["rows"]
    assert not any(r and r[0] == "Highlighted picks" for r in rows) and b"kara-only" not in only.content
    page = c.get(f"/candidates/share?ids={pat},{kara}&hl=kara-only:red,python:yellow").text
    assert "Matched picks column: python (yellow)." in page


# ------------------------------------------------------------------ 3. advanced search "Open in table"
def test_open_in_table_keeps_every_advanced_search_filter(store):
    for i in range(3):
        store.add_candidate(name=f"Rec Ruiter{i}", current_title="Technical Recruiter", location="Brooklyn, NY",
                            tags="python, sourcing")
    for i in range(4):
        store.add_candidate(name=f"Eng Ineer{i}", current_title="Software Engineer", location="Brooklyn, NY",
                            tags="python")
    c = local_client(store)
    for query in ("title=recruiter", "q=python&title=recruiter&location=brooklyn&tag=sourcing"):
        for headers in ({}, {"HX-Request": "true", "HX-Target": "results"}):
            html = c.get(f"/search?{query}", headers=headers).text
            assert "3 people match" in html
            link = unescape(re.search(r'href="(/candidates\?[^"]*)" id="open-in-table"', html).group(1))
            got = parse_qs(urlsplit(link).query)
            for k, v in parse_qs(query).items():
                assert got.get(k) == v, (k, link)
            table = c.get(link).text
            assert "Rec Ruiter0" in table and "Eng Ineer0" not in table
