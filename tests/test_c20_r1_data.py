"""Cycle 20, round 1 data fixes (a 5,000-row ATS export panel).

1. Bulk "Move stage" on the Candidates page goes through bulkmove.move_many: hired, rejected and withdrawn people are
   skipped unless the recruiter ticks "Also move ...", a backup is saved, Changes has one row with one Undo, and
   undoing that move gives an earlier import its Undo back.
2. Merging duplicates keeps Hired over anything, a stage still in play over Rejected or Withdrawn, and the
   later-dated stage only when both have ended. The notice says which stage was kept and which dropped.
3. A semicolon, tab or pipe CSV with line breaks in its cells is read in its columns, not as one giant column.
4. One Windows-1252 line in a UTF-8 file is read as Windows text on that line only, and the import says so.
"""
from __future__ import annotations

import re

import pytest
from conftest import flash_of, local_client

from talent import backups, bulkmove, duplicates, importers, paths
from talent.store import Store


@pytest.fixture
def disk_store():
    """A store on the data folder's own file, like the app's, so backups and import Undo work as in the app."""
    s = Store(paths.db_path())
    yield s
    s.close()


def _job_with_people(store: Store) -> tuple[int, dict[str, int]]:
    job = store.add_job("Backend Engineer", company="Acme")["id"]
    ids = {}
    for name, stage in (("Cora Contacted", "Contacted"), ("Sam Screening", "Screening"), ("Hal Hired", "Hired"),
                        ("Rita Rejected", "Rejected"), ("Wally Withdrawn", "Withdrawn")):
        cid = store.add_candidate(name=name)["id"]
        store.add_to_pipeline(cid, job, stage)
        ids[stage] = cid
    return job, ids


def _stages(store: Store, job: int) -> dict[int, str]:
    return {r["candidate_id"]: r["stage"]
            for r in store._rows("SELECT candidate_id, stage FROM applications WHERE job_id = ?", (job,))}


# ------------------------------------------------------------ 1. bulk Move stage on Candidates
def test_candidates_bulk_move_leaves_hired_rejected_and_withdrawn_alone(store):
    job, ids = _job_with_people(store)
    c = local_client(store)
    r = c.post("/candidates/bulk", data={"action": "move", "job_id": str(job), "stage": "Interviewing",
                                         "candidate_ids": [str(i) for i in ids.values()]}, follow_redirects=False)
    note = flash_of(r, "notice")
    assert "Moved 2 people to Interviewing in Backend Engineer" in note
    assert "Skipped 3 people who are hired, rejected or withdrawn" in note
    assert "1 Hired" in note and "1 Rejected" in note and "1 Withdrawn" in note
    now = _stages(store, job)
    assert now[ids["Contacted"]] == now[ids["Screening"]] == "Interviewing"
    assert (now[ids["Hired"]], now[ids["Rejected"]], now[ids["Withdrawn"]]) == ("Hired", "Rejected", "Withdrawn")


def test_candidates_bulk_move_includes_ended_people_only_when_ticked(store):
    job, ids = _job_with_people(store)
    c = local_client(store)
    r = c.post("/candidates/bulk", data={"action": "move", "job_id": str(job), "stage": "Interviewing",
                                         "include_ended": "1", "candidate_ids": [str(i) for i in ids.values()]},
               follow_redirects=False)
    assert "Moved 5 people" in flash_of(r, "notice")
    assert set(_stages(store, job).values()) == {"Interviewing"}


def test_candidates_page_offers_the_include_ended_box(store):
    _job_with_people(store)
    r = local_client(store).get("/candidates")
    assert 'name="include_ended"' in r.text and "Also move hired, rejected and withdrawn people" in r.text


