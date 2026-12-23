"""Cycle 21, round 2 import fixes (a 5,000-row ATS export panel).

1. A stage move that was undone, and the entry its Undo wrote, are no move at all for a later ATS sync: after the
   Undo the person is in the same state for the sync as before the move (bulk move, single move, Undo all AI).
2. A UTF-16 or UTF-32 file with a BOM (Excel's "Unicode Text", tab separated) is read and the encoding note says
   so; an old Mac file (bare CR line ends) is read in its rows; any other file csv can't read gives a plain error
   on the page and in the CLI (non-zero exit, no traceback), never a 500 or a csv.Error.
"""
from __future__ import annotations

import csv
import re

import pytest
from conftest import local_client

from talent import bulkmove, cli, importers
from talent.store import Store

HEADER = ["Name", "Email", "Job", "Stage"]
PEOPLE = [("Ana Lima", "ana@x.com"), ("Bo Chen", "bo@x.com"), ("Cy Diaz", "cy@x.com")]


def _rows(stages: list[str]) -> list[list[str]]:
    return [[n, e, "Backend Engineer", s] for (n, e), s in zip(PEOPLE, stages)]


MAPPING = ["name", "email", "job_title", "stage"]


def _import(store: Store, stages: list[str]) -> int:
    importers.import_rows(store, HEADER, _rows(stages), MAPPING, source="ATS", add_stages=True, move_stages=True,
                          file_name="ats.csv")
    return store._row("SELECT id FROM jobs WHERE title = 'Backend Engineer'")["id"]


def _sync_plan(store: Store, stages: list[str]) -> dict:
    return importers.preview_import(store, HEADER, _rows(stages), MAPPING, source="ATS", add_stages=True,
                                    move_stages=True)


def _ids(store: Store) -> list[int]:
    return [store._row("SELECT id FROM candidates WHERE email = ?", (e,))["id"] for _, e in PEOPLE]


def _stage(store: Store, cid: int, job: int) -> str:
    return store._row("SELECT stage FROM applications WHERE candidate_id = ? AND job_id = ?", (cid, job))["stage"]


# ------------------------------------------------------------ 1. an undone move is no move for a sync
def test_sync_after_an_undone_bulk_move_plans_as_if_nobody_moved(store):
    job = _import(store, ["Applied", "Applied", "Applied"])
    before = _sync_plan(store, ["Rejected", "Hired", "Screening"])
    assert len(before["moved"]) == 3 and not before["already_in"]
    ids = _ids(store)
    res = bulkmove.move_many(store, job, ids, "Screening", skip_ended=True)
    bulkmove.undo(store, res["batch_id"])
    assert [_stage(store, c, job) for c in ids] == ["Applied"] * 3
    after = _sync_plan(store, ["Rejected", "Hired", "Screening"])
    assert after["moved"] == before["moved"]
    assert not any("moved in the app since" in line for line in after["already_in"])


def test_sync_runs_the_moves_after_an_undone_bulk_move(store):
    job = _import(store, ["Applied", "Applied", "Applied"])
    ids = _ids(store)
    bulkmove.undo(store, bulkmove.move_many(store, job, ids, "Screening")["batch_id"])
    importers.import_rows(store, HEADER, _rows(["Rejected", "Hired", "Applied"]), MAPPING, source="ATS",
                          add_stages=True, move_stages=True, file_name="ats2.csv")
    assert [_stage(store, c, job) for c in ids] == ["Rejected", "Hired", "Applied"]


def test_sync_after_an_undone_single_move_moves_them(store):
    job = _import(store, ["Applied", "Applied", "Applied"])
    ana = _ids(store)[0]
    store.move_stage(ana, job, "Screening", by="app")
    entry = store._row("SELECT id FROM timeline WHERE candidate_id = ? AND job_id = ? AND kind = 'stage'"
                       " ORDER BY id DESC LIMIT 1", (ana, job))["id"]
    store.undo_change(entry, candidate_id=ana)
    plan = _sync_plan(store, ["Rejected", "Applied", "Applied"])
    assert any("Ana Lima" in m and "to Rejected" in m for m in plan["moved"])
    assert not any(line.startswith("Row 2:") for line in plan["already_in"])


def test_sync_after_undo_all_ai_moves_them(store):
    job = _import(store, ["Applied", "Applied", "Applied"])
    ana = _ids(store)[0]
    store.move_stage(ana, job, "Screening", by="ai")
    action = store._row("SELECT id FROM ai_actions WHERE kind = 'stage_move' AND candidate_id = ?", (ana,))["id"]
    store.undo_ai_action(action)
    assert _stage(store, ana, job) == "Applied"
    plan = _sync_plan(store, ["Rejected", "Applied", "Applied"])
    assert any("Ana Lima" in m and "to Rejected" in m for m in plan["moved"])


