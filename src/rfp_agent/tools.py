"""The four agent tools as plain Python functions. The MCP server and the agent loop both use these.

All inputs are validated here, at the system boundary, because they can come from an LLM.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from rfp_agent import store
from rfp_agent.config import REPO_ROOT
from rfp_agent.models import SET_ASIDE_CATEGORY, Opportunity
from rfp_agent.profile import load_profile
from rfp_agent.scoring import score_fit

MAX_LIMIT = 50
DESCRIPTION_CHARS = 4000
_NOTICE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")

FarFn = Callable[[str], dict[str, Any]]


def _default_far(question: str) -> dict[str, Any]:
    from rfp_agent.far_tool import far_lookup

    return far_lookup(question)


def _profile_roots() -> list[Path]:
    roots = [REPO_ROOT, Path.cwd()]
    if os.environ.get("RFP_PROFILE_DIR"):
        roots.append(Path(os.environ["RFP_PROFILE_DIR"]))
    return [r.resolve() for r in roots]


def _whole_word(term: str) -> re.Pattern[str]:
    """A whole word: not part of a longer word and not half of a hyphenated word ("bi" in "bi-lateral")."""
    return re.compile(rf"(?<![\w-]){re.escape(term)}(?![\w-])")


def _phrase(terms: list[str]) -> re.Pattern[str]:
    """The words in order, separated only by spaces or light punctuation ("power bi", "power-bi", "power/bi")."""
    return re.compile(r"(?<![\w-])" + r"[\s/,.\-]+".join(map(re.escape, terms)) + r"(?![\w-])")


class Toolbox:
    def __init__(self, opportunities: list[Opportunity] | None = None, store_file: Path | None = None,
                 far: FarFn | None = None, profile_roots: list[Path] | None = None,
                 now: datetime | None = None) -> None:
        self._opps = opportunities
        self._by_id: dict[str, Opportunity] | None = None
        self._store_file = store_file
        self._far = far or _default_far
        self._profile_roots = [p.resolve() for p in profile_roots] if profile_roots else None
        self._now = now

    @property
    def now(self) -> datetime:
        return self._now or datetime.now(UTC)

    @property
    def opportunities(self) -> dict[str, Opportunity]:
        """Open notices by id, with repeats of the same opportunity removed (latest version kept)."""
        if self._by_id is None:
            opps = self._opps if self._opps is not None else store.load(self._store_file)
            kept, _ = store.dedupe(opps)
            self._by_id = {o.notice_id: o for o in kept}
        return self._by_id

    # --- tools ---------------------------------------------------------------------------------
    def search_opportunities(self, query: str = "", naics: str = "", set_aside: str = "", days: int = 0,
                             limit: int = 20, min_days_left: int = 0, profile_path: str = "") -> dict[str, Any]:
        """Search open notices.

        query: words to find in the title, agency or description (case-insensitive, whole words only;
               a word inside a hyphenated word such as "bi-lateral" does not count). Several words are first
               matched as a phrase ("power bi"); only if no notice contains the phrase do notices with all
               the words anywhere count. The result's "match" says which rule was used.
        naics: comma-separated NAICS codes or prefixes, e.g. "5415" or "541511,541512".
        set_aside: an eligibility (small_business, 8a, wosb, sdvosb, hubzone, ...), a SAM code (SBA),
                   or "none" for full and open competition.
        days: only notices posted in the last N days (0 = any age).
        min_days_left: only notices with at least this many days before the response deadline.
        profile_path: a company profile (.toml). When given, results are ranked by fit score (highest
                      first, earliest deadline breaks ties) and each result carries its fit_score.
                      Without it, results with more query words in the title come first, then by deadline.
        """
        days, limit, min_days_left = int(days), int(limit), int(min_days_left)
        if days < 0 or min_days_left < 0 or not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"days and min_days_left must be >= 0 and limit between 1 and {MAX_LIMIT}")
        terms = [t for t in re.findall(r"[a-z0-9]+", (query or "").lower()) if t]
        word_res = [_whole_word(t) for t in terms]
        phrase_re = _phrase(terms) if len(terms) > 1 else None
        prefixes = [n.strip() for n in (naics or "").split(",") if n.strip()]
        sa = (set_aside or "").strip().lower()
        cutoff = (self.now - timedelta(days=days)).date() if days else None
        profile = load_profile(self.resolve_profile_path(profile_path)) if profile_path else None
        hits: list[tuple[int, Opportunity]] = []
        for o in self.opportunities.values():
            if not o.is_open(self.now) or (o.days_to_deadline(self.now) or 0) < min_days_left:
                continue
            if prefixes and not any(o.naics_code.startswith(p) for p in prefixes):
                continue
            if sa and not _set_aside_matches(o, sa):
                continue
            if cutoff and (o.posted_date is None or o.posted_date < cutoff):
                continue
            title = o.title.lower()
            desc = "" if o.description.startswith("http") else o.description.lower()
            hay = f"{title} {o.agency.lower()} {desc}"
            if terms and not all(r.search(hay) for r in word_res):
                continue
            title_hits = sum(bool(r.search(title)) for r in word_res)
            is_phrase = bool(phrase_re and phrase_re.search(hay))
            hits.append((title_hits, o, is_phrase))
        match = "all" if not terms else "word" if len(terms) == 1 else "all_words"
        if phrase_re and any(h[2] for h in hits):
            # Keep only notices that contain the words together; scattered words are mostly boilerplate.
            hits, match = [h for h in hits if h[2]], "phrase"
        hits = [(t, o) for t, o, _ in hits]
        far_future = datetime.max.replace(tzinfo=UTC)
        if not hits:
            # Small models often stack every filter and every keyword, get nothing, and give up
            # (or invent notices). Say why it was empty so the next call can widen the search.
            return {"count": 0, "results": [], "hint": "No matches. Every query word must appear and every "
                    "filter must match. Retry with fewer query words or filters; profile_path alone ranks "
                    "all open notices by fit."}
        if profile is None:
            hits.sort(key=lambda h: (-h[0], h[1].response_deadline or far_future))
            return {"count": len(hits), "match": match, "results": [o.summary() for _, o in hits[:limit]]}
        # Rank by fit first; the deadline only breaks ties, so a close deadline never beats a better fit.
        scored = [(score_fit(o, profile, self.now).score, o) for _, o in hits]
        scored.sort(key=lambda h: (-h[0], h[1].response_deadline or far_future, h[1].notice_id))
        return {"count": len(scored), "match": match, "ranked_by": "fit_score",
                "results": [{**o.summary(), "fit_score": fit} for fit, o in scored[:limit]]}

    def get_opportunity(self, notice_id: str) -> dict[str, Any]:
        o = self._find(notice_id)
        d = o.to_dict()
        d["description"] = d["description"][:DESCRIPTION_CHARS]
        d["set_aside_category"] = o.set_aside_category
        d["days_to_deadline"] = round(o.days_to_deadline(self.now) or 0, 1)
        return d

    def score_opportunity(self, notice_id: str, profile_path: str) -> dict[str, Any]:
        o = self._find(notice_id)
        profile = load_profile(self.resolve_profile_path(profile_path))
        result = score_fit(o, profile, self.now).to_dict()
        result["opportunity"] = o.summary()
        result["profile"] = profile.name
        return result

    def far_lookup(self, question: str) -> dict[str, Any]:
        question = (question or "").strip()
        if not question or len(question) > 1000:
            raise ValueError("question must be 1-1000 characters")
        return self._far(question)

    # --- helpers -------------------------------------------------------------------------------
    def _find(self, notice_id: str) -> Opportunity:
        notice_id = (notice_id or "").strip()
        if not _NOTICE_ID.match(notice_id):
            raise ValueError("notice_id must be 1-64 letters, digits, '-' or '_'")
        o = self.opportunities.get(notice_id)
        if o is None:
            raise KeyError(f"no open notice with id {notice_id} in the local store")
        return o

    def resolve_profile_path(self, profile_path: str) -> Path:
        """Resolve a profile path and refuse anything outside the allowed folders (no traversal)."""
        path = Path(profile_path).expanduser()
        if not path.is_absolute():
            path = REPO_ROOT / path
        path = path.resolve()
        roots = self._profile_roots or _profile_roots()
        if path.suffix != ".toml" or not any(path.is_relative_to(r) for r in roots):
            raise ValueError("profile_path must be a .toml file inside the project or RFP_PROFILE_DIR")
        if not path.is_file():
            raise FileNotFoundError(f"profile not found: {path.name}")
        return path

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Run a tool by name. Errors come back as {"error": ...} so an LLM can recover."""
        fn = {"search_opportunities": self.search_opportunities, "get_opportunity": self.get_opportunity,
              "score_opportunity": self.score_opportunity, "far_lookup": self.far_lookup}.get(name)
        if fn is None:
            return {"error": f"unknown tool {name}"}
        try:
            return fn(**(args or {}))
        except (ValueError, KeyError, FileNotFoundError, TypeError, RuntimeError) as e:
            return {"error": f"{type(e).__name__}: {e}"}