def test_candidates_bulk_move_takes_a_backup_and_has_one_undo_on_changes(store):
    job, ids = _job_with_people(store)
    c = local_client(store)
    r = c.post("/candidates/bulk", data={"action": "move", "job_id": str(job), "stage": "Offer",
                                         "candidate_ids": [str(i) for i in ids.values()]}, follow_redirects=False)
    assert "undo this move in one go under Changes" in flash_of(r, "notice")
    assert any(b["name"].startswith("before-bulk-move-") for b in backups.list_backups())
    made = bulkmove.batches(store)
    assert len(made) == 1 and len(made[0]["moves"]) == 2 and made[0]["skipped_ended"] == 3
    page = c.get("/changes").text
    assert "Moved 2 people to Offer in Backend Engineer" in page and f"/changes/bulk-move/{made[0]['id']}/undo" in page
    r = c.post(f"/changes/bulk-move/{made[0]['id']}/undo", follow_redirects=False)
    assert "2 people back" in flash_of(r, "notice")
    now = _stages(store, job)
    assert (now[ids["Contacted"]], now[ids["Screening"]]) == ("Contacted", "Screening")


def test_a_move_that_moves_nobody_takes_no_backup_and_no_batch(store):
    job, ids = _job_with_people(store)
    c = local_client(store)
    ended = [ids["Hired"], ids["Rejected"], ids["Withdrawn"]]
    r = c.post("/candidates/bulk", data={"action": "move", "job_id": str(job), "stage": "Screening",
                                         "candidate_ids": [str(i) for i in ended]}, follow_redirects=False)
    assert "Nobody moved" in flash_of(r, "notice") and "Skipped 3 people" in flash_of(r, "notice")
    assert not bulkmove.batches(store)
    assert not any(b["name"].startswith("before-bulk-move-") for b in backups.list_backups())


def test_the_job_table_move_still_moves_whoever_was_ticked(store):
    job, ids = _job_with_people(store)
    c = local_client(store)
    c.post(f"/jobs/{job}/move-many", data={"stage": "Offer", "candidate_ids": [str(ids["Rejected"])]})
    assert _stages(store, job)[ids["Rejected"]] == "Offer"


def _import_into_job(c) -> str:
    csv = b"Name,Job,Stage\nIda Import,Backend Engineer,Contacted\nHank Import,Backend Engineer,Hired\n"
    r = c.post("/import", files={"file": ("ats.csv", csv)})
    token = re.search(r'name="token" value="(\w+)"', r.text).group(1)
    r = c.post("/import/run", data={"token": token, "col0": "name", "col1": "job_title", "col2": "stage",
                                    "add_stages": "1", "move_stages": "1"})
    return re.search(r'name="backup" value="([^"]+)"', r.text).group(1)


def test_undoing_the_bulk_move_gives_the_import_its_undo_back(disk_store):
    s = disk_store
    c = local_client(s)
    name = _import_into_job(c)
    job = s._row("SELECT id FROM jobs WHERE title = 'Backend Engineer'")["id"]
    assert backups.import_undo_state(s, name) == "ok"
    everyone = [str(r["id"]) for r in s._rows("SELECT id FROM candidates")]
    c.post("/candidates/bulk", data={"action": "move", "job_id": str(job), "stage": "Screening",
                                     "select_all": "1", "candidate_ids": everyone})
    stages = sorted(_stages(s, job).values())
    assert stages == ["Hired", "Screening"]  # the hire was left alone
    assert backups.import_undo_state(s, name) == "changed"  # undoing the import now would lose the move
    bid = bulkmove.batches(s)[0]["id"]
    c.post(f"/changes/bulk-move/{bid}/undo")
    assert backups.import_undo_state(s, name) == "ok"
    r = c.post("/import/undo", data={"backup": name}, follow_redirects=False)
    assert "Undid the import" in flash_of(r) and s.count_candidates() == 0


def test_a_move_of_only_ended_people_leaves_the_import_undo_alone(disk_store):
    s = disk_store
    c = local_client(s)
    name = _import_into_job(c)
    job = s._row("SELECT id FROM jobs WHERE title = 'Backend Engineer'")["id"]
    hank = s._row("SELECT id FROM candidates WHERE name = 'Hank Import'")["id"]
    c.post("/candidates/bulk", data={"action": "move", "job_id": str(job), "stage": "Screening",
                                     "candidate_ids": [str(hank)]})
    assert _stages(s, job)[hank] == "Hired"
    assert backups.import_undo_state(s, name) == "ok"


