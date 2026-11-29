"""Cycle 21: Settings has a section index on the left, and its controls save themselves (no Save buttons, no save bar)."""
from __future__ import annotations

import re
from pathlib import Path

from conftest import local_client

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "src" / "talent" / "static" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "src" / "talent" / "static" / "style.css").read_text(encoding="utf-8")


def test_the_index_lists_every_section_in_page_order(store):
    page = local_client(store).get("/settings").text
    nav = page.split('aria-label="Settings sections"', 1)[1].split("</nav>", 1)[0]
    ids = re.findall(r'href="#([a-z-]+)"', nav)
    assert ids == ["look", "ai-apps", "today", "hiring-for", "time-zone", "data", "tags", "updates", "demo-data"]
    body = page.split("</nav>", 1)[1]
    at = [body.index(f'id="{i}"') for i in ids]
    assert at == sorted(at)  # the list reads in the same order as the page


def test_settings_has_no_save_buttons_and_no_save_bar(store):
    page = local_client(store).get("/settings").text
    for form in re.findall(r"<form[^>]*data-settings-form.*?</form>", page, re.S):
        assert 'type="submit"' not in form
    assert page.count("data-settings-form") == 5  # look/today/..., time zone, cautious, AI apps, updates
    assert "save-bar" not in page and "data-save-all" not in page and "Unsaved changes" not in page
    assert 'id="saved-note"' in page and 'role="status"' in page and 'aria-live="polite"' in page
    assert 'action="/update/check"' in page and ">Check now<" in page  # actions keep their own buttons
    assert "save-bar" not in CSS


def test_autosave_is_wired_in_the_script():
    # Controls sit outside their form (form="..."), so the page listens and saves the control's own form.
    assert "form[data-settings-form]" in JS
    assert 'document.addEventListener("change", e => { const f = formOf(e); if (f) save(f); })' in JS
    assert "keepalive: true" in JS and "s.timer = window.setTimeout(() => save(f, false, true), 800)" in JS
    assert 'window.addEventListener("pagehide", flush)' in JS and 'visibilityState === "hidden"' in JS
    assert "f.submit()" in JS  # a refused value shows the server's own message
    assert 'a.setAttribute("aria-current", "location")' in JS


def test_each_form_still_saves_on_its_own(store):
    c = local_client(store)
    c.post("/settings/updates", data={}, follow_redirects=False)
    assert store.setting("update_check") == "0"
    c.post("/settings/cautious", data={"ai_cautious": "1"}, follow_redirects=False)
    assert store.setting("ai_cautious") == "1"


def test_the_main_form_saves_its_fields_and_leaves_other_forms_alone(store):
    c = local_client(store)
    c.post("/settings/cautious", data={"ai_cautious": "1"}, follow_redirects=False)
    r = c.post("/settings", data={"flags_shown": "1", "theme": "ocean", "pipeline_view": "table"}, follow_redirects=False)
    assert r.status_code == 303
    assert store.setting("theme") == "ocean" and store.setting("pipeline_view") == "table"
    assert store.setting("ai_cautious") == "1"


def test_the_main_form_refuses_a_bad_number_and_saves_nothing(store):
    r = local_client(store).post("/settings", data={"flags_shown": "1", "pipeline_view": "table", "stale_days": "abc"},
                                 follow_redirects=False)
    assert r.status_code == 400 and "Nothing was saved" in r.text
    assert store.setting("pipeline_view") != "table"
