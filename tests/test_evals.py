import json

import pytest
from conftest import NOW

from rfp_agent.evals import CASES, format_report, load_cases, main, run_cases
from rfp_agent.llm import RouterLLM


def fake_far(question):
    allowed = not any(w in question.lower() for w in ("bread", "france", "per diem", "vacation"))
    return {"answer_allowed": allowed, "sections": [{"section": "19.502-2"}], "scores": {"top1": 0.8, "margin": 0.03}}


def test_cases_file_is_well_formed():
    cases = load_cases()
    assert len(cases) >= 15
    assert {c["kind"] for c in cases} == {"tool_choice", "refusal", "fit"}
    assert len({c["id"] for c in cases}) == len(cases)
    assert any(c["hand_review"] for c in cases)


def test_all_cases_pass_with_fakes():
    report = run_cases(load_cases(), RouterLLM(), fake_far, NOW)
    assert not report.failed, format_report(report)
    assert all(v["skipped"] == 0 for v in report.by_kind().values())


def test_refusal_skipped_without_far():
    report = run_cases(load_cases(), RouterLLM(), None, NOW)
    assert report.by_kind()["refusal"]["skipped"] >= 6
    assert "SKIP" in format_report(report)


def test_failure_detected():
    case = {"id": "x", "kind": "fit", "profile": "examples/atlanta_it_profile.toml", "deadline_days": 30,
            "opportunity": {"notice_id": "x", "title": "Pallet truck", "naics_code": "333924"},
            "expected_band": [90, 100]}
    report = run_cases([case], RouterLLM(), None, NOW)
    assert report.failed and "FAIL" in format_report(report)
    with pytest.raises(ValueError):
        run_cases([{"id": "y", "kind": "nope"}], RouterLLM(), None, NOW)


def test_main_no_far_writes_json(tmp_path):
    out = tmp_path / "e.json"
    assert main(["--no-far", "--out", str(out), "--cases", str(CASES)]) == 0
    data = json.loads(out.read_text())
    assert data["llm"] == "fake" and data["summary"]["fit"]["passed"] == 5