def _set_aside_matches(o: Opportunity, wanted: str) -> bool:
    if wanted == "none":
        return o.set_aside_category is None
    if wanted.upper() in SET_ASIDE_CATEGORY:
        return o.set_aside_code == wanted.upper()
    return o.set_aside_category == wanted


# JSON-schema tool specs in the shape Ollama and OpenAI-style chat APIs expect.
TOOL_SPECS: list[dict[str, Any]] = [
    {"type": "function", "function": {
        "name": "search_opportunities",
        "description": "Search open SAM.gov contract opportunities in the local store.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "whole words to find, e.g. 'data analytics'; several words "
                      "match as a phrase first, then as all words anywhere"},
            "naics": {"type": "string", "description": "comma-separated NAICS codes or prefixes"},
            "set_aside": {"type": "string", "description": "small_business, 8a, wosb, sdvosb, hubzone, or none"},
            "days": {"type": "integer", "description": "posted in the last N days; 0 = any"},
            "limit": {"type": "integer", "description": "max results (1-50)"},
            "min_days_left": {"type": "integer", "description": "at least N days before the response deadline"},
            "profile_path": {"type": "string",
                             "description": "company profile .toml; if given, rank results by fit score"},
        }}}},
    {"type": "function", "function": {
        "name": "get_opportunity",
        "description": "Get full details of one notice by its notice_id.",
        "parameters": {"type": "object", "properties": {"notice_id": {"type": "string"}},
                       "required": ["notice_id"]}}},
    {"type": "function", "function": {
        "name": "score_opportunity",
        "description": "Score how well one notice fits a company profile (0-100 with reasons).",
        "parameters": {"type": "object", "properties": {
            "notice_id": {"type": "string"}, "profile_path": {"type": "string"}},
            "required": ["notice_id", "profile_path"]}}},
    {"type": "function", "function": {
        "name": "far_lookup",
        "description": "Look up the Federal Acquisition Regulation (FAR). Returns sections and passages, and "
                       "answer_allowed=false when the FAR does not cover the question (then do not answer).",
        "parameters": {"type": "object", "properties": {"question": {"type": "string"}},
                       "required": ["question"]}}},
]
