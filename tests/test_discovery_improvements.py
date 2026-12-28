"""Discovery upgrades: grid tiling, Google Maps provider/import, resume,
richer company fields and the established-business fit signal."""

import json
import math
import os
import tempfile
from pathlib import Path

import pytest
import pytest_asyncio

from sellbird.collectors import discover as D
from sellbird.config import EnvConfig, load_config
from sellbird.fit import company_fit
from sellbird.signals import SIGNAL_CATALOG, seed_signal_catalog
from sellbird.state import StateManager


@pytest_asyncio.fixture
async def state():
    with tempfile.TemporaryDirectory() as tmp:
        sm = StateManager(os.path.join(tmp, "test.db"))
        await sm.init_db()
        await seed_signal_catalog(sm)
        for sig in SIGNAL_CATALOG:
            await sm.set_signal_status(sig["code"], "confirmed")
        yield sm


@pytest.fixture
def config():
    return load_config()


class FakeListings(D.DiscoveryProvider):
    key = "fake_listings"
    label = "Fake listings"
    kind = "listings"
    needs_coordinates = True

    def __init__(self, batches=None, fail_on=None, exhaust_on=None):
        self.batches = list(batches or [])
        self.fail_on = fail_on
        self.exhaust_on = exhaust_on
        self.calls = []

    def configured(self, env):
        return True

    def estimate(self, queries):
        return 0.0

    async def fetch(self, client, env, query):
        self.calls.append(query)
        n = len(self.calls)
        if self.fail_on == n:
            raise RuntimeError("boom")
        if self.exhaust_on == n:
            raise D.ProviderExhausted("allowance used up")
        return self.batches.pop(0) if self.batches else []


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(D.asyncio, "sleep", no_sleep)


# ── Grid tiling ───────────────────────────────────────────────────────


def test_grid_queries_tile_a_city_into_cells():
    q = D.DiscoveryQuery(term="dentist", location="Austin, TX",
                         coordinate="30.2672,-97.7431,40")
    cells = D.grid_queries([q], 10)
    assert len(cells) > 30
    assert all(not c.coordinate.startswith("30.2672,-97.7431,40") for c in cells)
    for cell in cells:
        lat, lng, radius = cell.coordinate.split(",")
        assert abs(float(radius) - 10 * math.sqrt(2) / 2) < 0.02
        assert -90 < float(lat) < 90 and -180 < float(lng) < 180
        assert cell.term == "dentist" and cell.location == "Austin, TX"


def test_grid_queries_leaves_queries_without_a_radius_or_small_radius_alone():
    no_coord = D.DiscoveryQuery(term="dentist", location="Austin, TX")
    small = D.DiscoveryQuery(term="dentist", location="Austin, TX",
                             coordinate="30.2672,-97.7431,5")
    assert D.grid_queries([no_coord], 10) == [no_coord]
    assert D.grid_queries([small], 10) == [small]
    assert D.grid_queries([small], 0) == [small]


@pytest.mark.asyncio
async def test_run_discovery_expands_queries_with_grid(state, config, monkeypatch):
    provider = FakeListings()
    monkeypatch.setitem(D.PROVIDERS, provider.key, provider)
    q = D.DiscoveryQuery(term="dentist", location="Austin, TX",
                         coordinate="30.2672,-97.7431,20")
    report = await D.run_discovery(state, config, provider.key, [q],
                                   grid_cell_km=10)
    expected = D.grid_queries([q], 10)
    assert report.queries == len(expected) == len(provider.calls)
    assert report.grid_cell_km == 10.0
    assert report.actual_cost == 0.0


@pytest.mark.asyncio
async def test_grid_dry_run_estimates_the_expanded_plan(state, config, monkeypatch):
    provider = FakeListings()
    monkeypatch.setitem(D.PROVIDERS, provider.key, provider)
    q = D.DiscoveryQuery(term="dentist", location="Austin, TX",
                         coordinate="30.2672,-97.7431,20")
    report = await D.run_discovery(state, config, provider.key, [q],
                                   dry_run=True, grid_cell_km=10)
    assert report.queries == len(D.grid_queries([q], 10))
    assert provider.calls == []


