import json
from datetime import UTC, date, datetime

import httpx
import pytest

from rfp_agent.sam_client import BudgetExceeded, SamClient, SamError, load_api_key, load_cached_pages

SECRET = "super-secret-key"


def page(n: int, total: int = 1500) -> dict:
    return {"totalRecords": total, "opportunitiesData": [{"noticeId": f"id{i}", "title": "t"} for i in range(n)]}


def make_client(tmp_path, handler, budget=3):
    return SamClient(api_key=SECRET, transport=httpx.MockTransport(handler), cache_dir=tmp_path, daily_budget=budget)


def test_search_caches_and_logs_without_key(tmp_path):
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        assert req.headers["user-agent"] == "rfp-agent/0.1"
        assert req.url.params["offset"] == "0" and req.url.params["limit"] == "1000"
        return httpx.Response(200, json=page(3))

    c = make_client(tmp_path, handler)
    a = c.search(date(2026, 11, 1), date(2026, 11, 8))
    b = c.search(date(2026, 11, 1), date(2026, 11, 8))  # served from cache
    assert a == b and len(calls) == 1 and c.calls_today() == 1
    for f in tmp_path.iterdir():
        assert SECRET not in f.read_text()


def test_fetch_recent_pages_by_index(tmp_path):
    def handler(req):
        p = int(req.url.params["offset"])
        return httpx.Response(200, json=page(1000 if p == 0 else 500))

    rows = make_client(tmp_path, handler).fetch_recent(days=7, max_pages=5, today=date(2026, 11, 26))
    assert len(rows) == 1500
    assert len(load_cached_pages(tmp_path)) == 1500


def test_budget_enforced(tmp_path):
    c = make_client(tmp_path, lambda r: httpx.Response(200, json=page(1)), budget=1)
    c.search(date(2026, 11, 1), date(2026, 11, 2))
    with pytest.raises(BudgetExceeded):
        c.search(date(2026, 11, 3), date(2026, 11, 4))


def test_error_message_hides_key(tmp_path):
    c = make_client(tmp_path, lambda r: httpx.Response(429, text=f"rate limited for {SECRET}"))
    with pytest.raises(SamError) as e:
        c.search(date(2026, 11, 1), date(2026, 11, 2))
    assert SECRET not in str(e.value) and "429" in str(e.value)


def test_network_error_hides_key(tmp_path):
    def handler(req):
        raise httpx.ConnectError(f"failed {req.url}")

    with pytest.raises(SamError) as e:
        make_client(tmp_path, handler).search(date(2026, 11, 1), date(2026, 11, 2))
    assert SECRET not in str(e.value)


def test_range_limit_and_no_live(tmp_path):
    c = make_client(tmp_path, lambda r: httpx.Response(200, json=page(1)))
    with pytest.raises(SamError):
        c.search(date(2025, 1, 1), date(2026, 6, 1))
    with pytest.raises(SamError):
        c.search(date(2026, 1, 1), date(2026, 1, 2), allow_live=False)


def test_old_log_lines_do_not_count(tmp_path):
    (tmp_path / "calls.log").write_text("2020-01-01T00:00:00+00:00\t{}\tstatus=200\n")
    c = make_client(tmp_path, lambda r: httpx.Response(200, json=page(1)))
    assert c.calls_today() == 0
    today = datetime.now(UTC).date().isoformat()
    (tmp_path / "calls.log").write_text(f"{today}T01:00:00\t{json.dumps({})}\n")
    assert c.calls_today() == 1


def test_load_api_key_prefers_env(monkeypatch):
    monkeypatch.setenv("SAM_API_KEY", "from-env")
    assert load_api_key() == "from-env"