def test_a_change_after_the_move_keeps_the_import_undo_refused(disk_store):
    s = disk_store
    c = local_client(s)
    name = _import_into_job(c)
    job = s._row("SELECT id FROM jobs WHERE title = 'Backend Engineer'")["id"]
    ida = s._row("SELECT id FROM candidates WHERE name = 'Ida Import'")["id"]
    c.post("/candidates/bulk", data={"action": "move", "job_id": str(job), "stage": "Screening",
                                     "candidate_ids": [str(ida)]})
    s.log(ida, "note", "Called them")  # something else happened after the move
    c.post(f"/changes/bulk-move/{bulkmove.batches(s)[0]['id']}/undo")
    assert backups.import_undo_state(s, name) == "changed"


# ------------------------------------------------------------ 2. merging keeps the right stage
def _pair_in_job(store: Store, keep_stage: str, other_stage: str, keep_at: str | None = None,
                 other_at: str | None = None) -> tuple[int, int, int]:
    job = store.add_job("Backend Engineer", company="Acme")["id"]
    keep = store.add_candidate(name="Hank Hired", current_company="Acme")["id"]
    other = store.add_candidate(name="Hank Hired", current_company="Acme")["id"]
    for cid, stage, at in ((keep, keep_stage, keep_at), (other, other_stage, other_at)):
        store.add_to_pipeline(cid, job, stage)
        if at:
            with store._lock, store._conn:
                store._conn.execute("UPDATE applications SET stage_changed_at = ? WHERE candidate_id = ? AND job_id = ?",
                                    (at, cid, job))
    return job, keep, other


def _stage_of(store: Store, cid: int, job: int) -> str:
    return store._row("SELECT stage FROM applications WHERE candidate_id = ? AND job_id = ?", (cid, job))["stage"]


@pytest.mark.parametrize("keep_stage,other_stage,want", [
    ("Rejected", "Hired", "Hired"), ("Hired", "Rejected", "Hired"),
    ("Withdrawn", "Hired", "Hired"), ("Hired", "Offer", "Hired"),
    ("Rejected", "Offer", "Offer"), ("Offer", "Withdrawn", "Offer"),
    ("Withdrawn", "Contacted", "Contacted"),
    ("Screening", "Interviewing", "Interviewing"), ("Interviewing", "Screening", "Interviewing"),
])
def test_merge_keeps_hired_then_the_active_stage(store, keep_stage, other_stage, want):
    job, keep, other = _pair_in_job(store, keep_stage, other_stage)
    cand = store.merge_candidates(keep, other, by="app")
    assert _stage_of(store, keep, job) == want
    assert cand["_merged"]["stages"] == [{"job": "Backend Engineer", "kept": want,
                                         "dropped": other_stage if want == keep_stage else keep_stage}]


@pytest.mark.parametrize("keep_at,other_at,want", [
    ("2026-01-01T10:00:00+00:00", "2026-03-01T10:00:00+00:00", "Withdrawn"),
    ("2026-03-01T10:00:00+00:00", "2026-01-01T10:00:00+00:00", "Rejected"),
])
def test_merge_of_two_ended_stages_keeps_the_later_one(store, keep_at, other_at, want):
    job, keep, other = _pair_in_job(store, "Rejected", "Withdrawn", keep_at, other_at)
    store.merge_candidates(keep, other, by="app")
    assert _stage_of(store, keep, job) == want


def test_merge_notice_and_timeline_say_which_stage_was_kept(store):
    job, keep, other = _pair_in_job(store, "Rejected", "Hired")
    r = local_client(store).post(f"/candidates/{keep}/merge/{other}", follow_redirects=False)
    note = flash_of(r, "notice")
    assert "In Backend Engineer, kept Hired and dropped Rejected" in note
    body = store._row("SELECT body FROM timeline WHERE candidate_id = ? AND kind = 'change' ORDER BY id DESC LIMIT 1",
                      (keep,))["body"]
    assert "kept Hired and dropped Rejected" in body