def test_a_move_in_the_app_that_stands_still_holds_against_the_sync(store):
    job = _import(store, ["Applied", "Applied", "Applied"])
    ana = _ids(store)[0]
    store.move_stage(ana, job, "Screening", by="app")
    plan = _sync_plan(store, ["Rejected", "Applied", "Applied"])
    assert not any("Ana Lima" in m for m in plan["moved"])
    assert any(line.startswith("Row 2:") and "moved in the app since" in line for line in plan["already_in"])


def test_an_undone_move_over_an_app_move_leaves_the_app_move_standing(store):
    """Undo puts back the state before the undone move: here an app move, which still holds."""
    job = _import(store, ["Applied", "Applied", "Applied"])
    ana = _ids(store)[0]
    store.move_stage(ana, job, "Screening", by="app")
    res = bulkmove.move_many(store, job, [ana], "Interviewing")
    bulkmove.undo(store, res["batch_id"])
    assert _stage(store, ana, job) == "Screening"
    plan = _sync_plan(store, ["Rejected", "Applied", "Applied"])
    assert any(line.startswith("Row 2:") and "moved in the app since" in line for line in plan["already_in"])


def test_file_entries_pass_over_an_undone_move(store):
    job = _import(store, ["Applied", "Applied", "Applied"])
    ids = _ids(store)
    assert all((c, job) in importers.file_entries(store) for c in ids)
    res = bulkmove.move_many(store, job, ids, "Screening")
    assert not any((c, job) in importers.file_entries(store) for c in ids)
    bulkmove.undo(store, res["batch_id"])
    assert all((c, job) in importers.file_entries(store) for c in ids)


# ------------------------------------------------------------ 2. UTF-16, CR-only and unreadable files
def _ats_text(delim: str = "\t", end: str = "\r\n") -> str:
    lines = [delim.join(["Name", "Email", "Notes"]),
             delim.join(["Zoë Chen", "zoe@x.com", '"line one' + end + 'line two"']),
             delim.join(["Björk Khan", "bjork@x.com", "São Paulo"])]
    return end.join(lines) + end


@pytest.mark.parametrize("codec,bom,name", [("utf-16-le", b"\xff\xfe", "UTF-16"),
                                            ("utf-16-be", b"\xfe\xff", "UTF-16"),
                                            ("utf-32-le", b"\xff\xfe\x00\x00", "UTF-32"),
                                            ("utf-32-be", b"\x00\x00\xfe\xff", "UTF-32")])
def test_wide_files_with_a_bom_are_read_and_the_note_says_so(codec, bom, name):
    data = bom + _ats_text().encode(codec)
    text, info = importers.decode_info(data)
    assert info.get("encoding") == name and "\x00" not in text and not text.startswith("\ufeff")
    header, rows = importers.read_csv(text)
    assert header == ["Name", "Email", "Notes"]
    assert [r[0] for r in rows] == ["Zoë Chen", "Björk Khan"] and rows[0][2] == "line one\r\nline two"
    note = importers.encoding_note(data, text)
    assert f"saved as {name}" in note and "Unicode Text" in note


def test_python_utf16_codec_output_reads_too():
    data = _ats_text().encode("utf-16")  # Python writes the BOM in the machine's own order
    header, rows = importers.read_csv(importers.decode(data))
    assert header[0] == "Name" and len(rows) == 2


def test_an_old_mac_file_reads_in_its_rows():
    data = _ats_text(",", "\r").encode("utf-8")
    text = importers.decode(data)
    header, rows = importers.read_csv(text)
    assert header == ["Name", "Email", "Notes"] and [r[0] for r in rows] == ["Zoë Chen", "Björk Khan"]
    assert rows[0][2] == "line one\nline two"
    assert importers.record_lines(text) == {1: (1, 1), 2: (2, 3), 3: (4, 4)}


def test_an_old_mac_windows_text_file_reads_in_its_rows():
    data = _ats_text(",", "\r").encode("cp1252")
    _, rows = importers.read_csv(importers.decode(data))
    assert [r[0] for r in rows] == ["Zoë Chen", "Björk Khan"]


def test_read_csv_of_old_mac_text_given_directly():
    header, rows = importers.read_csv("Name,City\rAna,Rome\rBo,Oslo\r")
    assert header == ["Name", "City"] and rows == [["Ana", "Rome"], ["Bo", "Oslo"]]


