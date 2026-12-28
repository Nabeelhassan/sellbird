"""Backfilled prospects are scored, not stored at 0."""

from types import SimpleNamespace

import pytest

from sellbird.agents.scout import Scout
from sellbird.config import ComplianceConfig
from sellbird.models.prospect import Prospect


class FakeState:
    def __init__(self):
        self.added = []
        self.checked = []

    async def companies_needing_prospects(self, limit=10, **kw):
        return [{"id": "c1", "domain": "acme.test", "name": "Acme Clinic",
                 "industry": "clinic", "phone": "+1-512-555-0100"}]

    async def mark_prospects_checked(self, company_id):
        self.checked.append(company_id)

    async def add_prospect(self, prospect):
        self.added.append(prospect)
        return "p1"

    async def prospect_exists(self, **kw):
        return False

    async def get_setting(self, key, default=None):
        return default


class FakeBrain:
    async def think_json(self, *a, **k):
        return None  # falls back to the deterministic heuristic


def make_scout():
    config = SimpleNamespace(
        product=SimpleNamespace(description="Custom software for clinics"),
        icp=SimpleNamespace(titles=["Owner", "Founder"], industries=["clinic"],
                            geography=[], company_size="10-500"),
        channels=SimpleNamespace(linkedin=SimpleNamespace(enabled=False)),
        compliance=ComplianceConfig(do_not_contact=[]),
    )
    scout = Scout(FakeBrain(), FakeState(), config, SimpleNamespace(hunter_api_key=""))

    async def contacts(company_id, domain, **kw):
        return [Prospect(first_name="Jo", last_name="Li", title="Founder",
                         company="Acme Clinic", company_id=company_id,
                         email="jo@acme.test", email_status="guess",
                         industry="clinic")]
    scout._contacts_from_company = contacts
    return scout


@pytest.mark.asyncio
async def test_backfilled_prospects_get_a_score_and_company_phone():
    scout = make_scout()
    assert await scout._prospect_via_known_companies() == 1
    assert scout.state.added[0].score >= 30
    assert scout.state.added[0].phone == "+1-512-555-0100"
