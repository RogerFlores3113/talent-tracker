"""Header search: the box on every page, the suggestion dropdown, and the advanced search page."""
import re

import pytest

from talent import suggest
from conftest import local_client


@pytest.fixture
def people(store):
    ana = store.add_candidate(name="Ana Ruiz", current_title="Backend Engineer", current_company="Acme Corp",
                              location="Austin, TX", tags="python, django")
    store.add_candidate(name="Ben Cole", current_title="Designer", current_company="Pythia Labs", tags="figma")
    store.add_candidate(name="Cy Dee", current_title="Recruiter", current_company="Globex", tags="Python")
    return {"ana": ana["id"]}


def option_hrefs(html):
    return re.findall(r'<li role="option"[^>]*><a href="([^"]*)"', html)


def test_header_search_is_on_pages_with_chrome(store, people):
    c = local_client(store)
    for path in ("/", "/candidates", "/jobs", "/settings", "/search"):
        html = c.get(path).text
        assert '<form class="hsearch" action="/" method="get" role="search"' in html, path
        assert 'role="combobox" aria-expanded="false" aria-controls="hsearch-list"' in html, path
        assert html.index('class="hsearch"') < html.index('<nav aria-label="Main">'), path
        assert html.index('class="brand"') < html.index('class="hsearch"'), path


def test_header_search_keeps_the_typed_text_on_today_and_stays_live_there(store, people):
    c = local_client(store)
    today = c.get("/", params={"q": "python"}).text
    assert 'name="q" value="python"' in today
    assert 'hx-get="/" hx-target="#results"' in today
    other = c.get("/jobs").text
    assert 'name="q" value=""' in other and 'hx-get="/" hx-target="#results"' not in other
    assert 'class="searchbar"' not in today


def test_today_still_shows_results_for_a_header_search(store, people):
    html = local_client(store).get("/", params={"q": "python"}).text
    assert "Ana Ruiz" in html and "Cy Dee" in html and "Ben Cole" not in html


def test_suggestions_hold_people_companies_and_skills(store, people):
    found = suggest.suggestions(store, "py")
    assert [(s.kind, s.label) for s in found] == [("company", "Pythia Labs"), ("skill", "python")]
    assert found[0].sub == "1 person" and found[1].sub == "2 people"
    assert found[1].href == "/?q=skill%3Apython"
    ana = suggest.suggestions(store, "ana")[0]
    assert (ana.kind, ana.label, ana.sub, ana.href) == ("person", "Ana Ruiz", "Backend Engineer · Acme Corp",
                                                         f"/candidates/{people['ana']}")


def test_suggestions_quote_a_company_with_a_space(store, people):
    assert suggest.suggestions(store, "acme")[0].href == "/?q=company%3A%22Acme+Corp%22"


def test_suggestions_stop_at_six_and_treat_percent_as_text(store):
    for i in range(10):
        store.add_candidate(name=f"Sam {i}")
    assert len(suggest.suggestions(store, "sam")) == 6
    assert suggest.suggestions(store, "%") == []


def test_suggest_route_ends_with_the_advanced_link(store, people):
    html = local_client(store).get("/search/suggest", params={"q": "py"}).text
    assert option_hrefs(html) == ["/?q=company%3A%22Pythia+Labs%22", "/?q=skill%3Apython", "/search?q=py"]
    assert html.rstrip().endswith('Try advanced search</a></li>')
    assert 'role="option" id="hsearch-opt-2" class="sg-advanced"' in html


def test_suggest_route_with_no_match_still_offers_advanced_search(store, people):
    html = local_client(store).get("/search/suggest", params={"q": "zzz qq"}).text
    assert option_hrefs(html) == ["/search?q=zzz%20qq"]


def test_advanced_page_shows_filters_tips_and_results(store, people):
    html = local_client(store).get("/search", params={"q": "python", "location": "Austin"}).text
    assert "<h1>Advanced search</h1>" in html
    for name in ("title", "location", "tag"):
        assert f'name="{name}"' in html
    assert 'name="location" value="Austin"' in html
    assert '<details class="search-tips" open>' in html and "python OR go" in html
    assert "Ana Ruiz" in html and "Cy Dee" not in html
    assert "<details class=\"filters-wrap\"" not in html


def test_advanced_page_without_a_search_has_no_results_yet(store, people):
    html = local_client(store).get("/search").text
    assert '<section id="results"></section>' in html


def test_advanced_page_is_not_a_nav_tab(store, people):
    html = local_client(store).get("/search").text
    nav = html.split('<nav aria-label="Main">')[1].split("</nav>")[0]
    assert "/search" not in nav and 'class="on"' not in nav


def test_advanced_page_live_update_returns_only_the_results(store, people):
    html = local_client(store).get("/search", params={"q": "figma"},
                                   headers={"HX-Request": "true", "HX-Target": "results"}).text
    assert "Ben Cole" in html and "<html" not in html


def test_show_more_cards_still_come_without_the_page(store):
    for i in range(55):
        store.add_candidate(name=f"Sam {i:02d}", tags="python")
    html = local_client(store).get("/search", params={"q": "python", "offset": 50}).text
    assert "<html" not in html and html.count('class="card') >= 1
