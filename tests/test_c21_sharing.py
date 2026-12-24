"""Cycle 21 sharing fixes: every line of a client update (interview results, coming-up interviews, moves) names only
people it lists as in process, so nobody rejected, withdrawn, held on an AI move out, or sitting in a stage the update
leaves out is named in it; the Share file's notes are the picked job's only, with contact details taken out unless
asked for, and an About sheet that says so truly; and private tag names written in a note never reach a write-up, a
Share file or a CSV that may be sent on."""
from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import UTC, datetime, timedelta

import anyio
from conftest import local_client
from mcp.types import CallToolResult
from test_c13_c import read_xlsx

from talent import actions, chase, reports, xlsx_export
from talent.mcp_server import build_server

STAGES = ["Sourced", "Screening", "Submitted to client", "Interview", "Hired", "Client passed", "Withdrawn"]


def call(server, tool, **args):
    async def go():
        return await server.call_tool(tool, args)
    return anyio.run(go)


def text(result):
    content = result.content if isinstance(result, CallToolResult) else result[0]
    return "\n".join(c.text for c in content)


def _when(hours: float) -> str:
    return (datetime.now(UTC) + timedelta(hours=hours)).replace(microsecond=0).isoformat()


def _past_result(store, cid, job_id, outcome, hours_ago=5):
    iv = store.log(cid, "interview", "Onsite", at=_when(-hours_ago), job_id=job_id)
    store.update_interview(iv["id"], outcome=outcome)
    return iv


def _ai_move(store, cid, job_id, stage):
    before = store._row("SELECT stage FROM applications WHERE candidate_id = ? AND job_id = ?", (cid, job_id))["stage"]
    store.move_stage(cid, job_id, stage, by="ai")
    store.mark_ai_stage(cid, job_id, before)


def _acme(store):
    """Product Designer at Acme Robotics: Kara in Interview (passed), Diego Client passed (said no), Emi Withdrawn
    (passed, after a move to Submitted this period), Jules moved to Withdrawn by the AI app and not reviewed."""
    job = store.add_job("Product Designer", "Acme Robotics", stages=STAGES)
    people = {}
    for name in ("Kara Lee", "Diego Ruiz", "Emi Sato", "Jules Ferrand"):
        people[name.split()[0].lower()] = c = store.add_candidate(name=name)
        store.add_to_pipeline(c["id"], job["id"], "Screening")
    for who in ("kara", "diego", "emi", "jules"):
        store.move_stage(people[who]["id"], job["id"], "Submitted to client")
        store.move_stage(people[who]["id"], job["id"], "Interview")
    _past_result(store, people["kara"]["id"], job["id"], "passed", 6)
    _past_result(store, people["diego"]["id"], job["id"], "no", 5)
    _past_result(store, people["emi"]["id"], job["id"], "passed", 4)
    _past_result(store, people["jules"]["id"], job["id"], "passed", 3)
    store.log(people["emi"]["id"], "interview", "Final round", at=_when(30), job_id=job["id"])  # still on her calendar
    store.move_stage(people["diego"]["id"], job["id"], "Client passed")
    store.move_stage(people["emi"]["id"], job["id"], "Withdrawn")
    _ai_move(store, people["jules"]["id"], job["id"], "Withdrawn")
    return job, people


def _client_texts(store):
    rep = reports.report(store, "acme-robotics")
    out = reports.report_text(rep)
    c = local_client(store)
    page = c.get("/clients/acme-robotics").text
    pre = page.split('id="report-text">')[1].split("</pre>")[0]
    desk = c.get("/clients/acme-robotics/desk").text
    mcp = call(build_server(store), "client_report", client="acme robotics")
    return rep, out, pre, page, desk, mcp


