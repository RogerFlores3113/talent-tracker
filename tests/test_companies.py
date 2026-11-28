from talent import reports

from conftest import local_client


def _seed(store):
    store.add_candidate(name="Ann", current_company="Plaid, Inc.", work_history=[
        {"title": "Eng", "company": "Plaid"}, {"title": "Eng", "company": "Stripe"}])
    store.add_candidate(name="Bo", current_company="plaid", work_history=[{"title": "Eng", "company": "Stripe"}])
    store.add_candidate(name="Cy", current_company="Stripe", work_history=[{"title": "Eng", "company": "Plaid Inc"}])
    store.add_job("Backend", company="Acme")
    store.add_job("Data", company="Acme, Inc.", status="closed")
    store.add_job("Ops", company="Stripe")


def test_companies_rows(store):
    _seed(store)
    assert reports.companies(store) == [
        {"company": "Plaid", "now": 2, "before": 1, "open_jobs": 0, "href": "/candidates?company=Plaid"},
        {"company": "Stripe", "now": 1, "before": 2, "open_jobs": 1, "href": "/candidates?company=Stripe"},
        {"company": "Acme", "now": 0, "before": 0, "open_jobs": 1, "href": "/candidates?company=Acme"},
    ]


def test_companies_page_and_empty_state(store):
    c = local_client(store)
    assert "No companies yet. They appear as you save people and jobs." in c.get("/companies").text
    _seed(store)
    html = c.get("/companies").text
    assert '<a href="/candidates?company=Stripe">Stripe</a>' in html
