"""A person's timeline: Add note and Log interview each open their own small form (docs/STYLE.md: show only what's needed)."""
import re
from datetime import datetime, timedelta, timezone

from talent import reports
from talent.web import today_local
from conftest import local_client


def _person(store, jobs=1):
    reports.save_user_zone(store, "UTC")
    cid = store.add_candidate(name="Ana Ruiz")["id"]
    ids = [store.add_job(f"Role {i}", "Acme")["id"] for i in range(jobs)]
    for jid in ids:
        store.add_to_pipeline(cid, jid, "Sourced")
    return cid, ids


def test_both_forms_start_closed_behind_their_buttons(store):
    cid, _ = _person(store)
    html = local_client(store).get(f"/candidates/{cid}").text
    assert 'data-opens="note-form"' in html and 'data-opens="iv-form"' in html
    assert re.search(r'id="note-form" hidden', html) and re.search(r'id="iv-form" hidden', html)
    # The old explanations are gone from the page
    assert "For an interview, the note can be up to" not in html and "Interview details (who runs it" not in html


def test_the_note_form_starts_on_today(store):
    cid, _ = _person(store)
    html = local_client(store).get(f"/candidates/{cid}").text
    assert f'name="at" value="{today_local()}"' in html


def test_a_note_left_on_today_is_logged_now_and_an_earlier_day_keeps_its_day(store):
    cid, (jid,) = _person(store)
    c = local_client(store)
    before = datetime.now(timezone.utc) - timedelta(seconds=5)
    c.post(f"/candidates/{cid}/log", data={"kind": "note", "body": "Called, left a message", "at": today_local(), "job_id": str(jid)})
    t = {x["body"]: x for x in store.candidate_detail(cid)["timeline"]}
    assert datetime.fromisoformat(t["Called, left a message"]["at"].replace("Z", "+00:00")) >= before  # now, not midnight
    c.post(f"/candidates/{cid}/log", data={"kind": "note", "body": "Met at the meetup", "at": "2026-01-15"})
    t = {x["body"]: x for x in store.candidate_detail(cid)["timeline"]}
    assert t["Met at the meetup"]["at"].startswith("2026-01-1")


def test_the_job_menu_shows_only_when_there_is_a_choice(store):
    one, _ = _person(store, jobs=1)
    two, _ = _person(store, jobs=2)
    c = local_client(store)
    assert 'aria-label="Job for this note"' not in c.get(f"/candidates/{one}").text  # its one job is sent quietly
    assert 'aria-label="Job for this note"' in c.get(f"/candidates/{two}").text


def test_a_failed_interview_reopens_its_form_with_what_was_typed(store):
    cid, (jid,) = _person(store)
    r = local_client(store).post(f"/candidates/{cid}/log", data={"kind": "interview", "body": "Onsite: coding", "at": "",
                                                                 "interviewer": "Kim Lee", "job_id": str(jid)})
    assert r.status_code == 400 and "Pick the date and time" in r.text
    assert re.search(r'id="iv-form"(?! hidden)', r.text) and re.search(r'id="note-form" hidden', r.text)
    assert 'value="Onsite: coding"' in r.text and 'value="Kim Lee"' in r.text
    assert 'data-opens="iv-form" aria-controls="iv-form" aria-expanded="true"' in r.text
