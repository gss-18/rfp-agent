"""A small tool-calling loop and a go/no-go brief writer.

The loop: send messages + tool specs to the LLM; if it asks for tools, run them and send the
results back; stop when it answers in plain text or after max_steps. Every tool call is recorded
in a trace, and the brief's evidence tables are built from that trace, so every notice id and FAR
section in the brief comes from a real tool result, not from the model's memory.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from rfp_agent.llm import LLM
from rfp_agent.profile import load_profile
from rfp_agent.tools import TOOL_SPECS, Toolbox

TOOL_RESULT_CHARS = 3000
NOT_BIDDABLE_TYPES = {"Special Notice", "Justification", "Justification and Approval (J&A)", "Award Notice"}

SYSTEM_PROMPT = """You help a small company decide which US federal contract opportunities to bid on.
Use the tools. Call search_opportunities with the company's profile_path so results come back ranked by
fit score, score the most promising ones with score_opportunity, and use far_lookup for FAR rules that matter (for
example small business set-aside rules). If far_lookup says answer_allowed=false, do not state FAR
rules for that question. Cite notice ids and FAR section numbers. Finish with a short go/no-go
summary in plain text."""


@dataclass
class Step:
    name: str
    arguments: dict[str, Any]
    result: dict[str, Any]


@dataclass
class LoopResult:
    final_text: str
    trace: list[Step] = field(default_factory=list)
    stopped_early: bool = False


def run_loop(llm: LLM, toolbox: Toolbox, messages: list[dict[str, Any]], max_steps: int = 12) -> LoopResult:
    trace: list[Step] = []
    for _ in range(max_steps):
        reply = llm.chat(messages, TOOL_SPECS)
        if not reply.tool_calls:
            return LoopResult(reply.content, trace)
        messages.append({"role": "assistant", "content": reply.content,
                         "tool_calls": [{"function": {"name": c.name, "arguments": c.arguments}}
                                        for c in reply.tool_calls]})
        for call in reply.tool_calls:
            result = toolbox.call(call.name, call.arguments)
            trace.append(Step(call.name, call.arguments, result))
            messages.append({"role": "tool", "tool_name": call.name,
                             "content": compact_json(result)})
    return LoopResult("Stopped: reached the step limit before a final answer.", trace, stopped_early=True)


def compact_json(result: dict[str, Any], limit: int = TOOL_RESULT_CHARS) -> str:
    """JSON for the LLM, kept under `limit` chars and always valid: drop list items first
    (search results, passages), then fall back to a short preview."""
    data = dict(result)
    text = json.dumps(data, default=str)
    for key in ("results", "passages"):
        while len(text) > limit and isinstance(data.get(key), list) and data[key]:
            data[key] = data[key][:-1]
            data["truncated"] = True
            text = json.dumps(data, default=str)
    if len(text) > limit:
        text = json.dumps({"truncated": True, "preview": text[: limit - 40]})
    return text


def decision(score: dict[str, Any]) -> str:
    """Go/no-go from the rule-based score. The LLM does not override this."""
    if not score.get("eligible", False):
        return "NO-GO (not eligible)"
    if score.get("components", {}).get("deadline", 1) == 0:
        return "NO-GO (deadline too tight)"
    opp = score.get("opportunity", {})
    if opp.get("type") in NOT_BIDDABLE_TYPES or "sole source" in opp.get("title", "").lower():
        # These notices do not invite normal bids; at most a capability statement. A person decides.
        return "REVIEW (not a normal solicitation)" if score["score"] >= 40 else "NO-GO"
    if score["score"] >= 70:
        return "GO"
    if score["score"] >= 40:
        return "REVIEW"
    return "NO-GO"


def render_brief(profile_name: str, final_text: str, trace: list[Step], now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    lines = [f"# Go/no-go brief: {profile_name}", "", f"_Generated {now.date().isoformat()} by rfp-agent._", "",
             "## Summary", "", final_text.strip() or "(no summary)", ""]
    scores = [s.result for s in trace if s.name == "score_opportunity" and "score" in s.result]
    lines += ["## Opportunities", ""]
    if scores:
        lines += ["| Decision | Score | Notice id | Title | Deadline |", "|---|---|---|---|---|"]
        for r in sorted(scores, key=lambda r: -r["score"]):
            o = r["opportunity"]
            title = o["title"].replace("|", "/")[:70]
            lines.append(f"| {decision(r)} | {r['score']} | `{o['notice_id']}` | {title} | "
                         f"{(o['response_deadline'] or '')[:10]} |")
        lines += ["", "### Why each score", ""]
        for r in sorted(scores, key=lambda r: -r["score"]):
            lines.append(f"- `{r['notice_id']}` ({r['score']}): " + "; ".join(r["reasons"]))
    else:
        lines.append("No opportunities were scored.")
    lines += ["", "## FAR references", ""]
    far = [s.result for s in trace if s.name == "far_lookup" and "answer_allowed" in s.result]
    if far:
        for r in far:
            secs = ", ".join(f"FAR {x['section']}" for x in r["sections"][:3])
            verdict = "covered" if r["answer_allowed"] else "NOT covered by the FAR (refused)"
            lines.append(f"- {r['question']} -> {verdict}. Top sections: {secs}.")
    else:
        lines.append("No FAR lookups were made.")
    errors = [s for s in trace if "error" in s.result]
    if errors:
        lines += ["", "## Tool errors", ""] + [f"- {s.name}: {s.result['error']}" for s in errors]
    lines += ["", "_Scores are rule-based (see rfp_agent/scoring.py). Check every notice on SAM.gov before bidding._"]
    return "\n".join(lines) + "\n"


def run_brief(profile_path: str, llm: LLM, toolbox: Toolbox, max_steps: int = 12) -> tuple[str, LoopResult]:
    profile = load_profile(toolbox.resolve_profile_path(profile_path))
    payload = {"name": profile.name, "naics": profile.naics, "eligibilities": profile.eligibilities,
               "keywords": profile.keywords, "states": profile.states, "profile_path": profile_path,
               "min_days_to_deadline": profile.min_days_to_deadline}
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "Write a go/no-go brief for this company.\nPROFILE_JSON:"
                                            + json.dumps(payload)}]
    result = run_loop(llm, toolbox, messages, max_steps)
    return render_brief(profile.name, result.final_text, result.trace, toolbox.now), result
