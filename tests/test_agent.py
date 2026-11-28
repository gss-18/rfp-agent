from datetime import timedelta
from pathlib import Path

from conftest import NOW, make_opp

from rfp_agent.agent import decision, render_brief, run_brief, run_loop
from rfp_agent.llm import BriefPolicyLLM, LLMReply, ScriptedLLM, ToolCall
from rfp_agent.tools import Toolbox

EXAMPLES = Path(__file__).parents[1] / "examples"
PROFILE = str(EXAMPLES / "atlanta_it_profile.toml")


def fake_far(q):
    return {"question": q, "answer_allowed": True, "reason": "ok",
            "sections": [{"section": "19.502-2", "title": "FAR 19.502-2", "score": 0.84}], "passages": []}


def box():
    opps = [
        make_opp(notice_id="good1", title="Cloud data analytics support", naics_code="541512", pop_state="GA"),
        make_opp(notice_id="sdvo1", title="Software | licenses", naics_code="541519", set_aside_code="SDVOSBC"),
        make_opp(notice_id="far1", title="Database work", naics_code="541511", set_aside_code="",
                 response_deadline=NOW + timedelta(days=3), pop_state="TX"),
        make_opp(notice_id="other", title="Pallet truck", naics_code="333924"),
    ]
    return Toolbox(opportunities=opps, far=fake_far, profile_roots=[EXAMPLES], now=NOW)


def test_run_loop_executes_tools_and_stops():
    llm = ScriptedLLM([LLMReply(tool_calls=[ToolCall("get_opportunity", {"notice_id": "good1"})]),
                       LLMReply("final")])
    msgs = [{"role": "user", "content": "go"}]
    res = run_loop(llm, box(), msgs)
    assert res.final_text == "final" and not res.stopped_early
    assert res.trace[0].result["notice_id"] == "good1"
    assert msgs[-1]["role"] == "tool" and msgs[-1]["tool_name"] == "get_opportunity"
    assert msgs[-2]["tool_calls"][0]["function"]["name"] == "get_opportunity"


def test_run_loop_step_limit_and_tool_error():
    llm = ScriptedLLM([LLMReply(tool_calls=[ToolCall("nope", {})])] * 5)
    res = run_loop(llm, box(), [{"role": "user", "content": "go"}], max_steps=3)
    assert res.stopped_early and len(res.trace) == 3 and "error" in res.trace[0].result


def test_decision_rules():
    assert decision({"score": 80, "eligible": True}) == "GO"
    assert decision({"score": 50, "eligible": True}) == "REVIEW"
    assert decision({"score": 20, "eligible": True}) == "NO-GO"
    assert decision({"score": 90, "eligible": False}).startswith("NO-GO")
    assert decision({"score": 80, "eligible": True, "components": {"deadline": 0}}) == "NO-GO (deadline too tight)"
    sole = {"score": 80, "eligible": True, "opportunity": {"type": "Solicitation", "title": "Intent to Sole Source"}}
    assert decision(sole).startswith("REVIEW")
    assert decision({**sole, "score": 30}) == "NO-GO"


def test_brief_with_policy_llm_cites_ids_and_far():
    md, res = run_brief(PROFILE, BriefPolicyLLM(max_candidates=5), box())
    names = [s.name for s in res.trace]
    assert names[0] == "search_opportunities" and names[-1] == "far_lookup"
    # far1 is due in 3 days (< profile's 10), so the search skips it; the other three are scored
    assert names.count("score_opportunity") == 3
    assert "`good1`" in md and "| GO |" in md and "NO-GO (not eligible)" in md and "`far1`" not in md
    assert "FAR 19.502-2" in md and "Software / licenses" in md  # pipe escaped for the table


def test_brief_picks_best_fit_not_earliest_deadline():
    # Five weak notices due soon, one strong notice due later. The old brief took the first five by
    # deadline and never saw the strong one.
    weak = [make_opp(notice_id=f"weak{i}", title="Pallet truck", naics_code="333924", set_aside_code="",
                     response_deadline=NOW + timedelta(days=11 + i)) for i in range(5)]
    strong = make_opp(notice_id="strong", title="Cloud data analytics support", naics_code="541512",
                      response_deadline=NOW + timedelta(days=90))
    tight = make_opp(notice_id="tight", title="Cloud data analytics support", naics_code="541512",
                     response_deadline=NOW + timedelta(days=4))
    tb = Toolbox(opportunities=[*weak, strong, tight], far=fake_far, profile_roots=[EXAMPLES], now=NOW)
    md, res = run_brief(PROFILE, BriefPolicyLLM(max_candidates=2), tb)
    scored = [s.arguments["notice_id"] for s in res.trace if s.name == "score_opportunity"]
    assert scored[0] == "strong" and "tight" not in scored  # best fit first; too-tight deadline filtered out
    assert res.trace[0].arguments["profile_path"] == PROFILE
    assert "| GO | 100 | `strong`" in md


def test_render_brief_empty_and_errors():
    from rfp_agent.agent import Step

    md = render_brief("X", "", [Step("far_lookup", {}, {"error": "index missing"})], NOW)
    assert "No opportunities were scored" in md and "No FAR lookups" in md and "index missing" in md


def test_compact_json_stays_valid():
    import json

    from rfp_agent.agent import compact_json

    big = {"count": 99, "results": [{"title": "x" * 200} for _ in range(50)]}
    out = json.loads(compact_json(big, limit=1000))
    assert out["truncated"] and 0 < len(out["results"]) < 50
    blob = json.loads(compact_json({"text": "y" * 5000}, limit=500))
    assert blob["truncated"] and len(blob["preview"]) <= 500
    assert json.loads(compact_json({"a": 1})) == {"a": 1}
