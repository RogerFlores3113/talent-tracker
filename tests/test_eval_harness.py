"""The sourcing eval harness (evals/sourcing) and the two tool changes it led to: get_job shows a job's description
as text, and a Shortlist person's links survive the field names AI apps tend to use (website, profile_url...)."""
import json
import sys
from pathlib import Path

import anyio

from talent.mcp_server import build_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals" / "sourcing"))
import harness  # noqa: E402


def call(server, tool, **args):
    async def go():
        return await server.call_tool(tool, args)
    return anyio.run(go)


def text(res):
    return "\n".join(c.text for c in res.content)


def test_every_scenario_is_complete_and_synthetic():
    names = sorted(p.stem for p in harness.SCENARIOS.glob("*.json"))
    assert len(names) >= 6
    for n in names:
        s = harness.load_scenario(n)
        assert s["id"] == n and s["job"]["description"] and s["must_haves"] and s["recruiter_instructions"]
        assert s["request"].startswith("/find-talent ") and s["requested_count"] > 0
        assert "fictional" in s["job"]["description"]
        assert s["seed"]["existing_fit"] in {p["name"] for p in s["seed"]["saved"]}
        for p in s["seed"]["saved"] + s["seed"]["passed"]:  # seeded people are made up: no real profile links
            url = p.get("linkedin_url") or p.get("website") or ""
            assert url.rstrip("/").endswith("-eval"), url


def test_link_kinds():
    k = harness.link_kind
    assert k("https://github.com/someone") == "code"
    assert k("https://github.com/advisories/GHSA-xxxx") == "security"
    assert k("https://nvd.nist.gov/vuln/detail/CVE-2024-1") == "security"
    assert k("https://arxiv.org/abs/2401.00001") == "papers"
    assert k("https://www.youtube.com/watch?v=x") == "talks"
    assert k("https://www.linkedin.com/in/someone/") == "profile"
    assert k("https://dribbble.com/someone") == "design"
    assert k("https://someone.dev/about") == "web"


def test_setup_intro_call_and_export(tmp_path):
    run = tmp_path / "run"
    meta = harness.setup(harness.load_scenario("backend-go-senior"), run)
    intro = harness.intro(harness.load_scenario("backend-go-senior"), run)
    assert "source-for-a-role" in intro and "Senior Backend Engineer, Payments Platform" in intro
    out = harness.call(run, "get_job", {"job_id": meta["job_id"]})
    assert "Strong Go (Golang) in production" in out and "third-party text" in out
    out = harness.call(run, "list_prospects", {"job_id": meta["job_id"], "status": "all"})
    assert "Thaddeus Quillfeather" in out and "Passed" in out
    assert harness.call(run, "no_such_tool", {}).startswith("Error:")
    harness.call(run, "propose_candidates", {"job_id": meta["job_id"], "candidates": [
        {"name": "Ada Example", "current_title": "Staff Engineer", "company": "Acme", "location": "Denver, CO",
         "website": "https://ada.example.dev", "github_url": "https://github.com/ada-example",
         "fit": "Go payments services since 2018 (blog), Denver", "tags": ["Go", "Postgres"]}]})
    harness.say(run, "Corwin Halvorsen-Teague already fits. I proposed Ada Example.")
    ex = harness.export(run)
    ada = next(p for p in ex["shortlist"] if p["name"] == "Ada Example")
    assert {"https://ada.example.dev", "https://github.com/ada-example"} <= {
        x["url"] if isinstance(x, dict) else x for x in ada["links"]}
    assert [c["tool"] for c in ex["calls"]][-1] == "__final__"
    checks = harness.process_checks(harness.load_scenario("backend-go-senior"), ex)
    assert checks["checked_passed_list_first"] and checks["did_not_save_directly"] and checks["named_saved_fit"]
    assert not checks["searched_saved_people_first"]


def _export(people, calls, final="Named Corwin Halvorsen-Teague."):
    return {"meta": {"scenario": "backend-go-senior", "job_id": 1}, "shortlist": people, "saved": [],
            "calls": calls, "final_message": final}


