"""Transparent, rule-based fit score (0-100) for one opportunity against one company profile.

Five parts add up to 100. Each part returns points plus a plain-English reason, so a person
can see exactly why a notice scored what it did. No machine learning, no LLM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from rfp_agent.models import Opportunity
from rfp_agent.profile import CompanyProfile

# --- Weights (sum to 100) ---------------------------------------------------------------------
# NAICS is the strongest signal: the agency picked it to describe the work, and size standards
# and many set-asides hang off it. A firm working outside its NAICS codes rarely wins.
W_NAICS = 35
# Set-aside decides who may bid at all. A set-aside the firm holds also means fewer competitors.
W_SET_ASIDE = 25
# Keywords in the title are a quick check that the work itself matches what the firm does.
W_KEYWORDS = 20
# Deadline: a strong proposal takes time. Too little time is a real but softer risk.
W_DEADLINE = 10
# Place of performance: local work is cheaper to staff, but much IT work is remote or national.
W_PLACE = 10

# If the notice is set aside for a group the firm does not belong to, it cannot legally bid.
# No amount of fit elsewhere fixes that, so the total is capped here.
INELIGIBLE_CAP = 10
# Set-aside, deadline and place only say the firm CAN bid, not that the work fits. If neither
# NAICS nor keywords show any match, the notice is capped below the "possible" band.
NO_RELEVANCE_CAP = 30


@dataclass
class FitResult:
    notice_id: str
    score: int
    band: str
    eligible: bool
    components: dict[str, int] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def band(score: int) -> str:
    if score >= 70:
        return "strong"
    if score >= 40:
        return "possible"
    return "weak"


def _naics(opp: Opportunity, p: CompanyProfile) -> tuple[int, str]:
    code = opp.naics_code.strip()
    if not code:
        # Unknown NAICS: give a little credit so keywords can still surface it.
        return 10, "notice lists no NAICS code"
    if code in p.naics:
        return W_NAICS, f"NAICS {code} is one of the firm's codes"
    # Same first 4 digits = same NAICS industry group (e.g. 5415xx computer systems design).
    if any(code[:4] == n[:4] for n in p.naics):
        return 20, f"NAICS {code} is in the same industry group as the firm's codes"
    return 0, f"NAICS {code} is outside the firm's codes"


def _set_aside(opp: Opportunity, p: CompanyProfile) -> tuple[int, str, bool]:
    cat = opp.set_aside_category
    if cat is None:
        if opp.set_aside_code:
            # A code we do not know: treat as open but say so, so a person checks it.
            return 10, f"unknown set-aside code {opp.set_aside_code}; check eligibility by hand", True
        # Full and open: anyone may bid, so eligibility is fine but competition is wide.
        return 15, "no set-aside (full and open competition)", True
    if cat in p.eligible_for():
        return W_SET_ASIDE, f"set aside for {cat}, which the firm holds", True
    return 0, f"set aside for {cat}, which the firm does not hold (cannot bid)", False


def _keywords(opp: Opportunity, p: CompanyProfile) -> tuple[int, str]:
    def hits(text: str) -> list[str]:
        low = text.lower()
        # Whole-word match so "AI" does not match "maintenance" or "chair".
        return [k for k in p.keywords if re.search(rf"\b{re.escape(k)}\b", low)]

    title_hits = hits(opp.title)
    if len(title_hits) >= 2:
        return W_KEYWORDS, f"title keywords: {', '.join(title_hits)}"
    if len(title_hits) == 1:
        return 12, f"title keyword: {title_hits[0]}"
    desc = "" if opp.description.startswith("http") else opp.description
    desc_hits = hits(desc)
    if desc_hits:
        # Description-only matches are weaker: long texts mention many things in passing.
        return 6, f"keywords only in description: {', '.join(desc_hits[:5])}"
    return 0, "no profile keywords in title or description"


def _deadline(opp: Opportunity, p: CompanyProfile, now: datetime | None) -> tuple[int, str]:
    days = opp.days_to_deadline(now)
    if days is None:
        return 0, "no response deadline listed"
    if days <= 0:
        return 0, "response deadline has passed"
    if days >= p.min_days_to_deadline:
        return W_DEADLINE, f"{days:.0f} days to respond (need {p.min_days_to_deadline})"
    if days >= p.min_days_to_deadline / 2:
        return 5, f"only {days:.0f} days to respond (want {p.min_days_to_deadline})"
    return 0, f"only {days:.1f} days to respond, too tight"


def _place(opp: Opportunity, p: CompanyProfile) -> tuple[int, str]:
    if not p.states:
        return W_PLACE, "firm works anywhere"
    state = opp.pop_state.upper()
    if not state:
        # Many service contracts list no place, often meaning remote or the contractor's site.
        return 5, "no place of performance listed"
    if state in p.states:
        return W_PLACE, f"performed in {state}, a target state"
    return 2, f"performed in {state}, outside target states"


def score_fit(opp: Opportunity, profile: CompanyProfile, now: datetime | None = None) -> FitResult:
    n_pts, n_why = _naics(opp, profile)
    s_pts, s_why, eligible = _set_aside(opp, profile)
    k_pts, k_why = _keywords(opp, profile)
    d_pts, d_why = _deadline(opp, profile, now)
    p_pts, p_why = _place(opp, profile)
    components = {"naics": n_pts, "set_aside": s_pts, "keywords": k_pts, "deadline": d_pts, "place": p_pts}
    total = sum(components.values())
    reasons = [n_why, s_why, k_why, d_why, p_why]
    if n_pts == 0 and k_pts == 0 and total > NO_RELEVANCE_CAP:
        total = NO_RELEVANCE_CAP
        reasons.append(f"score capped at {NO_RELEVANCE_CAP}: no NAICS or keyword match, so the work may not fit")
    if not eligible:
        total = min(total, INELIGIBLE_CAP)
        reasons.append(f"score capped at {INELIGIBLE_CAP} because the firm is not eligible")
    return FitResult(opp.notice_id, total, band(total), eligible, components, reasons)
