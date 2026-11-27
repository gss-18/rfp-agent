from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from rfp_agent.models import Opportunity
from rfp_agent.profile import CompanyProfile

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


@pytest.fixture
def now() -> datetime:
    return NOW


def make_opp(**kw) -> Opportunity:
    base = dict(
        notice_id="n1", title="Cloud data analytics platform support", agency="DEPT OF X", type="Solicitation",
        naics_code="541512", set_aside_code="SBA", set_aside="Small Business Set Aside - Total",
        response_deadline=NOW + timedelta(days=30), posted_date=date(2026, 11, 20), pop_state="GA",
        active=True, source="api",
    )
    base.update(kw)
    return Opportunity(**base)


@pytest.fixture
def profile() -> CompanyProfile:
    return CompanyProfile(
        name="Test IT", naics=["541511", "541512", "541519"], eligibilities=["small_business"],
        keywords=["data", "analytics", "cloud", "ai", "software"], states=["GA"], min_days_to_deadline=10,
    )


@pytest.fixture(autouse=True)
def isolate_data(tmp_path, monkeypatch):
    """Never touch the real data/ folder or the real API key from tests."""
    monkeypatch.setenv("RFP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SAM_API_KEY", "test-key-not-real")