# ------------------------------------------------------------------ 1. out people are never named in a client update
def test_client_update_names_nobody_who_is_out_or_held_out(store):
    job, p = _acme(store)
    rep, out, pre, page, desk, mcp = _client_texts(store)
    assert "Interview results:" in out and "Kara Lee passed" in out
    for name in ("Diego", "Emi", "Jules"):
        assert name not in out, name
        assert name not in pre, name
        assert name not in desk.split('id="report-text">')[1].split("</pre>")[0] if 'id="report-text">' in desk else True
        assert name not in mcp.content[0].text, name
    # the mailto body on the client page is built from the same text
    for href in re.findall(r'href="(mailto:[^"]*)"', page):
        assert "Emi" not in href and "Diego" not in href and "Jules" not in href
    assert all(r["candidate_id"] == p["kara"]["id"] for r in rep["results"])
    assert all(u["candidate_id"] == p["kara"]["id"] for u in rep["upcoming"])
    # moves name only people still listed; the out ones are a count
    assert all(m["candidate_id"] == p["kara"]["id"] for m in rep["moves"] if m["group"] != "out")
    assert "- Out: " in out


# ------------------------------------------------------------------ 1b. a left-out stage stays out, interview or not
def _screened_with_interview(store):
    job = store.add_job("Staff Data Engineer", "Acme Corp", stages=STAGES)
    ana = store.add_candidate(name="Ana Shown")
    store.add_to_pipeline(ana["id"], job["id"], "Submitted to client")
    gina = store.add_candidate(name="Gina Unsubmitted")
    store.add_to_pipeline(gina["id"], job["id"], "Sourced")
    store.log(gina["id"], "interview", "Phone screen", at=_when(48), job_id=job["id"])
    _past_result(store, gina["id"], job["id"], "passed", 5)
    assert "Sourced" in actions.omitted_stages(store, job["id"])
    return job, ana, gina


def test_left_out_stage_with_an_interview_is_not_named_in_the_client_update(store):
    job, ana, gina = _screened_with_interview(store)
    rep = reports.report(store, "acme-corp")
    out = reports.report_text(rep)
    assert "Ana Shown" in out and "Gina" not in out
    assert rep["upcoming"] == [] and rep["results"] == []
    notes = " ".join(reports.recruiter_notes(rep))
    assert "Gina Unsubmitted (Sourced, Staff Data Engineer)" in notes and "Left out though an interview is booked" in notes
    mcp = call(build_server(store), "client_report", client="Acme Corp")
    assert "Gina" not in mcp.content[0].text
    assert all(u["candidate_id"] != gina["id"] for u in mcp.structuredContent["upcoming_interviews"])


def test_job_pipeline_leaves_them_out_and_its_note_says_so_truly(store):
    job, ana, gina = _screened_with_interview(store)
    status = actions.job_status_text(store, job["id"])
    assert "Ana Shown" in status and "Gina" not in status and "Sourced (" not in status
    res = call(build_server(store), "job_pipeline", job_id=job["id"])
    assert "Gina" not in res.content[0].text
    rest = "\n".join(c.text for c in res.content[1:])
    assert "Gina Unsubmitted" in rest and "leaves them out" in rest
    digest = actions.status_digest(store, "Acme Corp")
    assert "Gina" not in digest and "1 candidate in process" in digest
    assert "left out though an interview is booked: Gina Unsubmitted (Sourced)" in actions.hidden_note(store, job["id"])
    assert actions.company_rollup(store, "Acme Corp")[0]["active"] == 1


# ------------------------------------------------------------------ 2. Share file notes: this job's, contact out
def _two_clients(store):
    acme = store.add_job("Staff Data Engineer", "Acme Corp", stages=STAGES)
    bright = store.add_job("Product Designer", "Brightline", stages=STAGES)
    jordan = store.add_candidate(name="Jordan Lake")
    gina = store.add_candidate(name="Gina Goodfit")
    store.add_to_pipeline(jordan["id"], acme["id"], "Screening")
    store.add_to_pipeline(jordan["id"], bright["id"], "Screening")
    store.add_to_pipeline(gina["id"], acme["id"], "Screening")
    store.log(jordan["id"], "note", "Acme screen went well, strong SQL", at=_when(-3), job_id=acme["id"])
    store.log(jordan["id"], "note", "BRIGHTLINE ONLY: Jordan told Brightline he would take 160k", at=_when(-2),
              job_id=bright["id"])
    store.log(jordan["id"], "note", "PRIVATE no-job note", at=_when(-1))
    store.log(gina["id"], "note", "Gina prefers text on 737-555-0199 or gina.personal@gmail.com. Wants 150k.",
              at=_when(-1), job_id=acme["id"])
    return acme, bright, jordan, gina


