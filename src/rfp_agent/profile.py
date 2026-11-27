"""CompanyProfile: what a company does and which set-asides it can bid on. Loaded from TOML."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from rfp_agent.models import ELIGIBILITIES

# Holding one of these also makes a firm a small business, and EDWOSB firms also qualify for WOSB.
_IMPLIES: dict[str, set[str]] = {
    "8a": {"small_business"},
    "wosb": {"small_business"},
    "edwosb": {"small_business", "wosb"},
    "sdvosb": {"small_business", "vosb"},
    "vosb": {"small_business"},
    "hubzone": {"small_business"},
}


@dataclass
class CompanyProfile:
    name: str
    naics: list[str] = field(default_factory=list)
    eligibilities: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    states: list[str] = field(default_factory=list)  # two-letter codes; empty = anywhere
    min_days_to_deadline: int = 10

    def __post_init__(self) -> None:
        unknown = set(self.eligibilities) - set(ELIGIBILITIES)
        if unknown:
            raise ValueError(f"unknown eligibilities {sorted(unknown)}; use any of {ELIGIBILITIES}")
        self.naics = [str(n).strip() for n in self.naics]
        self.keywords = [k.lower().strip() for k in self.keywords if k.strip()]
        self.states = [s.upper().strip() for s in self.states]

    def eligible_for(self) -> set[str]:
        """Every set-aside category this firm can bid on, including implied ones."""
        out = set(self.eligibilities)
        for e in self.eligibilities:
            out |= _IMPLIES.get(e, set())
        return out


def load_profile(path: str | Path) -> CompanyProfile:
    path = Path(path)
    if path.suffix != ".toml":
        raise ValueError("profile must be a .toml file")
    data = tomllib.loads(path.read_text())
    return CompanyProfile(**data.get("company", data))
