"""SAM.gov Opportunities API client with a disk cache and a daily call budget.

Personal API keys can have very low daily limits, so:
- every raw response is cached in data/raw/ and reused instead of calling again;
- every live call is logged (without the key) in data/raw/calls.log;
- a daily budget (default 3 live calls) is enforced from that log.

The API key is read at runtime from SAM_API_KEY or the macOS Keychain. It is never written
to disk, logged, or put in an exception message.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from rfp_agent.config import USER_AGENT, raw_dir

API_URL = "https://api.sam.gov/opportunities/v2/search"
KEYCHAIN_SERVICE = "sam-gov-api"
KEYCHAIN_ACCOUNT = "gss-18"
MAX_PAGE = 1000  # the API's largest page size


class SamError(RuntimeError):
    """Raised for API failures. Messages never contain the API key."""


class BudgetExceeded(SamError):
    pass


def load_api_key() -> str:
    """SAM_API_KEY if set, else the macOS Keychain entry. Raises SamError if neither works."""
    key = os.environ.get("SAM_API_KEY", "").strip()
    if key:
        return key
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", KEYCHAIN_ACCOUNT, "-w"],
            capture_output=True, text=True, check=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise SamError("no SAM_API_KEY env var and no Keychain entry 'sam-gov-api'") from e
    key = out.stdout.strip()
    if not key:
        raise SamError("Keychain entry 'sam-gov-api' is empty")
    return key


def _fmt(d: date) -> str:
    return d.strftime("%m/%d/%Y")


def cache_file(posted_from: date, posted_to: date, page: int, limit: int, folder: Path | None = None) -> Path:
    folder = folder or raw_dir()
    return folder / f"sam_{posted_from.isoformat()}_{posted_to.isoformat()}_p{page}_l{limit}.json"


class SamClient:
    def __init__(self, api_key: str | None = None, transport: httpx.BaseTransport | None = None,
                 cache_dir: Path | None = None, daily_budget: int = 3, key_loader=load_api_key) -> None:
        self._api_key = api_key
        self._key_loader = key_loader
        self.cache_dir = cache_dir or raw_dir()
        self.daily_budget = daily_budget
        self._http = httpx.Client(transport=transport, timeout=60, headers={"User-Agent": USER_AGENT})

    # --- call budget -------------------------------------------------------------------------
    @property
    def log_path(self) -> Path:
        return self.cache_dir / "calls.log"

    def calls_today(self) -> int:
        if not self.log_path.exists():
            return 0
        today = datetime.now(UTC).date().isoformat()
        return sum(1 for line in self.log_path.read_text().splitlines() if line.startswith(today))

    def _log_call(self, params: dict[str, Any], status: int, total: int | None, n: int) -> None:
        safe = {k: v for k, v in params.items() if k != "api_key"}
        line = f"{datetime.now(UTC).isoformat()}\t{json.dumps(safe)}\tstatus={status}\ttotal={total}\tn={n}\n"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a") as f:
            f.write(line)

    # --- fetching ----------------------------------------------------------------------------
    def search(self, posted_from: date, posted_to: date, page: int = 0, limit: int = MAX_PAGE,
               allow_live: bool = True) -> dict[str, Any]:
        """One page of results. Served from cache when present; otherwise one live call.

        Note: the API's `offset` parameter is a PAGE INDEX, not a record offset
        (offset=1 with limit=1000 returns records 1001-2000). Learned the hard way.
        """
        if (posted_to - posted_from).days > 365:
            raise SamError("SAM.gov allows at most a 1-year posted date range")
        path = cache_file(posted_from, posted_to, page, limit, self.cache_dir)
        if path.exists():
            return json.loads(path.read_text())
        if not allow_live:
            raise SamError(f"not cached and live calls disabled: {path.name}")
        if self.calls_today() >= self.daily_budget:
            raise BudgetExceeded(f"daily live-call budget of {self.daily_budget} used up; use the cache")
        params = {"postedFrom": _fmt(posted_from), "postedTo": _fmt(posted_to), "limit": limit, "offset": page}
        key = self._api_key or self._key_loader()
        try:
            resp = self._http.get(API_URL, params={**params, "api_key": key})
        except httpx.HTTPError as e:
            # httpx messages can include the URL (and so the key); keep only the error type.
            raise SamError(f"network error calling SAM.gov: {type(e).__name__}") from None
        body: dict[str, Any] = {}
        if resp.status_code == 200:
            body = resp.json()
        self._log_call(params, resp.status_code, body.get("totalRecords"), len(body.get("opportunitiesData") or []))
        if resp.status_code != 200:
            raise SamError(f"SAM.gov returned HTTP {resp.status_code}: {resp.text[:200].replace(key, '***')}")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body))
        return body

    def fetch_recent(self, days: int = 7, max_pages: int = 1, today: date | None = None,
                     allow_live: bool = True) -> list[dict[str, Any]]:
        """Fetch notices posted in the last `days` days, up to `max_pages` pages of 1000."""
        today = today or datetime.now(UTC).date()
        start = today - timedelta(days=days)
        rows: list[dict[str, Any]] = []
        for page in range(max_pages):
            body = self.search(start, today, page=page, allow_live=allow_live)
            batch = body.get("opportunitiesData") or []
            rows.extend(batch)
            if len(batch) < MAX_PAGE or len(rows) >= int(body.get("totalRecords") or 0):
                break
        return rows


def load_cached_pages(folder: Path | None = None) -> list[dict[str, Any]]:
    """All rows from every cached API page on disk (no network)."""
    folder = folder or raw_dir()
    rows: list[dict[str, Any]] = []
    for path in sorted(folder.glob("sam_*.json")):
        rows.extend(json.loads(path.read_text()).get("opportunitiesData") or [])
    return rows