def _post_share(store, ids, job_id, notes, contact=False):
    data = {"ids": ",".join(map(str, ids)), "job_id": str(job_id or ""), "notes": notes}
    if contact:
        data["include_contact"] = "1"
    r = local_client(store).post("/candidates/share", data=data)
    assert r.status_code == 200, r.text[:300]
    return read_xlsx(r.content)


def _notes_of(book):
    rows = book["Candidates"]["rows"]
    head = next(r for r in rows if "Name" in r)
    at = head.index("Notes")
    return {r[0]: (r[at] if at < len(r) else "") for r in rows[rows.index(head) + 1:]}


def _about(book):
    return {r[0]: r[1] for r in book["About this file"]["rows"] if len(r) > 1}


def test_share_latest_note_with_a_job_is_that_jobs_note_without_contact(store):
    acme, bright, jordan, gina = _two_clients(store)
    for mode in ("latest", "all"):
        book = _post_share(store, [jordan["id"], gina["id"]], acme["id"], mode)
        notes = _notes_of(book)
        assert "Acme screen went well" in notes["Jordan Lake"]
        assert "BRIGHTLINE" not in notes["Jordan Lake"] and "160k" not in notes["Jordan Lake"]
        assert "PRIVATE no-job" not in notes["Jordan Lake"]
        assert "737-555-0199" not in notes["Gina Goodfit"] and "gina.personal@gmail.com" not in notes["Gina Goodfit"]
        assert "(phone removed)" in notes["Gina Goodfit"] and "(email removed)" in notes["Gina Goodfit"]
        about = _about(book)
        assert "email and phone" in about["Left out"]
        assert about["Notes"] == "Only notes on Staff Data Engineer"
        assert "notes" in about["Contact details"] and "notes are taken out" in about["Copied as written"]


def test_share_notes_with_email_and_phone_keep_them(store):
    acme, bright, jordan, gina = _two_clients(store)
    notes = _notes_of(_post_share(store, [gina["id"]], acme["id"], "latest", contact=True))
    assert "737-555-0199" in notes["Gina Goodfit"] and "gina.personal@gmail.com" in notes["Gina Goodfit"]


def test_share_notes_with_no_job_say_they_come_from_every_job(store):
    acme, bright, jordan, gina = _two_clients(store)
    book = _post_share(store, [jordan["id"], gina["id"]], None, "latest")
    notes = _notes_of(book)
    assert notes["Jordan Lake"] == "PRIVATE no-job note"  # the newest of any job, as the About sheet says
    assert "737-555-0199" not in notes["Gina Goodfit"]
    about = _about(book)
    assert about["Notes"].startswith("From every job") and "email and phone" in about["Left out"]
    html = local_client(store).get(f"/candidates/share?ids={jordan['id']},{gina['id']}&notes=latest").text
    assert "No job is picked, so notes from every job go in" in html


def test_share_page_preview_shows_the_picked_jobs_note(store):
    acme, bright, jordan, gina = _two_clients(store)
    html = local_client(store).get(f"/candidates/share?ids={jordan['id']},{gina['id']}&job={acme['id']}&notes=latest").text
    shown = re.findall(r'<p class="pv-note" data-note data-job="([^"]*)" data-mode="([^"]*)" data-contact="([^"]*)"\s*>(.*?)</p>',
                       html, re.S)
    assert shown, "a visible note preview"
    for job_key, mode, way, body in shown:
        assert (job_key, mode, way) == (str(acme["id"]), "latest", "plain")
        assert "BRIGHTLINE" not in body and "737-555-0199" not in body
    assert any("Acme screen went well" in b for *_, b in shown)
    preview = xlsx_export.note_preview(store, [jordan["id"]])
    assert "BRIGHTLINE" in preview[jordan["id"]][""]["latest"] or "PRIVATE" in preview[jordan["id"]][""]["latest"]
    assert "BRIGHTLINE" not in preview[jordan["id"]][str(acme["id"])]["all"]