# ── Google Maps provider + import ─────────────────────────────────────


def test_google_maps_row_maps_every_field():
    biz = D.business_from_google_maps_row({
        "title": "Acme Dental", "category": "Dentist", "address": "1 Main St",
        "web_site": "https://www.acmedental.test/", "phone": "+1 555 0100",
        "review_rating": 4.8, "review_count": 42, "latitude": 30.1,
        "longitude": -97.7, "place_id": "ChIJ123",
        "link": "https://www.google.com/maps/place/?q=place_id:ChIJ123",
    }, location="Austin, TX")
    assert biz.name == "Acme Dental"
    assert biz.domain == "acmedental.test"
    assert biz.phone == "+1 555 0100" and biz.address == "1 Main St"
    assert biz.category == "Dentist"
    assert biz.rating == 4.8 and biz.review_count == 42
    assert biz.latitude == 30.1 and biz.longitude == -97.7
    assert biz.external_id == "gmaps:ChIJ123"
    assert biz.location == "Austin, TX"


def test_google_maps_row_handles_legacy_longitude_and_categories_list():
    biz = D.business_from_google_maps_row({
        "title": "No Site Co", "categories": ["Plumber", "Contractor"],
        "longtitude": -97.5, "latitude": 30.2, "cid": "999",
    })
    assert biz.domain == "" and biz.external_id == "gmaps:999"
    assert biz.category == "Plumber" and biz.longitude == -97.5
    assert D.business_from_google_maps_row({"phone": "123"}) is None


