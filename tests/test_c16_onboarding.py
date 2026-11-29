"""Cycle 16: first run and understanding features (time zone suggestion, locked page, folded explanations,
bulk bar, tour wording)."""
import re
from pathlib import Path

from talent import reports, tour

from conftest import local_client

SRC = Path(__file__).resolve().parent.parent / "src" / "talent"
JS = (SRC / "static" / "app.js").read_text()


def _utc(monkeypatch):
    monkeypatch.setattr(reports, "computer_on_utc", lambda: True)


def test_zone_banner_is_a_one_click_button_posting_the_detected_zone(store, monkeypatch):
    _utc(monkeypatch)
    c = local_client(store)
    store.add_candidate(name="Ana Ruiz")
    html = c.get("/").text
    assert "data-tz-use" in html and 'name="use_zone"' in html and "Pick another" in html
    assert 'Intl.DateTimeFormat().resolvedOptions().timeZone' in JS and 'b.textContent = "Use " + zone' in JS
    r = c.post("/settings/time-zone", data={"next": "/", "use_zone": "America/Chicago", "time_zone": ""},
               follow_redirects=False)
    assert r.status_code == 303 and reports.user_zone(store) == "America/Chicago"
    # the typed box still works for another zone
    c.post("/settings/time-zone", data={"next": "/", "time_zone": "PT"}, follow_redirects=False)
    assert reports.user_zone(store) == "America/Los_Angeles"


def test_zone_banner_sits_before_the_welcome_cards_on_first_run(store, monkeypatch):
    _utc(monkeypatch)
    html = local_client(store).get("/").text
    assert html.index("data-tz-banner") < html.index("Welcome to Talent Search")
    assert html.count("data-tz-banner") == 1
    store.add_candidate(name="Ana Ruiz")
    later = local_client(store).get("/").text
    assert "data-tz-banner" in later


def test_zone_fallback_says_so_on_today(store, monkeypatch):
    _utc(monkeypatch)
    monkeypatch.setattr(reports, "fallback_zone", lambda s: "America/New_York")
    store.add_candidate(name="Ana Ruiz")
    text = re.sub(r"<[^>]+>", "", local_client(store).get("/").text)
    assert "Times show in America/New_York, your company's time zone, because this computer's clock is on UTC" in text


def test_locked_page_has_no_command_to_run(store):
    r = local_client(store, unlocked=False).get("/")
    assert r.status_code == 401 and "talent open" not in r.text
    assert "app icon" in r.text and "Applications" in r.text and "Start menu" in r.text
    assert "On Linux, open Talent Search from your applications menu, or run talent-search in a terminal." in r.text
    assert "—" not in r.text


def test_candidates_explanations_are_folded_under_one_details(store):
    for i in range(3):
        store.add_candidate(name=f"Ana {i}", tags=["python"])
    html = local_client(store).get("/candidates", params={"q": "python OR go", "hl": "python"}).text
    assert "How does this work?" not in html and 'class="how-works"' not in html
    assert "People with more of these skills" not in html and "Sorted by" not in html
    assert html.index('id="results-count"') < html.index('id="how-read"') < html.index('id="cand-table"')


def test_candidates_empty_state_has_next_steps(store):
    html = local_client(store).get("/candidates").text
    assert 'id="cand-empty"' in html and "/import" in html and "/connect" in html


def test_settings_theme_note_says_claude_need_not_restart(store):
    html = local_client(store).get("/settings").text
    # the redesign cut the theme note (no instruction text); the picker itself saves as you choose
    look = html.split('id="look"', 1)[1].split("</section>", 1)[0]
    assert "quit Claude" not in look and look.count('form="settings-main" data-theme-pick') == 5
    assert '<strong>Sunset to forest</strong><span class="fine">Light or dark</span>' in look


def test_bulk_bar_folds_until_someone_is_ticked(store):
    store.add_candidate(name="Ana Ruiz")
    html = local_client(store).get("/candidates").text
    assert html.count("data-needs-ticks") >= 2 and "Tick rows in the table" not in html and "data-when-empty" not in html
    assert 'form.querySelectorAll("[data-needs-ticks]")' in JS


def test_tour_text_uses_the_connect_page_button_names():
    body = {s["id"]: s["body"] for s in tour.STEPS}
    assert "skills" not in body  # they come with the connection: no step of their own
    lines = " ".join(c["line"] for c in {s["id"]: s for s in tour.STEPS}["connect"]["choices"])
    assert "Test connection" in lines and "technical" not in lines


def test_import_result_has_no_command_line_hint(store):
    html = (SRC / "templates" / "import.html").read_text()
    assert "talent sync" not in html


def _candidates_page(store, **params):
    store.add_candidate(name="Ana Ruiz", location="Austin", tags=["python"], source="referral")
    return local_client(store).get("/candidates", params=params).text


def test_candidates_search_line_has_only_search_location_and_job(store):
    store.add_job("Backend Engineer", company="Acme")
    html = _candidates_page(store)
    line = html[html.index('class="searchline"'):]
    line = line[:line.index("</div>")]
    assert re.findall(r'<(?:input|select) [^>]*name="(\w+)"', line) == ["q", "location", "job"]
    assert ">Go</button>" in line


def test_candidates_other_filters_sit_in_more_filters_and_still_filter(store):
    store.add_job("Backend Engineer", company="Acme")
    html = _candidates_page(store)
    more = html[html.index('<details class="more-filters"'):]
    more = more[:more.index("</details>")]
    for name in ("tag", "source", "title", "company"):
        assert f'name="{name}"' in more
    assert 'name="source"' in more and ">referral (1)</option>" in more
    c = local_client(store)
    assert "Ana Ruiz" in c.get("/candidates?source=referral").text
    assert "Ana Ruiz" not in c.get("/candidates?source=nobody").text
    assert "Ana Ruiz" in c.get("/candidates?tag=python").text
    assert 'class="more-filters" open' in c.get("/candidates?source=referral").text
    assert 'class="more-filters" open' not in html


def test_candidates_search_section_order_and_tips_drawer(store):
    html = _candidates_page(store, q="python")
    order = [html.index(x) for x in ('class="more-filters"', 'id="saved-searches"', 'id="tips-btn"',
                                     'class="search-end"', 'id="hl-add-form"', 'id="bulk-form"', 'id="cand-table"')]
    assert order == sorted(order)
    assert 'aria-expanded="false" aria-controls="search-tips-panel"' in html
    panel = html[html.index('id="search-tips-panel"'):]
    assert 'hidden>' in panel[:200] and "python NEAR django" in panel and "data-drawer-close" in panel
    assert 'class="search-tips"' not in html[:html.index('id="tips-btn"')]


def test_candidates_top_drops_the_extra_text(store):
    store.add_candidate(name="Gus Engel", current_title="Engineer", tags=["go"])
    html = _candidates_page(store, q="title:engineer skil:go")
    for gone in ('Type a skill, or "title: "', "Remote means the location says remote", "Colored first",
                 "Tick rows in the table", "How does this work?", "Sorted by label color", 'id="hl-add-help"'):
        assert gone not in html
    assert "0 people ticked" in html and "How we read your search" in html
