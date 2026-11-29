"""The approved page redesign (Claude Design canvas, "App pages"): the job header and tabs, the pipeline card menu,
Edit job, the Interview plan table, the person page columns, Clients, a client's page, Companies, Add, AI recipes,
Connect and Settings. Each test checks what the design is for, not its exact words."""
import re

from talent import loops, private_tags
from talent.sample_data import load_sample_data

from conftest import flash_of, local_client


def _job(store, stages=None):
    job = store.add_job("Backend", company="Acme", stages=stages)
    a = store.add_candidate(name="Ana Ruiz", current_title="Engineer")
    store.add_to_pipeline(a["id"], job["id"])
    return job, a


def test_every_job_tab_shares_one_header_with_the_five_tabs(store):
    job, _ = _job(store)
    c = local_client(store)
    for path, current in [("", "Pipeline"), ("/shortlist", "Shortlist"), ("/outreach", "Outreach"),
                          ("/decide", "Finalists"), ("/loop", "Interview plan")]:
        page = c.get(f"/jobs/{job['id']}{path}").text
        tabs = page.split('aria-label="Job sections"', 1)[1].split("</nav>", 1)[0]
        assert [t.strip() for t in re.findall(r">([A-Z][a-z]+(?: plan)?)<", tabs)] == [
            "Pipeline", "Shortlist", "Outreach", "Finalists", "Interview plan"]
        assert f'aria-current="page">{current}' in tabs
        assert "Copy client update" in page and f'href="/jobs/{job["id"]}/edit"' in page
        assert '<a href="/jobs">Jobs</a> /' in page  # breadcrumb
        assert "1 active" in page


def test_card_menu_moves_and_asks_why_for_an_out_stage(store):
    job, a = _job(store)
    c = local_client(store)
    page = c.get(f"/jobs/{job['id']}?view=board").text
    menu = page.split('aria-label="Move or submit Ana Ruiz"', 1)[1].split("</details>\n</div>", 1)[0]
    assert '<select name="stage"' not in page.split('id="pipeline"', 1)[1]  # no stage menus on the cards
    assert 'value="Screening">Screening</button>' in menu and "Sourced <span class=\"muted\">now</span>" in menu
    assert "Rejected…" in menu and 'value="Reason: Not a fit"' in menu
    withdrawn = menu.split("Withdrawn…", 1)[1]
    assert 'value="Reason: Withdrew"' not in withdrawn  # the reason that only repeats the stage is left out
    assert "Submit to client" in menu
    c.post(f"/jobs/{job['id']}/move", data={"candidate_id": a["id"], "stage": "Rejected", "notes": "Reason: Not a fit"})
    assert store.candidate_pipelines(a["id"])[0]["stage"] == "Rejected"


def test_edit_job_holds_stages_leave_out_and_delete(store):
    job, a = _job(store)
    c = local_client(store)
    page = c.get(f"/jobs/{job['id']}/edit").text
    assert 'form="job-form"' in page and "Delete job" in page and 'id="omit"' in page
    assert "Delete job" not in c.get(f"/jobs/{job['id']}").text
    # A stage row saves itself: a new name comes in with no op
    r = c.post(f"/jobs/{job['id']}/stages", data={"stage": "Contacted", "new_name": "Reached out",
                                                 "outcome": "open:screening"}, follow_redirects=False)
    assert r.status_code == 303 and "/edit" in r.headers["location"]
    assert "Reached out" in [s["name"] for s in store.job_stages(job["id"])]
    # The same row sent unchanged changes nothing; a new Counts as changes the outcome
    c.post(f"/jobs/{job['id']}/stages", data={"stage": "Offer", "new_name": "Offer", "outcome": "open:offer"})
    assert next(s for s in store.job_stages(job["id"]) if s["name"] == "Offer")["outcome"] == "open"
    c.post(f"/jobs/{job['id']}/stages", data={"stage": "Offer", "new_name": "Offer", "outcome": "hired"})
    assert next(s for s in store.job_stages(job["id"]) if s["name"] == "Offer")["outcome"] == "hired"
    # Leave out goes back to Edit job
    r = c.post(f"/jobs/{job['id']}/omit", data={"omit": ["Sourced"]}, follow_redirects=False)
    assert r.headers["location"].startswith(f"/jobs/{job['id']}/edit") and r.headers["location"].endswith("#omit")


def test_interview_plan_is_a_table_of_sessions(store):
    job, _ = _job(store)
    c = local_client(store)
    page = c.get(f"/jobs/{job['id']}/loop").text
    assert 'name="s_name"' in page and "Add session" in page and "Save plan" in page and "<textarea" not in page.split('id="template"', 1)[1].split("</form>", 1)[0]
    r = c.post(f"/jobs/{job['id']}/loop/template", data={"s_name": ["System design", "Pairing", ""],
                                                        "s_min": ["60", "45", ""],
                                                        "s_who": ["Priya Nair, Sam Okoye", "", ""], "hours": "9-17"},
               follow_redirects=False)
    assert "2 sessions" in flash_of(r)
    tpl = loops.get_template(store, job["id"])
    assert [(s["name"], s["minutes"], s["interviewers"]) for s in tpl["sessions"]] == [
        ("System design", 60, ["Priya Nair", "Sam Okoye"]), ("Pairing", 45, [])]


