from datetime import timedelta
from pathlib import Path

import pytest
from conftest import NOW, make_opp

from rfp_agent.profile import CompanyProfile, load_profile
from rfp_agent.scoring import INELIGIBLE_CAP, NO_RELEVANCE_CAP, band, score_fit

EXAMPLE = Path(__file__).parents[1] / "examples" / "atlanta_it_profile.toml"


def test_perfect_fit_scores_100(profile):
    r = score_fit(make_opp(), profile, NOW)
    assert r.score == 100 and r.band == "strong" and r.eligible
    assert r.components == {"naics": 35, "set_aside": 25, "keywords": 20, "deadline": 10, "place": 10}
    assert len(r.reasons) == 5


def test_naics_levels(profile):
    assert score_fit(make_opp(naics_code="541519"), profile, NOW).components["naics"] == 35
    assert score_fit(make_opp(naics_code="541513"), profile, NOW).components["naics"] == 20
    assert score_fit(make_opp(naics_code="333924"), profile, NOW).components["naics"] == 0
    assert score_fit(make_opp(naics_code=""), profile, NOW).components["naics"] == 10


def test_ineligible_set_aside_caps_score(profile):
    r = score_fit(make_opp(set_aside_code="SDVOSBC"), profile, NOW)
    assert not r.eligible and r.score == INELIGIBLE_CAP and r.band == "weak"
    assert any("cannot bid" in x for x in r.reasons)


def test_open_competition_and_unknown_code(profile):
    assert score_fit(make_opp(set_aside_code=""), profile, NOW).components["set_aside"] == 15
    r = score_fit(make_opp(set_aside_code="XYZ"), profile, NOW)
    assert r.components["set_aside"] == 10 and r.eligible


def test_implied_eligibility():
    p = CompanyProfile(name="V", naics=["541512"], eligibilities=["sdvosb"])
    assert score_fit(make_opp(set_aside_code="SBA"), p, NOW).eligible  # SDVOSB firms are small businesses
    assert score_fit(make_opp(set_aside_code="VSA"), p, NOW).eligible
    assert not score_fit(make_opp(set_aside_code="8A"), p, NOW).eligible


def test_keywords_whole_word(profile):
    r = score_fit(make_opp(title="Chair maintenance services"), profile, NOW)  # "ai" inside words
    assert r.components["keywords"] == 0
    assert score_fit(make_opp(title="AI pilot"), profile, NOW).components["keywords"] == 12
    r = score_fit(make_opp(title="Widgets", description="supports cloud hosting"), profile, NOW)
    assert r.components["keywords"] == 6
    url = "https://api.sam.gov/desc?data=cloud"
    assert score_fit(make_opp(title="Widgets", description=url), profile, NOW).components["keywords"] == 0


def test_deadline_levels(profile):
    def pts(days):
        return score_fit(make_opp(response_deadline=NOW + timedelta(days=days)), profile, NOW).components["deadline"]

    assert (pts(20), pts(7), pts(2), pts(-1)) == (10, 5, 0, 0)
    assert score_fit(make_opp(response_deadline=None), profile, NOW).components["deadline"] == 0


def test_place_levels(profile):
    assert score_fit(make_opp(pop_state="TX"), profile, NOW).components["place"] == 2
    assert score_fit(make_opp(pop_state=""), profile, NOW).components["place"] == 5
    profile.states = []
    assert score_fit(make_opp(pop_state="TX"), profile, NOW).components["place"] == 10


def test_band_edges():
    assert (band(70), band(69), band(40), band(39)) == ("strong", "possible", "possible", "weak")


def test_load_example_profile():
    p = load_profile(EXAMPLE)
    assert "541511" in p.naics and "small_business" in p.eligibilities and "GA" in p.states
    assert "ai" in p.keywords


def test_profile_validation(tmp_path):
    with pytest.raises(ValueError):
        CompanyProfile(name="X", eligibilities=["unicorn"])
    with pytest.raises(ValueError):
        load_profile(tmp_path / "p.json")


def test_no_relevance_cap(profile):
    r = score_fit(make_opp(naics_code="333924", title="Pallet truck"), profile, NOW)
    assert r.score == NO_RELEVANCE_CAP and r.band == "weak" and "may not fit" in r.reasons[-1]
