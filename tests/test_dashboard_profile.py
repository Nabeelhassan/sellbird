"""The profile run drains every waiting site in batches, reports progress while
it runs, and stops between batches when the dashboard's Stop is pressed."""

import asyncio
import sqlite3
import time

import sellbird.dashboard as dash
import sellbird.pipeline as pipeline
from tests.test_dashboard_signals import client  # noqa: F401  (fixture)
from sellbird.state import StateManager


def _seed_companies(db, n):
    asyncio.run(StateManager(str(db)).init_db())
    with sqlite3.connect(db) as conn:
        conn.executemany(
            "INSERT INTO companies (id, name, domain) VALUES (?, ?, ?)",
            [(f"c{i}", f"Company {i}", f"co{i}.example") for i in range(n)],
        )


def _set_paused(db, value):
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('discovery_paused', ?)",
                     (value,))


def _wait_for_run(client):
    for _ in range(400):
        data = client.get("/api/discover/providers").json()
        if not data["running"]:
            return data
        time.sleep(0.01)
    raise AssertionError("profile run did not finish")


def test_profile_run_drains_every_pending_site_in_batches(client, monkeypatch):
    _seed_companies(client.db_path, 5)
    # A stale Stop must not block a fresh click.
    _set_paused(client.db_path, "stopped from dashboard")
    monkeypatch.setattr(dash, "PROFILE_BATCH", 2)
    remaining = [5]
    calls = []

    async def fake_profile(state, limit=100, stale_days=90, config=None):
        calls.append(limit)
        n = min(limit, remaining[0])
        remaining[0] -= n
        return n, n * 2, "run"

    monkeypatch.setattr(pipeline, "run_profile_stage", fake_profile)
    assert client.post("/api/profile/run").json() == {"success": True, "pending": 5}
    data = _wait_for_run(client)
    assert calls == [2, 2, 2]
    report = data["last_report"]
    assert report["profiled_companies"] == 5
    assert report["profile_observations"] == 10
    assert report["profile_total"] == 5
    assert report["profile_batches"] == 3
    assert "stopped" not in report


def test_profile_run_reports_live_progress_while_running(client, monkeypatch):
    _seed_companies(client.db_path, 5)
    monkeypatch.setattr(dash, "PROFILE_BATCH", 2)
    calls = []

    async def fake_profile(state, limit=100, stale_days=90, config=None):
        await asyncio.sleep(0.15)
        calls.append(limit)
        return (2 if len(calls) < 3 else 1), 4, "run"

    monkeypatch.setattr(pipeline, "run_profile_stage", fake_profile)
    assert client.post("/api/profile/run").json()["pending"] == 5
    seen = None
    for _ in range(100):
        data = client.get("/api/discover/providers").json()
        if data["running"] and data.get("last_report"):
            seen = data
            break
        time.sleep(0.01)
    assert seen is not None
    assert seen["running_kind"] == "profile"
    assert seen["last_report"]["profiled_companies"] >= 2
    assert seen["last_report"]["profile_total"] == 5
    _wait_for_run(client)


def test_profile_run_stops_between_batches(client, monkeypatch):
    _seed_companies(client.db_path, 5)
    monkeypatch.setattr(dash, "PROFILE_BATCH", 2)
    stopped_calls = []

    async def fake_profile(state, limit=100, stale_days=90, config=None):
        stopped_calls.append(limit)
        await state.set_setting("discovery_paused", "stopped from dashboard")
        return limit, 3, "run"

    monkeypatch.setattr(pipeline, "run_profile_stage", fake_profile)
    assert client.post("/api/profile/run").json()["pending"] == 5
    data = _wait_for_run(client)
    assert stopped_calls == [2]
    report = data["last_report"]
    assert report["profiled_companies"] == 2
    assert report["profile_batches"] == 1
    assert report["stopped"] == "stopped from dashboard"


def test_profile_run_with_nothing_pending(client):
    asyncio.run(StateManager(str(client.db_path)).init_db())
    assert client.post("/api/profile/run").json() == {"success": True, "pending": 0}