def test_follow_up_steps_live_on_outreach(store):
    job, _ = _job(store)
    c = local_client(store)
    assert "Set up follow-ups" in c.get(f"/jobs/{job['id']}/outreach").text
    assert 'action="/jobs/%d/sequence"' % job["id"] not in c.get(f"/jobs/{job['id']}").text


def test_person_page_has_two_columns_and_add_to_a_job_menu(store):
    job, a = _job(store)
    other = store.add_job("Data", company="Globex")
    c = local_client(store)
    page = c.get(f"/candidates/{a['id']}").text
    main, side = page.split('<aside class="side">', 1)
    assert 'id="timeline"' in main and "Add note" in main and "Log interview" in main
    assert "Contacted" in side and 'aria-label="I contacted them today"' in side
    assert "Add to a job" in side and f'name="job_id" value="{other["id"]}"' in side
    assert 'class="btn ai"' in page.split('class="page-head"', 1)[1].split("</div>\n</div>", 1)[0]  # Refresh with AI


def test_clients_companies_and_the_client_page(store):
    load_sample_data(store)
    c = local_client(store)
    clients = c.get("/clients").text
    assert "Copy status update" in clients and 'href="/clients/review"' in clients and "New client" in clients
    assert 'href="/clients/chase"' in clients and 'href="/clients/due"' in clients
    companies = c.get("/companies").text
    assert 'data-filter-rows="companies-table"' in companies and "Copy status" not in companies
    by_name = c.get("/companies?sort=company").text
    names = re.findall(r'<tr>\s*<td><a href="[^"]+">([^<]+)</a></td>', by_name)
    assert len(names) > 3
    assert names == sorted(names, key=str.lower)
    slug = re.search(r'href="/clients/([a-z0-9-]+)"', clients.split("<tbody>", 1)[1]).group(1)
    page = c.get(f"/clients/{slug}").text
    assert '<aside class="side no-print">' in page and "Funnel" in page and "Export ▾" in page
    assert 'name="since"' in page and "Custom…" in page and '<details class="panel no-print" id="details" >' in page
    custom = c.get(f"/clients/{slug}?since=custom").text
    assert 'type="date" name="since"' in custom
    assert '<details class="panel no-print" id="details" open>' in c.get(f"/clients/{slug}?edit=1").text


def test_add_pages_share_a_switch_and_recipes_connect_sit_under_settings(store):
    c = local_client(store)
    for path, on in [("/candidates/new", "Type it in"), ("/paste", "Paste a resume"), ("/import", "Import a CSV")]:
        page = c.get(path).text
        assert f'aria-current="page">{on}</a>' in page and "Save from LinkedIn with AI" in page
    assert "More fields" in c.get("/candidates/new").text
    for path in ("/recipes", "/connect"):
        assert '<a href="/settings">Settings</a> /' in c.get(path).text
    recipes = c.get("/recipes").text
    assert recipes.count('data-recipe="run"') == recipes.count('data-recipe="copy"') > 0


def test_settings_is_short_and_tags_have_their_own_page(store):
    c = local_client(store)
    page = c.get("/settings").text
    index = page.split('aria-label="Settings sections"', 1)[1].split("</nav>", 1)[0]
    assert re.findall(r">([^<]+)</a>", index) == ["Look", "AI apps", "Today", "You hire for", "Time zone", "Your data",
                                                 "Tags and skills", "Updates", "Tour and demo data"]
    assert "Ask before big changes" in page and "Keep AI apps off job sites" in page
    assert 'href="/settings/tags#private-tags"' in page and 'name="pipeline_view"' in page  # kept as it was saved
    for name in ("theme", "ai_cautious", "strict_site_guards", "time_zone", "update_check"):
        assert re.search(rf'name="{name}"[^>]*form="settings-', page), name
    tags = c.get("/settings/tags").text
    assert 'id="private-tags"' in tags and 'id="skill-names"' in tags
    store.add_candidate(name="Bo", tags=["recruiter: priya"])
    r = c.post("/settings/private-tags/make", data={"tag": "recruiter: priya"}, follow_redirects=False)
    assert r.headers["location"].startswith("/settings/tags?")
    assert private_tags.settings_view(store, "", 1)["mine"]


def test_pipeline_view_setting_still_saves_from_the_job_page(store):
    job, _ = _job(store)
    c = local_client(store)
    c.get(f"/jobs/{job['id']}?view=table")
    assert store.setting("pipeline_view") == "table"
    assert 'aria-current="page">Table</a>' in c.get(f"/jobs/{job['id']}").text
    c.post("/settings", data={"flags_shown": "1", "pipeline_view": "board"})
    assert store.setting("pipeline_view") == "board"
