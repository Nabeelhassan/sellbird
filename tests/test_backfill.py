"""Backfill prioritises convertible companies and retries sooner."""

import asyncio
import sqlite3

from sellbird.state import StateManager


def _seed(db_path):
    state = StateManager(db_path=str(db_path))
    asyncio.run(state.init_db())
    with sqlite3.connect(db_path) as c:
        c.executemany(
            "INSERT INTO companies (id, name, domain, industry, location, source) "
            "VALUES (?, ?, ?, ?, ?, 'discover:test')",
            [
                ("rest", "Cafe One", "cafe.example", "cafe", "Austin, TX"),
                ("legal", "Law One", "law.example", "lawyer", "Austin, TX"),
                ("dental", "Dental One", "dent.example", "dentist", "London, UK"),
                ("legal-to", "Law Two", "law2.example", "lawyer", "Toronto, ON"),
            ],
        )
        # Checked 2 days ago: inside the new 7-day stale window, not due yet.
        c.execute("UPDATE companies SET prospects_checked_at = datetime('now', '-2 days') "
                  "WHERE id = 'rest'")
    return state


def test_high_value_sectors_and_main_cities_come_first(tmp_path):
    db = tmp_path / "sellbird.db"
    state = _seed(db)
    rows = asyncio.run(state.companies_needing_prospects(limit=2))
    assert [r["id"] for r in rows] == ["legal", "legal-to"]
    rows = asyncio.run(state.companies_needing_prospects(limit=4))
    assert [r["id"] for r in rows] == ["legal", "legal-to", "dental"]
    assert "rest" not in [r["id"] for r in rows]


def test_sites_checked_nobody_are_retried_after_seven_days(tmp_path):
    db = tmp_path / "sellbird.db"
    state = _seed(db)
    with sqlite3.connect(db) as c:
        c.execute("UPDATE companies SET prospects_checked_at = datetime('now', '-8 days') "
                  "WHERE id = 'rest'")
    rows = asyncio.run(state.companies_needing_prospects(limit=10))
    assert "rest" in [r["id"] for r in rows]
