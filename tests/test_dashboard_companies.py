"""The Companies tab: fit and status on /api/companies, one company's
profile card, and the company register download."""

import asyncio
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import sellbird.config as sellbird_config
import sellbird.dashboard as dash
from sellbird.signals import seed_signal_catalog
from sellbird.state import StateManager

ORIGIN = "http://127.0.0.1:5555"
CONFIG = SimpleNamespace(
    icp=SimpleNamespace(industries=["forging company"], titles=["Managing Director"],
                        hiring_signals=["Forklift Operator"]),
    compliance=SimpleNamespace(do_not_contact=["blocked.example"]),
)


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    db = tmp_path / "data" / "sellbird.db"
    monkeypatch.setattr(dash, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(dash, "DB_PATH", db)
    monkeypatch.setattr(dash, "PID_FILE", tmp_path / "data" / "sellbird.pid")
    monkeypatch.setattr(dash, "LOG_FILE", tmp_path / "data" / "sellbird.log")
    monkeypatch.setattr(sellbird_config, "load_config", lambda *a, **k: CONFIG)
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")

    async def _init():
        state = StateManager(db_path=str(db))
        await state.init_db()
        await seed_signal_catalog(state)
    asyncio.run(_init())
    with sqlite3.connect(db) as c:
        c.executemany(
            "INSERT INTO companies (id, name, domain, website, industry, location, source, source_url) "
            "VALUES (?, ?, ?, ?, ?, ?, 'discover:test', ?)",
            [("c1", "Acme Forge", "acme.example", "https://acme.example", "forging company",
              "Springfield", "https://search.example/r1"),
             ("c2", "Quiet Mill", "quiet.example", "", "magazine", "Springfield", ""),
             ("c3", "Blocked Co", "blocked.example", "", "forging company", "Springfield", "")])
        c.execute("INSERT INTO prospects (id, company_id, first_name, last_name, title, email, "
                  "email_status, status) VALUES ('p1', 'c1', 'Nora', 'Vale', 'Managing Director', "
                  "'nora@acme.example', 'verified', 'new')")
        c.execute("INSERT INTO observations (id, company_id, prospect_id, signal_code, value_text, "
                  "evidence_url) VALUES ('o1', 'c1', '', 'HIRING_ROLE', 'Forklift Operator', "
                  "'https://acme.example/careers')")
    return {"token": dash.token_store.get(), "db": db}


@pytest.fixture
def client(env):
    with TestClient(dash.app, base_url=ORIGIN,
                    headers={"Authorization": f"Bearer {env['token']}"}) as c:
        c.db_path = env["db"]
        yield c


def test_companies_carry_fit_and_status_best_fit_first(client):
    data = client.get("/api/companies").json()
    rows = data["rows"]
    assert [r["id"] for r in rows] == ["c1", "c2", "c3"]
    assert (data["total"], data["all_total"]) == (3, 3)
    acme = rows[0]
    assert acme["fit"] == 100
    assert "hiring: forklift operator" in acme["fit_reasons"]
    assert acme["register_status"] == "Ready"
    assert rows[2]["register_status"] == "Excluded" and rows[2]["fit"] == 0
    assert acme["contact_names"] == ["Nora Vale"]
    assert acme["contact_emails"] == ["nora@acme.example"]


def test_profile_has_register_row_and_observations(client):
    data = client.get("/api/companies/c1/profile").json()
    assert data["company"]["domain"] == "acme.example"
    assert data["register"]["status"] == "Ready"
    assert data["register"]["why_selected"].startswith("Found via discover:test; sector: Forging company")
    assert [o["signal_code"] for o in data["observations"]] == ["HIRING_ROLE"]
    assert client.get("/api/companies/nope/profile").status_code == 404


def test_register_csv_lists_every_company(client):
    resp = client.get("/api/export/companies.csv")
    assert resp.status_code == 200
    assert "company-register.csv" in resp.headers["content-disposition"]
    lines = resp.text.lstrip("﻿").splitlines()
    assert lines[0].startswith("company,website,phone,address,sector,area,fit,why_selected,status")
    assert len(lines) == 4
    assert "Quiet Mill" in resp.text and "Not processed yet" in resp.text


def test_companies_are_filterable_searchable_and_paged(client):
    data = client.get("/api/companies", params={"per_page": 2}).json()
    assert data["total"] == 3 and data["pages"] == 2
    assert [r["id"] for r in data["rows"]] == ["c1", "c2"]
    page2 = client.get("/api/companies", params={"per_page": 2, "page": 2}).json()
    assert [r["id"] for r in page2["rows"]] == ["c3"]
    assert client.get("/api/companies", params={"q": "quiet"}).json()["rows"][0]["id"] == "c2"
    assert client.get("/api/companies", params={"status": "Excluded"}).json()["rows"][0]["id"] == "c3"
    assert client.get("/api/companies", params={"industry": "forging company"}).json()["total"] == 0
    assert client.get("/api/companies", params={"industry": "Forging company"}).json()["total"] == 2
    assert client.get("/api/companies", params={"location": "London, UK"}).json()["total"] == 0
    has = client.get("/api/companies", params={"has": "contacts"}).json()
    assert [r["id"] for r in has["rows"]] == ["c1"]
    assert set(data["options"]["industries"]) >= {"Forging company", "Magazine"}


def test_company_labels_are_folded_for_display_and_filters(client):
    rows = client.get("/api/companies", params={"q": "acme"}).json()["rows"]
    assert rows[0]["industry"] == "Forging company"
    # The same value works as the industry filter, so counts agree with rows.
    by_industry = client.get("/api/companies", params={"industry": "Forging company"}).json()
    assert by_industry["total"] == 2


def test_companies_can_be_filtered_by_sector(client):
    with sqlite3.connect(client.db_path) as c:
        c.executemany(
            "INSERT INTO companies (id, name, domain, website, industry, location, source) "
            "VALUES (?, ?, ?, '', ?, 'Springfield', 'discover:test')",
            [("c5", "Pasta Place", "pasta.example", "Italian restaurant"),
             ("c6", "Bright Smiles", "smile.example", "Cosmetic dentist"),
             ("c7", "Ledger Co", "ledger.example", "Tax preparation service")])
    rests = client.get("/api/companies", params={"sector": "Restaurants & bars"}).json()
    assert [r["id"] for r in rests["rows"]] == ["c5"]
    assert rests["rows"][0]["industry"] == "Italian restaurant"
    assert rests["rows"][0]["sector"] == "Restaurants & bars"
    assert [r["id"] for r in client.get("/api/companies", params={"sector": "Dental"}).json()["rows"]] == ["c6"]
    accounting = client.get("/api/companies", params={"sector": "Accounting & finance"}).json()
    assert [r["id"] for r in accounting["rows"]] == ["c7"]
    opts = client.get("/api/companies").json()["options"]
    assert "Restaurants & bars" in opts["sectors"] and "Dental" in opts["sectors"]
    assert len(opts["sectors"]) < 20


def test_companies_without_a_website_can_be_filtered(client):
    with sqlite3.connect(client.db_path) as c:
        c.execute("INSERT INTO companies (id, name, domain, website, industry, location, source) "
                  "VALUES ('c4', 'No Site Ltd', '', '', 'forging company', 'Springfield', 'discover:test')")
    without = client.get("/api/companies", params={"has": "no_website"}).json()
    assert [r["id"] for r in without["rows"]] == ["c4"]
    with_site = client.get("/api/companies", params={"has": "website"}).json()
    assert [r["id"] for r in with_site["rows"]] == ["c1", "c2", "c3"]


def test_companies_sort_options_and_fit_floor(client):
    by_name = client.get("/api/companies", params={"sort": "name"}).json()["rows"]
    assert [r["id"] for r in by_name] == ["c1", "c3", "c2"]
    by_contacts = client.get("/api/companies", params={"sort": "contacts"}).json()["rows"]
    assert by_contacts[0]["id"] == "c1"
    floor = client.get("/api/companies", params={"min_fit": 50}).json()
    assert floor["total"] == 1 and floor["rows"][0]["id"] == "c1"
    bad = client.get("/api/companies", params={"page": "nope", "per_page": "x", "min_fit": "?"}).json()
    assert bad["page"] == 1 and bad["per_page"] == 50


def test_register_export_failure_is_an_error(client, monkeypatch):
    import sellbird.register as register

    async def broken(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(register, "build_register", broken)
    assert client.get("/api/export/companies.csv").status_code == 500
