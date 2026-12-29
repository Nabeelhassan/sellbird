"""The People tab's endpoint serves every prospect, not just the newest 200,
so the frontend can search, filter and virtualize the whole list."""

import asyncio
import sqlite3

from tests.test_dashboard_signals import client  # noqa: F401  (fixture)
from sellbird.state import StateManager


def test_prospects_endpoint_returns_every_prospect(client):
    asyncio.run(StateManager(str(client.db_path)).init_db())
    with sqlite3.connect(client.db_path) as conn:
        conn.executemany(
            "INSERT INTO prospects (id, first_name, email, email_status, status, created_at) "
            "VALUES (?, ?, ?, 'guess', 'new', ?)",
            [
                (f"p{i}", f"P{i}", f"p{i}@x.test",
                 f"2026-10-20T09:{i // 60:02d}:{i % 60:02d}")
                for i in range(205)
            ],
        )
    data = client.get("/api/prospects").json()
    assert len(data) == 205
    assert data[0]["id"] == "p204"
    assert data[-1]["id"] == "p0"
