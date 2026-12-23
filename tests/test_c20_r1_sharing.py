"""Cycle 20 round 1 sharing fixes: client-facing interview lines show only the time and a neutral round name, an
unreviewed AI move out keeps the person out of the client update and its files, each hiring manager's section on the
client page exports only that manager's people, and the write-up's notes are this job's only, with contact details
taken out."""
from __future__ import annotations

import csv
import io
import zipfile
from datetime import datetime, timedelta, timezone

import anyio
import pytest
from conftest import local_client
from mcp.types import CallToolResult

from talent import actions, chase, reports
from talent.mcp_server import build_server

STAGES = ["Sourced", "Screening", "Submitted to client", "Interview", "Hired", "Rejected", "Withdrawn"]
LEAK = "Onsite. Cell 737-555-0199, wants 150k"


def call(server, tool, **args):
    async def go():
        return await server.call_tool(tool, args)
    return anyio.run(go)


def text(result):
    content = result.content if isinstance(result, CallToolResult) else result[0]
    return "\n".join(c.text for c in content)


def _xlsx_text(data: bytes) -> str:
    """Every XML part of a workbook as one text, to look for names in."""
    z = zipfile.ZipFile(io.BytesIO(data))
    return "\n".join(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xml"))


def _soon(days=2, hours=0):
    return (datetime.now(timezone.utc) + timedelta(days=days, hours=hours)).replace(microsecond=0).isoformat()


def _ai_move(store, cid, job_id, stage):
    before = store._row("SELECT stage FROM applications WHERE candidate_id = ? AND job_id = ?", (cid, job_id))["stage"]
    store.move_stage(cid, job_id, stage, by="ai")
    store.mark_ai_stage(cid, job_id, before)
    return store._row("SELECT id FROM ai_actions ORDER BY id DESC LIMIT 1")["id"]


# ------------------------------------------------------------------ 1. interview free text never reaches the client
@pytest.mark.parametrize("summary,shown", [
    ("Onsite", "Onsite"), ("  final ROUND. ", "Final Round"), ("hiring manager!", "Hiring Manager"),
    ("on-site", "On-Site"), ("System design:", "System Design"), ("references", "References"),
    ("Onsite: system design", "Onsite"), ("Onsite. Cell 737: wants 150k", "Interview"),
    (LEAK, "Interview"), ("Final round with Pat. Jordan has a competing offer at 190", "Interview"),
    ("", "Interview"), (None, "Interview"),
])
def test_client_round_is_a_listed_round_name_or_interview(summary, shown):
    assert actions.client_round(summary) == shown
    assert actions.client_round({"body": summary}) == shown


def _gina(store, summary=LEAK):
    job = store.add_job("Staff Data Engineer", "Acme Corp", stages=STAGES)
    gina = store.add_candidate(name="Gina Goodfit")
    store.add_to_pipeline(gina["id"], job["id"], "Interview")
    store.log(gina["id"], "interview", summary, at=_soon(), job_id=job["id"])
    return job, gina


def test_client_report_text_shows_only_time_and_round(store):
    job, gina = _gina(store)
    rep = reports.report(store, "acme-corp")
    out = reports.report_text(rep)
    assert "Upcoming interviews:" in out
    line = next(x for x in out.splitlines() if "Gina Goodfit (Staff Data Engineer)" in x and x.startswith("- "))
    assert line.endswith(", Interview")
    assert "737" not in out and "150k" not in out and "Cell" not in out
    tool = text(call(build_server(store), "client_report", client="Acme Corp"))
    paste = tool.split("(Candidate-provided text")[0]
    assert "737-555-0199" not in paste and "150k" not in paste and "Gina Goodfit" in paste


def test_a_standard_round_name_is_kept_title_cased(store):
    _gina(store, summary="final round")
    out = reports.report_text(reports.report(store, "acme-corp"))
    assert "(Staff Data Engineer), Final Round" in out


def test_job_pipeline_and_status_digest_show_only_time_and_round(store):
    job, gina = _gina(store)
    server = build_server(store)
    for out in (text(call(server, "job_pipeline", job_id=job["id"])),
                text(call(server, "status_digest")),
                actions.status_digest(store)):
        assert "Next interviews:" in out
        assert "737-555-0199" not in out and "150k" not in out
        line = next(x for x in out.splitlines() if x.startswith("- Gina Goodfit:"))
        assert line.endswith("(Interview)")


def test_status_update_drops_the_interviewer_and_keeps_a_listed_round(store):
    job, gina = _gina(store, summary="Onsite")
    with store._conn:
        store._conn.execute("UPDATE timeline SET data = ? WHERE kind = 'interview'", ('{"interviewer": "Priya Raman"}',))
    out = actions.status_digest(store)
    line = next(x for x in out.splitlines() if x.startswith("- Gina Goodfit:"))
    assert line.endswith("(Onsite)") and "Priya" not in line


def test_status_update_loop_lists_round_names_only(store):
    job = store.add_job("Staff Data Engineer", "Acme Corp", stages=STAGES)
    gina = store.add_candidate(name="Gina Goodfit")
    store.add_to_pipeline(gina["id"], job["id"], "Interview")
    store.log(gina["id"], "interview", "Coding", at=_soon(hours=0), job_id=job["id"])
    store.log(gina["id"], "interview", "Systems. Call her cell 737-555-0199", at=_soon(hours=1), job_id=job["id"])
    out = actions.status_digest(store)
    assert "737" not in out
    line = next(x for x in out.splitlines() if x.startswith("- Gina Goodfit:"))
    assert "Coding" in line and "Interview" in line


def test_interview_result_line_shows_round_not_summary(store):
    job = store.add_job("Staff Data Engineer", "Acme Corp", stages=STAGES)
    gina = store.add_candidate(name="Gina Goodfit")
    store.add_to_pipeline(gina["id"], job["id"], "Interview")
    past = (datetime.now(timezone.utc) - timedelta(hours=5)).replace(microsecond=0).isoformat()
    iv = store.log(gina["id"], "interview", LEAK, at=past, job_id=job["id"])
    store.update_interview(iv["id"], outcome="passed")
    lines = actions.interview_result_lines(store, job["id"])
    assert lines == [lines[0]] and "passed the interview" in lines[0]
    assert all("737" not in x and "150k" not in x for x in lines)
    out = reports.report_text(reports.report(store, "acme-corp"))
    assert "Interview results:" in out and "737" not in out and "150k" not in out


def test_client_page_update_text_has_no_interview_free_text_but_recruiter_side_does(store):
    _gina(store)
    body = local_client(store).get("/clients/acme-corp").text
    pre = body.split('id="report-text">')[1].split("</pre>")[0]
    assert "737-555-0199" not in pre and "150k" not in pre and "Gina Goodfit" in pre
    # The recruiter-only Coming up panel (never printed, never copied) keeps the full label.
    assert "737-555-0199" in body.split('id="report-text">')[1].split("</pre>", 1)[1]


# ------------------------------------------------------------------ 2. a pending AI move out is out for the client
def _beta(store):
    job = store.add_job("Data Engineer", "Beta Co", stages=STAGES)
    paula = store.add_candidate(name="Paula Pass")["id"]
    ron = store.add_candidate(name="Ron Reject")["id"]
    store.add_to_pipeline(paula, job["id"], "Interview")
    store.add_to_pipeline(ron, job["id"], "Interview")
    return job, paula, ron


@pytest.mark.parametrize("stage", ["Rejected", "Withdrawn"])
def test_unreviewed_ai_move_out_is_not_listed_in_process(store, stage):
    job, paula, ron = _beta(store)
    _ai_move(store, ron, job["id"], stage)
    rep = reports.report(store, "beta-co")
    out = reports.report_text(rep)
    assert "Ron Reject" not in out and "Paula Pass" in out
    assert "In process now: 1" in out
    assert [m["name"] for m in rep["held"]] == ["Ron Reject"]
    note = reports.recruiter_notes(rep)[0]
    assert note.startswith('(1 held back, review first) "Ron Reject"') and "leaves it out" in note
    assert "in process" in note
    for with_out in (False, True):
        assert "Ron Reject" not in reports.pipeline_csv(rep, with_out=with_out)
        assert all("Ron Reject" not in r for r in reports.pipeline_table(rep, with_out=with_out, typed=True)[1])


def test_unreviewed_ai_move_out_stays_out_of_mcp_client_report_and_web_files(store):
    job, paula, ron = _beta(store)
    _ai_move(store, ron, job["id"], "Rejected")
    tool = text(call(build_server(store), "client_report", client="Beta Co"))
    paste = tool.split("(Candidate-provided text")[0]
    assert "Ron Reject" not in paste and "Paula Pass" in paste
    c = local_client(store)
    body = c.get("/clients/beta-co").text
    pre = body.split('id="report-text">')[1].split("</pre>")[0]
    assert "Ron Reject" not in pre
    for url in ("/clients/beta-co/pipeline.csv", "/clients/beta-co/pipeline.csv?out=1"):
        r = c.get(url)
        assert r.status_code == 200 and "Ron Reject" not in r.text and "Paula Pass" in r.text
    cells = _xlsx_text(c.get("/clients/beta-co/pipeline.xlsx").content)
    assert "Paula Pass" in cells and "Ron Reject" not in cells


def test_reviewing_the_move_out_lets_it_into_the_update(store):
    job, paula, ron = _beta(store)
    aid = _ai_move(store, ron, job["id"], "Rejected")
    reports.mark_ai_reviewed(store, [aid])
    rep = reports.report(store, "beta-co")
    assert rep["held"] == [] and "Ron Reject" in reports.pipeline_csv(rep, with_out=True)


def test_an_unreviewed_ai_hire_still_reads_at_the_old_stage(store):
    job, paula, ron = _beta(store)
    _ai_move(store, paula, job["id"], "Hired")
    rep = reports.report(store, "beta-co")
    out = reports.report_text(rep)
    assert "Paula Pass" in out and "Paula Pass to Hired" not in out
    assert "in process either" not in reports.recruiter_notes(rep)[0]


# ------------------------------------------------------------------ 3. each manager's section exports only theirs
def _two_managers(store):
    pd = store.add_job("Product Designer", "Acme Robotics", stages=STAGES, hiring_manager="Marcus Lee")
    pe = store.add_job("Platform Engineer", "Acme Robotics", stages=STAGES, hiring_manager="Dana Reyes")
    kara = store.add_candidate(name="Kara Marcusjob")["id"]
    diego = store.add_candidate(name="Diego Passed")["id"]
    omar = store.add_candidate(name="Omar Danajob")["id"]
    emi = store.add_candidate(name="Emi Danaout")["id"]
    store.add_to_pipeline(kara, pd["id"], "Submitted to client")
    store.add_to_pipeline(diego, pd["id"], "Rejected")
    store.add_to_pipeline(omar, pe["id"], "Interview")
    store.add_to_pipeline(emi, pe["id"], "Withdrawn")
    return pd, pe


def test_each_manager_section_has_its_own_export_menu_carrying_that_manager(store):
    _two_managers(store)
    body = local_client(store).get("/clients/acme-robotics").text
    assert body.count('aria-label="Export this update for ') == 2
    assert 'aria-label="Export this update for Dana Reyes"' in body
    assert 'aria-label="Export this update for Marcus Lee"' in body
    assert "pipeline.csv?since=&amp;until=&amp;manager=dana+reyes" in body
    assert "pipeline.xlsx?since=&amp;until=&amp;manager=marcus+lee" in body
    assert "pipeline.csv?since=&amp;until=&amp;manager=marcus+lee&amp;out=1" in body
    # No unlabelled whole-client export is left on a split page.
    assert "pipeline.csv?since=&amp;until=\"" not in body and "pipeline.xlsx?since=&amp;until=\"" not in body
    # Print prints that section alone.
    assert body.count("data-print-part=") == 2
    assert 'id="report-part-1"' in body and 'id="report-part-2"' in body
    assert 'data-print-part="report-part-1"' in body and 'data-print-part="report-part-2"' in body


def test_manager_files_hold_only_that_managers_jobs(store):
    _two_managers(store)
    c = local_client(store)
    dana = c.get("/clients/acme-robotics/pipeline.csv?manager=dana+reyes").text
    assert "Omar Danajob" in dana and "Kara Marcusjob" not in dana and "Product Designer" not in dana
    dana_out = c.get("/clients/acme-robotics/pipeline.csv?manager=dana+reyes&out=1").text
    assert "Emi Danaout" in dana_out and "Diego Passed" not in dana_out and "Kara Marcusjob" not in dana_out
    marcus_out = c.get("/clients/acme-robotics/pipeline.csv?manager=marcus+lee&out=1").text
    assert "Diego Passed" in marcus_out and "Kara Marcusjob" in marcus_out
    assert "Omar Danajob" not in marcus_out and "Emi Danaout" not in marcus_out
    rows = list(csv.reader(io.StringIO(marcus_out)))
    assert {r[0] for r in rows[1:]} == {"Product Designer"}
    r = c.get("/clients/acme-robotics/pipeline.xlsx?manager=marcus+lee")
    assert "marcus-lee" in r.headers["content-disposition"]
    cells = _xlsx_text(r.content)
    assert "Kara Marcusjob" in cells and "Omar Danajob" not in cells and "Marcus Lee" in cells


def test_one_section_page_keeps_one_plain_export(store):
    job, paula, ron = _beta(store)
    body = local_client(store).get("/clients/beta-co").text
    assert body.count('aria-label="Export this update"') == 1
    assert "data-print-part" not in body and "manager=" not in body.split('aria-label="Export this update"')[1][:600]


def test_print_stylesheet_and_script_support_one_section():
    from pathlib import Path

    import talent
    static = Path(talent.__file__).parent / "static"
    css = (static / "style.css").read_text(encoding="utf-8")
    js = (static / "app.js").read_text(encoding="utf-8")
    assert "body.print-one .report-part:not(.print-this)" in css
    assert "printPart" in js and "afterprint" in js


# ------------------------------------------------------------------ 4. write-up notes: this job's, contact stripped
def _dana_notes(store):
    job = store.add_job("Staff Data Engineer", "Acme Corp", stages=STAGES)
    gina = store.add_candidate(name="Gina Goodfit")
    store.add_to_pipeline(gina["id"], job["id"], "Screening")
    store.log(gina["id"], "call", "Screen call. Best reached on cell 737-555-0199 or gina.personal@gmail.com "
                                  "after 6pm. Strong Spark.", job_id=job["id"])
    store.log(gina["id"], "note", "PRIVATE: also interviewing at Globex, do not tell the client", job_id=None)
    return job, gina


def test_writeup_notes_are_this_jobs_only_with_contact_taken_out(store):
    job, gina = _dana_notes(store)
    w = chase.writeup(store, gina["id"], job["id"], include_notes=True)
    assert "Strong Spark" in w["body"] and "From my screen:" in w["body"]
    assert "737-555-0199" not in w["body"] and "gina.personal@gmail.com" not in w["body"]
    assert "(phone removed)" in w["body"] and "(email removed)" in w["body"]
    assert "Globex" not in w["body"] and "PRIVATE" not in w["body"]
    assert "your newest notes on this job" in w["included"]
    assert any("your notes" in x for x in w["left_out"])


def test_writeup_notes_keep_contact_when_contact_is_included(store):
    job, gina = _dana_notes(store)
    w = chase.writeup(store, gina["id"], job["id"], include_notes=True, include_contact=True)
    assert "737-555-0199" in w["body"] and "gina.personal@gmail.com" in w["body"] and "Globex" not in w["body"]


def test_a_job_less_note_alone_is_never_pasted(store):
    job = store.add_job("Staff Data Engineer", "Acme Corp", stages=STAGES)
    jordan = store.add_candidate(name="Jordan Ellis")
    store.add_to_pipeline(jordan["id"], job["id"], "Screening")
    store.log(jordan["id"], "note", "PRIVATE: competing offer at Globex", job_id=None)
    w = chase.writeup(store, jordan["id"], job["id"], include_notes=True)
    assert "Globex" not in w["body"] and "From my screen" not in w["body"]
    assert "your newest notes on this job" not in w["included"]


def test_mcp_submit_and_web_submit_page_strip_notes(store):
    job, gina = _dana_notes(store)
    out = text(call(build_server(store), "submit_to_client", candidate_id=gina["id"], job_id=job["id"],
                    include_notes=True))
    assert "Strong Spark" in out and "737-555-0199" not in out and "gina.personal" not in out and "Globex" not in out
    page = local_client(store).get(f"/jobs/{job['id']}/submit/{gina['id']}?notes=1").text
    assert "Strong Spark" in page and "737-555-0199" not in page and "gina.personal" not in page
    assert "Globex" not in page
