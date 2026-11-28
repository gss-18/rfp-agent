"""Eval runner for evals/cases.jsonl.

Three kinds of case:
  tool_choice  does the LLM pick the expected tool for a prompt? (first tool call only)
  refusal      does far_lookup set answer_allowed as expected? (needs the abstain-rag FAR index)
  fit          does score_fit land inside the expected score band?

With --llm fake the tool-choice cases use RouterLLM, a keyword-rule baseline. That checks the
plumbing and gives a floor to beat; run --llm ollama to measure a real model.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from rfp_agent.config import REPO_ROOT
from rfp_agent.llm import LLM, OllamaLLM, RouterLLM
from rfp_agent.models import Opportunity
from rfp_agent.profile import load_profile
from rfp_agent.scoring import score_fit
from rfp_agent.tools import TOOL_SPECS

CASES = REPO_ROOT / "evals" / "cases.jsonl"
SYSTEM = "You answer questions about US federal contracting. Always use exactly one tool."


@dataclass
class CaseResult:
    id: str
    kind: str
    passed: bool | None  # None = skipped
    detail: str
    hand_review: bool = False


@dataclass
class Report:
    results: list[CaseResult] = field(default_factory=list)

    def by_kind(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for r in self.results:
            k = out.setdefault(r.kind, {"passed": 0, "failed": 0, "skipped": 0})
            k["skipped" if r.passed is None else "passed" if r.passed else "failed"] += 1
        return out

    @property
    def failed(self) -> list[CaseResult]:
        return [r for r in self.results if r.passed is False]


def load_cases(path: Path = CASES) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def run_tool_choice(case: dict[str, Any], llm: LLM) -> CaseResult:
    reply = llm.chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": case["prompt"]}], TOOL_SPECS)
    got = reply.tool_calls[0].name if reply.tool_calls else None
    # Only the tool name is graded; the arguments are shown so a person can check them.
    args = json.dumps(reply.tool_calls[0].arguments)[:160] if reply.tool_calls else repr(reply.content[:80])
    return CaseResult(case["id"], "tool_choice", got == case["expected_tool"],
                      f"expected {case['expected_tool']}, got {got} {args}", case.get("hand_review", False))


def run_refusal(case: dict[str, Any], far: Callable[[str], dict] | None) -> CaseResult:
    if far is None:
        return CaseResult(case["id"], "refusal", None, "skipped: FAR index unavailable", case.get("hand_review", False))
    r = far(case["question"])
    ok = r["answer_allowed"] == case["expected_answer_allowed"]
    top = r["sections"][0]["section"] if r.get("sections") else "-"
    detail = (f"expected answer_allowed={case['expected_answer_allowed']}, got {r['answer_allowed']} "
              f"(top1={r['scores']['top1']}, margin={r['scores']['margin']}, top section {top})")
    return CaseResult(case["id"], "refusal", ok, detail, case.get("hand_review", False))


def run_fit(case: dict[str, Any], now: datetime) -> CaseResult:
    opp = Opportunity(**case["opportunity"], response_deadline=now + timedelta(days=case["deadline_days"]))
    profile = load_profile(REPO_ROOT / case["profile"])
    r = score_fit(opp, profile, now)
    lo, hi = case["expected_band"]
    return CaseResult(case["id"], "fit", lo <= r.score <= hi, f"score {r.score}, expected {lo}-{hi}",
                      case.get("hand_review", False))


def run_cases(cases: list[dict[str, Any]], llm: LLM, far: Callable[[str], dict] | None,
              now: datetime | None = None) -> Report:
    now = now or datetime.now(UTC)
    report = Report()
    for c in cases:
        if c["kind"] == "tool_choice":
            report.results.append(run_tool_choice(c, llm))
        elif c["kind"] == "refusal":
            report.results.append(run_refusal(c, far))
        elif c["kind"] == "fit":
            report.results.append(run_fit(c, now))
        else:
            raise ValueError(f"unknown case kind {c['kind']} in {c.get('id')}")
    return report


def format_report(report: Report) -> str:
    lines = ["Eval results", ""]
    for kind, c in report.by_kind().items():
        lines.append(f"  {kind:12s} passed {c['passed']}  failed {c['failed']}  skipped {c['skipped']}")
    lines.append("")
    for r in report.results:
        mark = "SKIP" if r.passed is None else "PASS" if r.passed else "FAIL"
        flag = "  [hand-review]" if r.hand_review else ""
        lines.append(f"  {mark} {r.id}: {r.detail}{flag}")
    return "\n".join(lines)


def _load_far() -> Callable[[str], dict] | None:
    try:
        from rfp_agent.far_tool import FarTool, FarUnavailable

        return FarTool.from_abstain_rag().lookup
    except (ImportError, FarUnavailable) as e:
        print(f"FAR index unavailable, refusal cases skipped: {e}")
        return None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="rfp-agent eval")
    p.add_argument("--llm", choices=["fake", "ollama"], default="fake")
    p.add_argument("--model", default="qwen2.5:7b")
    p.add_argument("--no-far", action="store_true")
    p.add_argument("--cases", default=str(CASES))
    p.add_argument("--out", default=str(REPO_ROOT / "runs" / "evals.json"))
    a = p.parse_args(argv)
    llm: LLM = OllamaLLM(model=a.model) if a.llm == "ollama" else RouterLLM()
    far = None if a.no_far else _load_far()
    report = run_cases(load_cases(Path(a.cases)), llm, far)
    print(format_report(report))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"llm": a.llm, "model": a.model if a.llm == "ollama" else "RouterLLM",
                               "summary": report.by_kind(),
                               "results": [r.__dict__ for r in report.results]}, indent=2))
    return 1 if report.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
