"""Load sources, merge them, keep open notices, and save/load the normalized store (jsonl)."""

from __future__ import annotations

import csv
import json
import sys
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path

from rfp_agent.config import USER_AGENT, raw_dir, store_path
from rfp_agent.models import Opportunity, from_api, from_csv_row

# Public daily extract of all active Contract Opportunities. No API key needed (checked 2026-11-26).
EXTRACT_URL = "https://falextracts.s3.amazonaws.com/Contract%20Opportunities/datagov/ContractOpportunitiesFullCSV.csv"
EXTRACT_FILE = "ContractOpportunitiesFullCSV.csv"


def download_extract(dest: Path | None = None, client=None) -> Path:
    """Download the public CSV extract (~230 MB) to data/raw/. Streams to disk."""
    import httpx

    dest = dest or raw_dir() / EXTRACT_FILE
    dest.parent.mkdir(parents=True, exist_ok=True)
    client = client or httpx.Client(timeout=300, headers={"User-Agent": USER_AGENT})
    tmp = dest.with_suffix(".part")
    with client.stream("GET", EXTRACT_URL) as resp:
        resp.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in resp.iter_bytes():
                f.write(chunk)
    tmp.replace(dest)
    return dest


def read_extract(path: Path, open_only: bool = True, now: datetime | None = None) -> Iterator[Opportunity]:
    """Yield Opportunities from the CSV extract. The file is Windows-1252 encoded, not UTF-8."""
    csv.field_size_limit(sys.maxsize)  # some descriptions are very long
    now = now or datetime.now(UTC)
    with path.open(encoding="cp1252", errors="replace", newline="") as f:
        for row in csv.DictReader(f):
            opp = from_csv_row(row)
            if not open_only or opp.is_open(now):
                yield opp


def merge(api: Iterable[Opportunity], extract: Iterable[Opportunity]) -> list[Opportunity]:
    """Combine sources by notice_id. API rows win, but take the extract's description text
    when the API only gives a URL to it."""
    by_id: dict[str, Opportunity] = {o.notice_id: o for o in extract}
    for o in api:
        old = by_id.get(o.notice_id)
        if old and old.description and o.description.startswith("http"):
            o.description = old.description
        by_id[o.notice_id] = o
    return list(by_id.values())


def open_only(opps: Iterable[Opportunity], now: datetime | None = None) -> list[Opportunity]:
    now = now or datetime.now(UTC)
    return [o for o in opps if o.is_open(now)]


def save(opps: Iterable[Opportunity], path: Path | None = None) -> int:
    path = path or store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w") as f:
        for o in opps:
            f.write(json.dumps(o.to_dict()) + "\n")
            n += 1
    return n


def load(path: Path | None = None) -> list[Opportunity]:
    path = path or store_path()
    if not path.exists():
        return []
    with path.open() as f:
        return [Opportunity.from_dict(json.loads(line)) for line in f if line.strip()]


def build_store(api_rows: list[dict], extract_path: Path | None, path: Path | None = None,
                now: datetime | None = None) -> dict[str, int]:
    """Normalize, merge, keep open notices, and save. Returns counts for reporting."""
    now = now or datetime.now(UTC)
    api = [from_api(r) for r in api_rows]
    extract = list(read_extract(extract_path, open_only=False, now=now)) if extract_path else []
    merged = merge(api, extract)
    kept = open_only(merged, now)
    saved = save(kept, path)
    return {"api_rows": len(api), "extract_rows": len(extract), "merged": len(merged), "open_saved": saved}