def test_windows_and_unix_line_ends_are_left_as_they_were():
    assert importers.decode(b'Name,Notes\r\n"Ana","a\nb"\r\n') == 'Name,Notes\r\n"Ana","a\nb"\r\n'
    assert importers.decode(b"Name\nAna\n") == "Name\nAna\n"


# A file csv can't read even now: mostly "\n" line ends, with a bare CR inside a cell that has no quotes.
UNREADABLE = b"Name,Email\nAna Lima,ana@x.com\nBo Ch\ren,bo@x.com\n"


def test_a_file_csv_cant_read_is_a_plain_value_error():
    with pytest.raises(ValueError) as err:
        importers.read_csv(importers.decode(UNREADABLE))
    assert not isinstance(err.value, csv.Error) and "Couldn't read this file as a CSV" in str(err.value)
    assert "a line break sits inside a cell that has no quotes around it" in str(err.value)
    assert "CSV UTF-8" in str(err.value) and "newline=" not in str(err.value)


def test_a_cell_over_the_size_limit_is_a_plain_value_error():
    with pytest.raises(ValueError, match="one cell is longer than"):
        importers.read_csv("Name,Notes\nAna," + "x" * (csv.field_size_limit() + 10) + "\n")


def test_csv_errors_never_escape_read_csv_or_record_lines(monkeypatch):
    def boom(*a, **k):
        raise csv.Error("new-line character seen in unquoted field")
    monkeypatch.setattr(importers.csv, "reader", boom)
    with pytest.raises(ValueError, match="a line break sits inside a cell"):
        importers.read_csv("Name\nAna\n")
    with pytest.raises(ValueError, match="Couldn't read this file"):
        importers.record_lines("Name\nAna\n")


def test_import_page_reads_a_utf16_file(store):
    c = local_client(store)
    data = b"\xff\xfe" + _ats_text().encode("utf-16-le")
    r = c.post("/import", files={"file": ("ats.txt", data)})
    assert r.status_code == 200 and "2 rows" in r.text and "Zoë Chen" in r.text
    assert 'id="encoding-note"' in r.text and "UTF-16" in r.text
    token = re.search(r'name="token" value="(\w+)"', r.text).group(1)
    r = c.post("/import/run", data={"token": token, "col0": "name", "col1": "email"})
    assert r.status_code == 200
    assert {x["name"] for x in store.all_candidates()} == {"Zoë Chen", "Björk Khan"}


def test_import_page_reads_an_old_mac_file(store):
    c = local_client(store)
    r = c.post("/import", files={"file": ("mac.csv", _ats_text(",", "\r").encode("utf-8"))})
    assert r.status_code == 200 and "2 rows" in r.text


def test_import_page_shows_a_plain_error_for_an_unreadable_file(store):
    c = local_client(store, raise_server_exceptions=False)
    r = c.post("/import", files={"file": ("bad.csv", UNREADABLE)})
    assert r.status_code == 200
    assert "read this file as a CSV" in r.text and "a line break sits inside a cell" in r.text


def _cli_db(tmp_path, monkeypatch):
    db = tmp_path / "cli.db"
    monkeypatch.setattr(cli, "db_path", lambda: db)
    Store(db).close()
    return db


@pytest.mark.parametrize("cmd", [["import-csv"], ["import-csv", "--dry-run"], ["sync", "--dry-run"]])
def test_cli_reads_utf16_and_old_mac_files(cmd, tmp_path, monkeypatch, capsys):
    db = _cli_db(tmp_path, monkeypatch)
    wide = tmp_path / "wide.txt"
    wide.write_bytes(b"\xff\xfe" + _ats_text().encode("utf-16-le"))
    mac = tmp_path / "mac.csv"
    mac.write_bytes(_ats_text(",", "\r").encode("utf-8"))
    for f in (wide, mac):
        cli.main([cmd[0], str(f), *cmd[1:]])
    out = capsys.readouterr().out
    assert "UTF-16" in out
    if cmd == ["import-csv"]:
        assert Store(db).count_candidates() == 2


@pytest.mark.parametrize("cmd", [["import-csv"], ["sync", "--dry-run"]])
def test_cli_gives_a_plain_error_and_a_nonzero_exit_for_an_unreadable_file(cmd, tmp_path, monkeypatch, capsys):
    _cli_db(tmp_path, monkeypatch)
    bad = tmp_path / "bad.csv"
    bad.write_bytes(UNREADABLE)
    with pytest.raises(SystemExit) as exit_:
        cli.main([cmd[0], str(bad), *cmd[1:]])
    assert exit_.value.code not in (0, None)
    assert "Couldn't read bad.csv" in str(exit_.value.code) and "CSV UTF-8" in str(exit_.value.code)