def test_same_stage_merge_says_nothing_about_stages(store):
    job, keep, other = _pair_in_job(store, "Screening", "Screening")
    cand = store.merge_candidates(keep, other, by="app")
    assert cand["_merged"]["stages"] == [] and _stage_of(store, keep, job) == "Screening"


def test_duplicates_group_merge_keeps_the_hire_and_says_so(store):
    job, keep, other = _pair_in_job(store, "Rejected", "Hired")
    res = duplicates.merge_cluster(store, keep, [other])
    assert res["merged"] == 1 and _stage_of(store, keep, job) == "Hired"
    assert res["stage_lines"] and "kept Hired and dropped Rejected" in res["stage_lines"][0]
    assert "kept Hired and dropped Rejected" in duplicates.stage_notice(res["stage_lines"])


def test_duplicates_page_group_merge_notice_names_the_kept_stage(store):
    job, keep, other = _pair_in_job(store, "Rejected", "Hired")
    group = next(g for g in duplicates.clusters(store) if set(g["ids"]) == {keep, other})
    k = group["key"]
    r = local_client(store).post("/candidates/duplicates/merge-clusters",
                                 data={"only": str(k), f"keep_{k}": str(keep), f"m_{k}": str(other)},
                                 follow_redirects=False)
    assert "kept Hired and dropped Rejected" in flash_of(r, "notice")
    assert _stage_of(store, keep, job) == "Hired"


# ------------------------------------------------------------ 3. delimiters
HEADER = ["Candidate Name", "E-mail Address", "Phone #", "Current Title", "Current Company", "City", "Job",
          "Status", "Skills", "Notes"]


def _ats(delim: str, rows: int = 60) -> str:
    def cell(v: str) -> str:
        return '"' + v.replace('"', '""') + '"' if any(ch in v for ch in (delim, '"', "\n", "\r")) else v
    out = [delim.join(HEADER)]
    for i in range(rows):
        note = (f"Called on Monday, left a message; said \"call back\".\nSecond line, with a comma, {i}\n"
                f"Third line; pay 120k|140k") if i % 2 == 0 else ""
        out.append(delim.join(cell(v) for v in [
            f"Person {i}", f"p{i}@example.com", f"+1 415 555 {1000 + i}", "Engineer", "Acme, Inc", "Berlin",
            "Backend Engineer", "Applied", "python, go; sql|rust", note]))
    return "\ufeff" + "\r\n".join(out) + "\r\n"


@pytest.mark.parametrize("delim", [";", "\t", "|", ","])
def test_delimited_file_with_line_breaks_reads_in_its_columns(delim):
    header, rows = importers.read_csv(importers.decode(_ats(delim).encode("utf-8")))
    assert header == HEADER
    assert len(rows) == 60
    assert rows[0][0] == "Person 0" and rows[0][1] == "p0@example.com" and rows[0][4] == "Acme, Inc"
    assert rows[0][9].count("\n") == 2


@pytest.mark.parametrize("delim", [";", "\t", "|"])
def test_record_lines_follow_the_same_columns(delim):
    text = importers.decode(_ats(delim).encode("utf-8"))
    spans = importers.record_lines(text)
    assert len(spans) == 61 and spans[2] == (2, 4) and spans[3] == (5, 5)


def test_header_split_wins_over_a_sniffer_guess_that_leaves_one_column(monkeypatch):
    class Wrong:
        delimiter, quotechar, doublequote, skipinitialspace = ",", '"', True, False
        lineterminator, quoting, escapechar, strict = "\r\n", 0, None, False

    monkeypatch.setattr(importers.csv.Sniffer, "sniff", lambda self, sample, delimiters=None: Wrong)
    header, rows = importers.read_csv("Name;Email;City\nAna;ana@example.com;Berlin\n")
    assert header == ["Name", "Email", "City"] and rows == [["Ana", "ana@example.com", "Berlin"]]


def test_a_one_column_file_still_reads_as_one_column():
    header, rows = importers.read_csv("Name\nAna Lima\nBo Chen\n")
    assert header == ["Name"] and rows == [["Ana Lima"], ["Bo Chen"]]