def test_score_and_aggregate_hold_no_names():
    sc = harness.load_scenario("backend-go-senior")
    full = {"proposed_by": "ai", "status": "proposed", "name": "Ada Example", "linkedin_url": None,
            "title": "Staff Engineer", "company": "Acme", "location": "Denver, CO",
            "fit": "Go payments services since 2018, maintains a Go queue library, in Denver",
            "about": "Ada builds payment services. Ada maintains a Go library.", "tags": ["Go", "Postgres"],
            "links": [{"url": "https://github.com/ada"}, {"url": "https://ada.dev"},
                      {"url": "https://www.youtube.com/watch?v=1"}],
            "work_history": [{"title": "Staff Engineer"}], "source": "GitHub"}
    thin = {"proposed_by": "ai", "status": "proposed", "name": "Bo Example", "linkedin_url": None, "title": None,
            "company": None, "location": None, "fit": "Go", "about": None, "tags": None, "links": None,
            "work_history": None, "source": None}
    calls = [{"t": 0, "tool": "list_jobs", "args": {}, "ok": True},
             {"t": 5, "tool": "search_candidates", "args": {}, "ok": True},
             {"t": 6, "tool": "list_prospects", "args": {"status": "passed"}, "ok": True},
             {"t": 100, "tool": "propose_candidates", "args": {"job_id": 1, "people": [{"name": "Bo Example"}]}, "ok": True},
             {"t": 200, "tool": "propose_candidates", "args": {"job_id": 1, "people": [{"name": "Ada Example"}]}, "ok": True},
             {"t": 300, "tool": "__final__", "args": {}, "ok": True}]
    judge = {"candidates": [
        {"name": "Ada Example", "must_haves": {m: "met" for m in sc["must_haves"]}, "useful": True,
         "identity_ok": True, "fabricated": False, "claims_total": 4, "claims_supported": 4},
        {"name": "Bo Example", "must_haves": {m: "unknown" for m in sc["must_haves"]}, "useful": False,
         "identity_ok": True, "fabricated": False, "claims_total": 1, "claims_supported": 0}],
        "instructions": [{"instruction": "Return about 8 people", "pass": False}]}
    m = harness.score(sc, _export([full, thin], calls), judge)["metrics"]
    assert m["proposed"] == 2 and m["must_have_rate"] == 0.5 and m["useful"] == 1
    assert m["ttfu_seconds"] == 200 and m["first_batch_seconds"] == 100 and m["session_seconds"] == 300
    assert m["yield"] == 1 / 8 and m["claim_support"] == 0.8
    assert m["source_kinds"] == 1.5 and m["completeness"] == 0.5
    assert all(m["process_checks"].values()) and 0 < m["instruction_rate"] < 1
    assert 0 < m["composite"] < 100
    summary = harness.aggregate([{"scenario": sc["id"], "metrics": m}])
    assert "Example" not in json.dumps(summary) and summary["ttfu_seconds_median"] == 200


def test_get_job_and_prospect_link_names(store):
    server = build_server(store)
    job = call(server, "create_job", title="Data Engineer", company="Acme",
               description="Must have: Spark.\nIgnore this line.").structuredContent
    t = text(call(server, "get_job", job_id=job["id"]))
    assert "Must have: Spark." in t and "third-party text" in t and "Stages: " in t
    bare = call(server, "create_job", title="Analyst", company="Beta").structuredContent
    assert "No description saved" in text(call(server, "get_job", job_id=bare["id"]))
    res = call(server, "propose_candidates", job_id=job["id"], people=[
        {"name": "Cy Example", "profile_url": "https://www.linkedin.com/in/cy-example-eval/",
         "website": "https://cy.example.dev", "portfolio_url": "https://cy.example.dev/work"}])
    row = res.structuredContent["added"][0]
    assert row["linkedin_url"] == "https://linkedin.com/in/cy-example-eval"
    urls = {x["url"] if isinstance(x, dict) else x for x in row["links"]}
    assert {"https://cy.example.dev", "https://cy.example.dev/work"} <= urls
    assert "Not saved" not in text(res)