def _fake_binary(tmp_path: Path) -> Path:
    script = tmp_path / "google-maps-scraper"
    script.write_text(
        "#!/bin/sh\n"
        "out=''\n"
        "while [ $# -gt 0 ]; do\n"
        "  if [ \"$1\" = '-results' ]; then shift; out=\"$1\"; fi\n"
        "  shift\n"
        "done\n"
        "printf '%s\\n' '[{\"title\":\"Acme Dental\",\"category\":\"Dentist\","
        "\"address\":\"1 Main St\",\"web_site\":\"https://acmedental.test\","
        "\"phone\":\"+1 555 0100\",\"review_rating\":4.8,\"review_count\":42,"
        "\"latitude\":30.1,\"longitude\":-97.7,\"place_id\":\"ChIJ123\"}]' > \"$out\"\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


@pytest.mark.skipif(os.name == "nt", reason="fake scraper uses a POSIX shell script")
@pytest.mark.asyncio
async def test_google_maps_provider_runs_the_binary_and_parses_jsonl(tmp_path):
    provider = D.PROVIDERS["google_maps"]
    env = EnvConfig(google_maps_scraper_bin=str(_fake_binary(tmp_path)))
    q = D.DiscoveryQuery(term="dentist", location="Austin, TX",
                         coordinate="30.2672,-97.7431,10")
    found = await provider.fetch(None, env.model_dump(), q)
    assert len(found) == 1
    assert found[0].name == "Acme Dental"
    assert found[0].phone == "+1 555 0100"
    assert found[0].external_id == "gmaps:ChIJ123"
    assert found[0].provider == "google_maps"


@pytest.mark.asyncio
async def test_google_maps_provider_errors_clearly_without_binary():
    provider = D.PROVIDERS["google_maps"]
    q = D.DiscoveryQuery(term="dentist", location="Austin, TX",
                         coordinate="30.2672,-97.7431,10")
    env = EnvConfig(google_maps_scraper_bin="/nonexistent/google-maps-scraper")
    with pytest.raises(RuntimeError, match="binary not found"):
        await provider.fetch(None, env.model_dump(), q)
    assert provider.missing_keys(EnvConfig().model_dump()) == ["google_maps_scraper_bin"]


@pytest.mark.asyncio
async def test_google_maps_provider_needs_a_coordinate():
    provider = D.PROVIDERS["google_maps"]
    env = EnvConfig(google_maps_scraper_bin="/usr/bin/true")
    q = D.DiscoveryQuery(term="dentist", location="Austin, TX")
    assert await provider.fetch(None, env.model_dump(), q) == []


@pytest.mark.asyncio
async def test_import_google_maps_file_dedupes_filters_and_stores_fields(state, config, tmp_path):
    rows = [
        {"title": "Acme Dental", "category": "Dentist", "phone": "+1 555 0100",
         "address": "1 Main St", "review_rating": 4.8, "review_count": 42,
         "latitude": 30.1, "longitude": -97.7, "place_id": "ChIJ123"},
        {"title": "Acme Dental duplicate", "place_id": "ChIJ123"},
        {"title": "Yelp list", "web_site": "https://www.yelp.com/biz/x"},
    ]
    path = tmp_path / "results.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    report = await D.import_google_maps_file(state, config, path)
    assert report.new_companies == 1
    assert report.known_companies == 1
    assert report.junk == 1
    assert report.errors == []

    company = await state.get_company_by_external_id("gmaps:ChIJ123")
    assert company is not None
    assert company.phone == "+1 555 0100" and company.address == "1 Main St"
    assert company.rating == 4.8 and company.review_count == 42
    assert company.latitude == 30.1 and company.longitude == -97.7
    assert company.industry == "Dentist"


@pytest.mark.asyncio
async def test_import_google_maps_file_handles_array_lines(state, config, tmp_path):
    # The scraper writes one JSON array of entries per line.
    path = tmp_path / "results.jsonl"
    path.write_text(json.dumps([
        {"title": "Acme Dental", "place_id": "ChIJ123", "phone": "+1 555 0100"},
        {"title": "Bay Roofing", "place_id": "ChIJ456", "phone": "+1 555 0101"},
    ]) + "\n", encoding="utf-8")
    report = await D.import_google_maps_file(state, config, path)
    assert report.found == 2 and report.new_companies == 2


@pytest.mark.asyncio
async def test_import_google_maps_file_handles_csv(state, config, tmp_path):
    path = tmp_path / "results.csv"
    path.write_text(
        "title,category,web_site,phone,review_rating,review_count,latitude,longitude,place_id\n"
        "Bay Roofing,Roofer,https://bayroofing.test,+1 555 0101,4.5,20,30.2,-97.8,ChIJ999\n",
        encoding="utf-8",
    )
    report = await D.import_google_maps_file(state, config, path)
    assert report.new_companies == 1
    company = await state.get_company_by_external_id("gmaps:ChIJ999")
    assert company is not None and company.review_count == 20
    assert company.domain == "bayroofing.test"


@pytest.mark.asyncio
async def test_import_google_maps_file_requires_confirmed_signals(config, tmp_path):
    with tempfile.TemporaryDirectory() as tmp:
        sm = StateManager(os.path.join(tmp, "test.db"))
        await sm.init_db()
        path = tmp_path / "rows.jsonl"
        path.write_text(json.dumps({"title": "Acme", "place_id": "1"}) + "\n", encoding="utf-8")
        report = await D.import_google_maps_file(sm, config, path)
        assert report.stopped == "no confirmed signals"
        assert report.new_companies == 0


@pytest.mark.asyncio
async def test_import_google_maps_file_missing_file(config, state, tmp_path):
    report = await D.import_google_maps_file(state, config, tmp_path / "missing.jsonl")
    assert report.errors and "not found" in report.errors[0]


# ── Richer company fields ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_discovery_stores_address_coordinates_and_rating(state, config, monkeypatch):
    biz = D.Business(
        name="Acme Dental", domain="acmedental.test", website="https://acmedental.test",
        phone="+1 555 0100", address="1 Main St", latitude=30.1, longitude=-97.7,
        rating=4.8, review_count=42, category="Dentist", provider="fake_listings",
    )
    provider = FakeListings([[biz]])
    monkeypatch.setitem(D.PROVIDERS, provider.key, provider)
    q = D.DiscoveryQuery(term="dentist", location="Austin, TX",
                         coordinate="30.2672,-97.7431,5")
    report = await D.run_discovery(state, config, provider.key, [q])
    assert report.new_companies == 1
    company = await state.get_company_by_domain("acmedental.test")
    assert company.address == "1 Main St" and company.phone == "+1 555 0100"
    assert company.latitude == 30.1 and company.longitude == -97.7
    assert company.rating == 4.8 and company.review_count == 42


@pytest.mark.asyncio
async def test_rediscovery_enriches_existing_company_without_duplicating(state, config, monkeypatch):
    first = D.Business(name="Acme Legal", domain="acme.test", location="Austin, TX",
                       provider="fake_listings")
    second = D.Business(name="Acme", domain="acme.test", phone="+1 555 0100",
                        address="2 Oak St", rating=4.2, review_count=11,
                        provider="fake_listings")
    provider = FakeListings([[first], [second]])
    monkeypatch.setitem(D.PROVIDERS, provider.key, provider)
    q = D.DiscoveryQuery(term="dentist", location="Austin, TX",
                         coordinate="30.2672,-97.7431,5")
    await D.run_discovery(state, config, provider.key, [q])
    await D.run_discovery(state, config, provider.key, [q])
    company = await state.get_company_by_domain("acme.test")
    assert company.phone == "+1 555 0100" and company.address == "2 Oak St"
    assert company.rating == 4.2 and company.review_count == 11
    # Descriptive fields are fill-only: a later provider never renames it.
    assert company.name == "Acme Legal"


@pytest.mark.asyncio
async def test_google_maps_row_merges_into_phone_only_osm_company(state, config, monkeypatch):
    osm = D.Business(name="Simon & Associates", external_id="osm:node/1",
                     phone="+61 2 9772 3133", category="lawyer", location="Sydney, NSW",
                     provider="fake_listings")
    gmaps = D.Business(name="Simon & Associates", external_id="gmaps:ChIJx",
                       phone="+61297723133", address="Level 5, 1 George St",
                       latitude=-33.86, longitude=151.2, rating=4.5, review_count=12,
                       category="Lawyer", provider="fake_listings")
    provider = FakeListings([[osm], [gmaps]])
    monkeypatch.setitem(D.PROVIDERS, provider.key, provider)
    q = D.DiscoveryQuery(term="lawyer", location="Sydney, NSW",
                         coordinate="-33.8688,151.2093,5")
    first = await D.run_discovery(state, config, provider.key, [q])
    second = await D.run_discovery(state, config, provider.key, [q])
    assert first.new_companies == 1
    assert second.new_companies == 0 and second.known_companies == 1
    company = await state.get_company_by_external_id("osm:node/1")
    assert company.address == "Level 5, 1 George St"
    assert company.latitude == -33.86 and company.rating == 4.5
    assert company.review_count == 12
    # Same business, one row.
    merged = await state.get_company_by_phone("+61 2 9772 3133")
    assert merged.id == company.id


# ── Resumable discovery ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_resume_continues_unfinished_queries(state, config, monkeypatch):
    provider = FakeListings(exhaust_on=2)
    monkeypatch.setitem(D.PROVIDERS, provider.key, provider)
    queries = [D.DiscoveryQuery(term="dentist", location=c,
                                coordinate=f"30.26{i},-97.74{i},5")
               for i, c in enumerate(("A", "B", "C"))]
    first = await D.run_discovery(state, config, provider.key, queries)
    assert first.stopped == "allowance used up"
    assert len(provider.calls) == 2
    rec = (await state.get_runs())[0]
    assert rec["status"] == "partial"
    plan = await state.resumable_discovery_queries(provider.key)
    assert plan is not None and len(plan["queries"]) == 2 and plan["total"] == 3

    provider.exhaust_on = None
    resumed = await D.run_discovery(state, config, provider.key, queries, resume=True)
    assert resumed.resumed is True
    assert resumed.queries == 2 and len(provider.calls) == 4
    assert resumed.stopped == ""
    plan = await state.resumable_discovery_queries(provider.key)
    assert plan is None
    assert (await state.get_runs())[0]["status"] == "completed"


@pytest.mark.asyncio
async def test_resume_retries_a_failed_query(state, config, monkeypatch):
    provider = FakeListings(fail_on=2)
    monkeypatch.setitem(D.PROVIDERS, provider.key, provider)
    queries = [D.DiscoveryQuery(term="dentist", location=c,
                                coordinate=f"30.26{i},-97.74{i},5")
               for i, c in enumerate(("A", "B", "C"))]
    first = await D.run_discovery(state, config, provider.key, queries)
    assert first.new_companies == 0 and first.errors and "boom" in first.errors[0]
    plan = await state.resumable_discovery_queries(provider.key)
    assert plan is not None and [q["term"] for q in plan["queries"]] == ["dentist"]
    assert plan["queries"][0]["status"] == "failed"
    assert plan["queries"][0]["location"] == "B"

    provider.fail_on = None
    provider.batches = [[D.Business(name="B Co", domain="b.test", provider=provider.key)]]
    resumed = await D.run_discovery(state, config, provider.key, queries, resume=True)
    assert resumed.new_companies == 1 and len(provider.calls) == 4
    assert await state.resumable_discovery_queries(provider.key) is None


@pytest.mark.asyncio
async def test_resume_without_a_plan_starts_fresh(state, config, monkeypatch):
    provider = FakeListings()
    monkeypatch.setitem(D.PROVIDERS, provider.key, provider)
    q = D.DiscoveryQuery(term="dentist", location="Austin, TX",
                         coordinate="30.2672,-97.7431,5")
    report = await D.run_discovery(state, config, provider.key, [q], resume=True)
    assert report.resumed is False and len(provider.calls) == 1


# ── Saved discovery provider selection ────────────────────────────────


def test_cli_without_provider_uses_saved_selection(monkeypatch, capsys):
    from types import SimpleNamespace

    from sellbird import config as cfg
    from sellbird.cli import cmd_discover
    from sellbird.state import StateManager

    async def init_db(self):
        pass

    async def get_setting(self, key, default=""):
        return "serper" if key == "discovery_provider" else default

    monkeypatch.setattr(StateManager, "init_db", init_db)
    monkeypatch.setattr(StateManager, "get_setting", get_setting)
    monkeypatch.setattr(cfg, "load_env",
                        lambda: SimpleNamespace(model_dump=lambda: {}))
    args = SimpleNamespace(provider="", providers=False, estimate=False, city="",
                           depth=30, limit=100, max_spend=1.0, no_profile=True)
    with pytest.raises(SystemExit) as exc:
        cmd_discover(args)
    assert exc.value.code == 1
    assert "SERPER_API_KEY" in capsys.readouterr().out


# ── Established-business fit signal ───────────────────────────────────


def test_fit_adds_established_bonus_from_rating_and_reviews(config):
    industry = config.icp.industries[0]
    base = company_fit({"industry": industry}, [], [], config)
    rated = company_fit({"industry": industry, "rating": 4.8, "review_count": 42},
                        [], [], config)
    assert rated[0] == base[0] + 5
    assert any("established" in reason for reason in rated[1])
    reviews_only = company_fit({"industry": industry, "review_count": 12}, [], [], config)
    assert reviews_only[0] == base[0] + 5
    low = company_fit({"industry": industry, "rating": 3.2, "review_count": 2},
                      [], [], config)
    assert low[0] == base[0]


def test_fit_reads_rating_from_observations_too(config):
    industry = config.icp.industries[0]
    base = company_fit({"industry": industry}, [], [], config)
    obs = [{"signal_code": "REVIEW_RATING", "value_num": 4.5},
           {"signal_code": "REVIEW_COUNT", "value_num": 30.0}]
    scored = company_fit({"industry": industry}, [], obs, config)
    assert scored[0] == base[0] + 5