def test_import_page_shows_the_semicolon_columns(store):
    c = local_client(store)
    r = c.post("/import", files={"file": ("ats.csv", _ats(";").encode("utf-8"))})
    assert "60 rows" in r.text
    assert "Candidate Name;E-mail" not in r.text and ">E-mail Address<" in r.text


# ------------------------------------------------------------ 4. encodings
def _mixed() -> bytes:
    good = "Name,City\r\nBjörk Khan,São Paulo\r\nAna Lima,Zürich\r\n".encode("utf-8")
    bad = "Zoë Mixed,café\r\n".encode("cp1252")
    return b"\xef\xbb\xbf" + good + bad + "Last One,Malmö\r\n".encode("utf-8")


def test_one_windows_line_is_read_on_its_own_and_the_rest_stays_utf8():
    text, info = importers.decode_info(_mixed())
    assert text.startswith("Name,City\r\n")  # no BOM left in the first header
    assert "Björk Khan,São Paulo" in text and "Zürich" in text and "Malmö" in text
    assert "Zoë Mixed,café\r\n" in text
    assert info["windows"] == "lines" and info["lines"] == [4]
    header, rows = importers.read_csv(text)
    assert header == ["Name", "City"] and [r[0] for r in rows] == ["Björk Khan", "Ana Lima", "Zoë Mixed", "Last One"]


def test_encoding_note_names_the_windows_lines():
    note = importers.encoding_note(_mixed())
    assert note.startswith("1 line of this file was not UTF-8") and "line 4" in note and "Windows-1252" in note


def test_encoding_note_lists_the_first_few_and_counts_the_rest():
    lines = ["Name,City"] + [f"P{i},Berlin" for i in range(20)]
    data = "\n".join(lines).encode("utf-8") + "\nÅsa Utf,Malmö\n".encode("utf-8")
    data += b"".join(f"Zo\xeb {i},caf\xe9\n".encode("latin-1") for i in range(7))
    note = importers.encoding_note(data)
    assert note.startswith("7 lines of this file were not UTF-8")
    assert "lines 23, 24, 25, 26 and 27, and 2 more" in note


def test_encoding_note_gives_the_row_when_line_breaks_shift_it():
    data = 'Name,Notes\n"Ana Lima","one\ntwo"\n'.encode("utf-8") + "Zoë Mixed,café\n".encode("cp1252")
    data += "Åsa,ö\n".encode("utf-8")
    assert "line 4 (row 3)" in importers.encoding_note(data)


def test_a_whole_windows_file_still_reads_as_windows_text_with_one_note():
    data = "Name,City\r\nZoë Mixed,Café Noir\r\nBjörk,Malmö\r\n".encode("cp1252")
    text, info = importers.decode_info(data)
    assert "Zoë Mixed,Café Noir" in text and info["windows"] == "all"
    note = importers.encoding_note(data)
    assert "isn't saved as UTF-8" in note and "line" not in note.split("Windows-1252")[0].replace("lines", "")


def test_a_utf8_file_has_no_note_and_loses_its_bom():
    data = "\ufeffName,City\nBjörk,Malmö\n".encode("utf-8")
    assert importers.decode(data) == "Name,City\nBjörk,Malmö\n"
    assert importers.encoding_note(data) == ""


def test_import_preview_and_result_say_which_lines_were_windows_text(store):
    c = local_client(store)
    r = c.post("/import", files={"file": ("mixed.csv", _mixed())})
    assert 'id="encoding-note"' in r.text and "line 4" in r.text
    assert "Björk Khan" in r.text and "BjÃ" not in r.text
    token = re.search(r'name="token" value="(\w+)"', r.text).group(1)
    r = c.post("/import/run", data={"token": token, "col0": "name", "col1": "location"})
    assert 'id="encoding-note"' in r.text and "line 4" in r.text
    names = {x["name"] for x in store.all_candidates()}
    assert {"Björk Khan", "Zoë Mixed", "Ana Lima", "Last One"} <= names
