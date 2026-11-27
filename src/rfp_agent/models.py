"""The Opportunity record and the code that turns SAM.gov API rows and CSV rows into it."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, fields
from datetime import UTC, date, datetime
from typing import Any

# SAM.gov set-aside codes -> the eligibility a company needs to bid.
# None means the notice is open to everyone (no set-aside).
SET_ASIDE_CATEGORY: dict[str, str] = {
    "SBA": "small_business",
    "SBP": "small_business",
    "ESB": "small_business",
    "8A": "8a",
    "8AN": "8a",
    "WOSB": "wosb",
    "WOSBSS": "wosb",
    "EDWOSB": "edwosb",
    "EDWOSBSS": "edwosb",
    "SDVOSBC": "sdvosb",
    "SDVOSBS": "sdvosb",
    "VSA": "vosb",
    "VSS": "vosb",
    "HZC": "hubzone",
    "HZS": "hubzone",
    "ISBEE": "indian",
    "IEE": "indian",
    "BICIV": "indian",
    "LAS": "local_area",
}

ELIGIBILITIES = sorted(set(SET_ASIDE_CATEGORY.values()))


@dataclass
class Opportunity:
    notice_id: str
    title: str
    solicitation_number: str = ""
    agency: str = ""
    posted_date: date | None = None
    type: str = ""
    set_aside_code: str = ""
    set_aside: str = ""
    response_deadline: datetime | None = None
    naics_code: str = ""
    classification_code: str = ""
    active: bool = True
    pop_city: str = ""
    pop_state: str = ""
    pop_country: str = ""
    contact_name: str = ""
    contact_email: str = ""
    ui_link: str = ""
    description: str = ""  # full text from the CSV extract, or a URL from the API
    source: str = ""  # "api" or "extract"

    @property
    def set_aside_category(self) -> str | None:
        return SET_ASIDE_CATEGORY.get(self.set_aside_code.upper())

    def days_to_deadline(self, now: datetime | None = None) -> float | None:
        if self.response_deadline is None:
            return None
        now = now or datetime.now(UTC)
        return (self.response_deadline - now).total_seconds() / 86400

    def is_open(self, now: datetime | None = None) -> bool:
        """Active notice whose response deadline is still in the future."""
        days = self.days_to_deadline(now)
        return self.active and days is not None and days > 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["posted_date"] = self.posted_date.isoformat() if self.posted_date else None
        d["response_deadline"] = self.response_deadline.isoformat() if self.response_deadline else None
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Opportunity:
        known = {f.name for f in fields(cls)}
        kw = {k: v for k, v in d.items() if k in known}
        kw["posted_date"] = parse_date(d.get("posted_date"))
        kw["response_deadline"] = parse_datetime(d.get("response_deadline"))
        return cls(**kw)

    def summary(self) -> dict[str, Any]:
        """A short view for tool results and search lists."""
        return {
            "notice_id": self.notice_id,
            "title": self.title,
            "agency": self.agency,
            "type": self.type,
            "naics_code": self.naics_code,
            "set_aside": self.set_aside or "None",
            "response_deadline": self.response_deadline.isoformat() if self.response_deadline else None,
            "place": ", ".join(p for p in (self.pop_city, self.pop_state) if p),
            "link": self.ui_link,
        }


def parse_date(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def parse_datetime(value: Any) -> datetime | None:
    """Parse SAM.gov deadlines. They come as full ISO with offset, naive ISO, or a bare date.

    Naive values are treated as UTC. A bare date means the end of that day.
    """
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
        if len(text) == 10:  # bare date: give the bidder the whole day
            dt = dt.replace(hour=23, minute=59)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def clean_code(value: Any) -> str:
    """Set-aside codes sometimes arrive as JSON lists like '["SBA"]'. Return the first plain code."""
    text = str(value or "").strip()
    if text.startswith("["):
        try:
            items = json.loads(text)
            text = str(items[0]) if items else ""
        except (ValueError, IndexError):
            text = re.sub(r"[\[\]\"]", "", text)
    return text.strip().upper()


def _name(obj: Any) -> str:
    """API place fields are {"code": .., "name": ..}; prefer the code for states, name otherwise."""
    if isinstance(obj, dict):
        return str(obj.get("code") or obj.get("name") or "")
    return str(obj or "")


def from_api(row: dict[str, Any]) -> Opportunity:
    """Normalize one item of the API's `opportunitiesData` list."""
    pop = row.get("placeOfPerformance") or {}
    city = pop.get("city") or {}
    code = clean_code(row.get("typeOfSetAside"))
    contacts = row.get("pointOfContact") or []
    primary = next((c for c in contacts if c.get("type") == "primary"), contacts[0] if contacts else {})
    return Opportunity(
        notice_id=str(row.get("noticeId", "")),
        title=(row.get("title") or "").strip(),
        solicitation_number=row.get("solicitationNumber") or "",
        agency=row.get("fullParentPathName") or "",
        posted_date=parse_date(row.get("postedDate")),
        type=row.get("type") or "",
        set_aside_code="" if code == "NONE" else code,
        set_aside=row.get("typeOfSetAsideDescription") or "",
        response_deadline=parse_datetime(row.get("responseDeadLine")),
        naics_code=str(row.get("naicsCode") or ""),
        classification_code=str(row.get("classificationCode") or ""),
        active=str(row.get("active", "Yes")).lower() in ("yes", "true", "1"),
        pop_city=city.get("name", "") if isinstance(city, dict) else str(city),
        pop_state=_name(pop.get("state")),
        pop_country=_name(pop.get("country")),
        contact_name=(primary or {}).get("fullName") or "",
        contact_email=(primary or {}).get("email") or "",
        ui_link=row.get("uiLink") or "",
        description=row.get("description") or "",
        source="api",
    )


def from_csv_row(row: dict[str, str]) -> Opportunity:
    """Normalize one row of the public ContractOpportunitiesFullCSV extract."""
    code = clean_code(row.get("SetASideCode"))
    return Opportunity(
        notice_id=row.get("NoticeId", ""),
        title=(row.get("Title") or "").strip(),
        solicitation_number=row.get("Sol#", ""),
        agency=".".join(p for p in (row.get("Department/Ind.Agency"), row.get("Sub-Tier"), row.get("Office")) if p),
        posted_date=parse_date(row.get("PostedDate")),
        type=row.get("Type", ""),
        set_aside_code="" if code == "NONE" else code,
        set_aside=row.get("SetASide", ""),
        response_deadline=parse_datetime(row.get("ResponseDeadLine")),
        naics_code=row.get("NaicsCode", ""),
        classification_code=row.get("ClassificationCode", ""),
        active=row.get("Active", "Yes").lower() == "yes",
        pop_city=row.get("PopCity", ""),
        pop_state=row.get("PopState", ""),
        pop_country=row.get("PopCountry", ""),
        contact_name=row.get("PrimaryContactFullname", ""),
        contact_email=row.get("PrimaryContactEmail", ""),
        ui_link=row.get("Link", ""),
        description=row.get("Description", ""),
        source="extract",
    )
