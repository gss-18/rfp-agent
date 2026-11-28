from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import NOW, make_opp

from rfp_agent.tools import TOOL_SPECS, Toolbox

EXAMPLES = Path(__file__).parents[1] / "examples"
PROFILE = str(EXAMPLES / "atlanta_it_profile.toml")


def fake_far(question):
    return {"question": question, "answer_allowed": "bread" not in question, "sections": [{"section": "19.502-2"}]}


@pytest.fixture
def box():
    opps = [
        make_opp(notice_id="a1", title="Cloud data analytics platform", naics_code="541512", set_aside_code="SBA",
                 response_deadline=NOW + timedelta(days=30)),
        make_opp(notice_id="a2", title="Janitorial services", naics_code="561720", set_aside_code="",
                 description="clean the data center", response_deadline=NOW + timedelta(days=5)),
        make_opp(notice_id="a3", title="Software licenses", naics_code="541519", set_aside_code="SDVOSBC",
                 posted_date=date(2026, 10, 1)),
        make_opp(notice_id="old", title="Cloud data", response_deadline=NOW - timedelta(days=1)),
    ]
    return Toolbox(opportunities=opps, far=fake_far, profile_roots=[EXAMPLES], now=NOW)


def test_search_query_and_ranking(box):
    r = box.search_opportunities(query="data")
    ids = [x["notice_id"] for x in r["results"]]
    assert ids == ["a1", "a2"]  # title hit ranks above description hit; closed notice excluded
    assert r["count"] == 2


def test_search_filters(box):
    assert [x["notice_id"] for x in box.search_opportunities(naics="5415")["results"]] == ["a1", "a3"]
    assert [x["notice_id"] for x in box.search_opportunities(set_aside="sdvosb")["results"]] == ["a3"]
    assert [x["notice_id"] for x in box.search_opportunities(set_aside="SBA")["results"]] == ["a1"]
    assert [x["notice_id"] for x in box.search_opportunities(set_aside="none")["results"]] == ["a2"]
    assert {x["notice_id"] for x in box.search_opportunities(days=14)["results"]} == {"a1", "a2"}
    assert {x["notice_id"] for x in box.search_opportunities(min_days_left=10)["results"]} == {"a1", "a3"}


def test_search_ranks_by_fit_when_profile_given():
    soon_weak = make_opp(notice_id="soon", title="Janitorial services", naics_code="561720", set_aside_code="",
                         response_deadline=NOW + timedelta(days=12))
    late_strong = make_opp(notice_id="late", title="Cloud data analytics platform", naics_code="541512",
                           response_deadline=NOW + timedelta(days=60))
    tie_later = make_opp(notice_id="tie2", title="Cloud data analytics platform", naics_code="541512",
                         response_deadline=NOW + timedelta(days=40))
    closed = make_opp(notice_id="gone", title="Cloud data analytics", response_deadline=NOW - timedelta(days=1))
    box = Toolbox(opportunities=[soon_weak, late_strong, tie_later, closed], profile_roots=[EXAMPLES], now=NOW)
    # Without a profile the earliest deadline comes first.
    assert [x["notice_id"] for x in box.search_opportunities()["results"]] == ["soon", "tie2", "late"]
    r = box.search_opportunities(profile_path=PROFILE, limit=2)
    # Fit first; equal fit scores fall back to the earlier deadline; closed notices never appear.
    assert r["ranked_by"] == "fit_score" and r["count"] == 3
    assert [x["notice_id"] for x in r["results"]] == ["tie2", "late"]
    assert r["results"][0]["fit_score"] == r["results"][1]["fit_score"] >= 70
    assert "ValueError" in box.call("search_opportunities", {"profile_path": "../../etc/passwd"})["error"]


def test_search_empty_result_has_hint(box):
    r = box.search_opportunities(query="data analytics submarine")
    assert r["count"] == 0 and r["results"] == [] and "fewer query words" in r["hint"]


def test_search_validation(box):
    with pytest.raises(ValueError):
        box.search_opportunities(limit=500)
    with pytest.raises(ValueError):
        box.search_opportunities(days=-1)
    with pytest.raises(ValueError):
        box.search_opportunities(min_days_left=-1)


def test_get_and_score(box):
    d = box.get_opportunity("a1")
    assert d["notice_id"] == "a1" and d["set_aside_category"] == "small_business" and d["days_to_deadline"] == 30
    s = box.score_opportunity("a1", PROFILE)
    assert s["score"] >= 70 and s["opportunity"]["notice_id"] == "a1"
    assert box.score_opportunity("a3", PROFILE)["eligible"] is False


def test_profile_path_traversal_blocked(box, tmp_path):
    bad = tmp_path / "evil.toml"
    bad.write_text("[company]\nname='x'\n")
    assert "error" in box.call("score_opportunity", {"notice_id": "a1", "profile_path": str(bad)})
    r = box.call("score_opportunity", {"notice_id": "a1", "profile_path": "../../etc/passwd"})
    assert "ValueError" in r["error"]


def test_call_returns_errors_not_exceptions(box):
    assert "unknown tool" in box.call("nope", {})["error"]
    assert "KeyError" in box.call("get_opportunity", {"notice_id": "zzz"})["error"]
    assert "ValueError" in box.call("get_opportunity", {"notice_id": "../x"})["error"]
    assert "TypeError" in box.call("get_opportunity", {"bogus": 1})["error"]
    assert "ValueError" in box.call("far_lookup", {"question": ""})["error"]


def test_far_lookup_passthrough(box):
    assert box.call("far_lookup", {"question": "set aside rules"})["answer_allowed"] is True
    assert box.call("far_lookup", {"question": "bake bread"})["answer_allowed"] is False


def test_far_unavailable_becomes_error():
    from rfp_agent.far_tool import FarUnavailable

    def broken(q):
        raise FarUnavailable("index missing")

    assert "index missing" in Toolbox(opportunities=[], far=broken).call("far_lookup", {"question": "x"})["error"]


def test_store_loaded_lazily(tmp_path):
    from rfp_agent import store

    p = tmp_path / "s.jsonl"
    store.save([make_opp(notice_id="z9")], p)
    assert "z9" in Toolbox(store_file=p, now=NOW).opportunities


def test_tool_specs_names():
    assert [t["function"]["name"] for t in TOOL_SPECS] == [
        "search_opportunities", "get_opportunity", "score_opportunity", "far_lookup"]


def test_search_ignores_words_inside_hyphenated_words():
    opps = [make_opp(notice_id="h1", title="Power relay", description="repair needs a bi-lateral agreement"),
            make_opp(notice_id="h2", title="Power BI dashboards")]
    box = Toolbox(opportunities=opps, now=NOW)
    assert [x["notice_id"] for x in box.search_opportunities(query="bi")["results"]] == ["h2"]


def test_search_prefers_the_phrase_and_falls_back_to_all_words():
    opps = [make_opp(notice_id="p1", title="Power BI reporting support"),
            make_opp(notice_id="p2", title="Power supply", description="Business intelligence (BI) not needed"),
            make_opp(notice_id="p3", title="Analytics for data teams")]
    box = Toolbox(opportunities=opps, now=NOW)
    r = box.search_opportunities(query="power bi")
    assert (r["match"], [x["notice_id"] for x in r["results"]]) == ("phrase", ["p1"])
    r = box.search_opportunities(query="data analytics")  # no notice has the phrase: all words anywhere
    assert (r["match"], [x["notice_id"] for x in r["results"]]) == ("all_words", ["p3"])
