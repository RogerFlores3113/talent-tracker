"""c12: tour highlight targets (saved searches, a candidate's page, interviews) and the tall-target scroll."""
from __future__ import annotations

import re
from pathlib import Path

from talent import tour
from talent.sample_data import load_sample_data

ROOT = Path(__file__).resolve().parent.parent


def _step(sid):
    return next(s for s in tour.STEPS if s["id"] == sid)


def test_person_step_frames_the_summary_not_just_the_name(store, client):
    s = _step("person")
    assert s["target"][0] == "main .profile-summary"
    assert "summary" in s["body"]
    load_sample_data(store)
    page = client.get("/candidates/1").text
    box = page[page.index('profile-summary"'):]
    # the summary (the side panel of the two-column page) holds the about, the skills, the contact line and the
    # facts, and ends before the work history; the name is the page head above both columns
    head = box[:box.index("Work history") if "Work history" in box else len(box)]
    for part in ('class="about"', 'class="chips"', 'class="contact-line', 'class="facts"'):
        assert part in head, part


def test_saved_searches_area_is_never_an_empty_bar(store, client):
    load_sample_data(store)
    page = client.get("/candidates").text
    bar = page[page.index('id="saved-searches"'):]
    bar = bar[:bar.index("</div>")]
    # the redesign hides an empty saved-searches bar instead of showing "None yet."
    assert bar.startswith('id="saved-searches" hidden>') and "Save this search" not in bar and "None yet." not in bar
    # with a search on, the bar shows with a Save this search button
    page = client.get("/candidates", params={"q": "python"}).text
    bar = page[page.index('id="saved-searches"'):]
    assert bar.startswith('id="saved-searches">') and "Save this search" in bar[:bar.index("</div>")]
    # once a search is saved, the bar shows it, with its label, even with no search on
    store.save_search("Python folks", {"q": "python"})
    page = client.get("/candidates").text
    bar = page[page.index('id="saved-searches"'):]
    bar = bar[:bar.index("</div>")]
    assert bar.startswith('id="saved-searches">') and "Saved searches" in bar and "Python folks" in bar


def test_interviews_step_shows_the_heading_and_the_calendar():
    s = _step("interviews")
    assert s["target"][0] == "main .page-head" and s["reach"] == "#interviews-view"


def test_tall_targets_open_at_their_top():
    js = (ROOT / "src" / "talent" / "static" / "app.js").read_text()
    assert "window.innerHeight * 0.7" in js
    assert re.search(r"Math\.min\(tb\.top, rb\.top\)", js)


def test_add_todo_row_wraps():
    css = (ROOT / "src" / "talent" / "static" / "style.css").read_text()
    assert ".add-todo { display: flex; flex-wrap: wrap;" in css