def test_share_workbook_for_a_job_the_chat_export_uses_filters_notes(store):
    acme, bright, jordan, gina = _two_clients(store)
    data, _, _ = xlsx_export.share_workbook(store, [jordan["id"], gina["id"]], job_id=acme["id"], notes="all")
    notes = _notes_of(read_xlsx(data))
    assert "BRIGHTLINE" not in notes["Jordan Lake"] and "737-555-0199" not in notes["Gina Goodfit"]


# ------------------------------------------------------------------ 3. private tag names in notes never go out
def _maya(store):
    job = store.add_job("Backend Engineer", "Acme Corp", stages=STAGES)
    maya = store.add_candidate(name="Maya Chen", private_tags="PRIVATE-TAG, dnc-relocating-spouse")
    store.add_to_pipeline(maya["id"], job["id"], "Screening")
    store.log(maya["id"], "note", "Wants comp 220k base. Has private-tag and DNC-Relocating-Spouse concerns.",
              job_id=job["id"])
    return job, maya


def _no_tags(s: str) -> bool:
    low = s.lower()
    return "private-tag" not in low and "dnc-relocating-spouse" not in low


def test_write_up_notes_drop_private_tag_names(store):
    job, maya = _maya(store)
    w = chase.writeup(store, maya["id"], job["id"], include_notes=True)
    assert "From my screen:" in w["body"] and "(private tag removed)" in w["body"] and _no_tags(w["body"])
    page = local_client(store).get(f"/jobs/{job['id']}/submit/{maya['id']}?notes=1").text
    assert "Wants comp" in page and _no_tags(page.split("<textarea", 1)[-1].split("</textarea>", 1)[0])
    res = call(build_server(store), "submit_to_client", candidate_id=maya["id"], job_id=job["id"], include_notes=True)
    assert _no_tags(text(res)) and _no_tags(repr(res.structuredContent))


def test_share_file_and_csv_notes_drop_private_tag_names(store):
    job, maya = _maya(store)
    for mode in ("latest", "all"):
        for job_id in (job["id"], None):
            notes = _notes_of(_post_share(store, [maya["id"]], job_id, mode))
            assert "Wants comp" in notes["Maya Chen"] and _no_tags(notes["Maya Chen"]), (mode, job_id)
    assert _no_tags(str(xlsx_export.note_preview(store, [maya["id"]])))
    raw = xlsx_export.csv_in_order(store, [maya["id"]], include_notes=True).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(raw)))
    at = rows[0].index("Notes")
    assert "Wants comp" in rows[1][at] and _no_tags(rows[1][at])


def test_a_private_tag_word_that_is_a_skill_elsewhere_stays_in_the_note(store):
    """private_names leaves out a tag that is also somebody's ordinary skill: that word is shown as a skill anyway."""
    job, maya = _maya(store)
    store.add_candidate(name="Lena Skill", tags="Leadership")
    store.update_candidate(maya["id"], private_tags="PRIVATE-TAG, dnc-relocating-spouse, Leadership")
    store.log(maya["id"], "note", "Strong Leadership in the screen", job_id=job["id"])
    w = chase.writeup(store, maya["id"], job["id"], include_notes=True)
    assert "Strong Leadership in the screen" in w["body"] and _no_tags(w["body"])


def test_xlsx_text_never_holds_the_other_clients_note(store):
    acme, bright, jordan, gina = _two_clients(store)
    r = local_client(store).post("/candidates/share", data={"ids": f"{jordan['id']}", "job_id": str(acme["id"]),
                                                            "notes": "all"})
    z = zipfile.ZipFile(io.BytesIO(r.content))
    blob = "\n".join(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xml"))
    assert "BRIGHTLINE" not in blob and "160k" not in blob
