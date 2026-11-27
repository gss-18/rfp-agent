from datetime import UTC, date, datetime, timedelta

from conftest import NOW, make_opp

from rfp_agent.models import Opportunity, clean_code, from_api, from_csv_row, parse_datetime

API_ROW = {
    "noticeId": "abc123", "title": " Data Platform ", "solicitationNumber": "SOL-1",
    "fullParentPathName": "DEPT OF Y.SUB", "postedDate": "2026-11-25", "type": "Solicitation",
    "typeOfSetAside": "SBA", "typeOfSetAsideDescription": "Total Small Business Set-Aside (FAR 19.5)",
    "responseDeadLine": "2026-12-15T14:00:00-05:00", "naicsCode": "541511", "classificationCode": "D302",
    "active": "Yes", "uiLink": "https://sam.gov/opp/abc123/view",
    "description": "https://api.sam.gov/prod/opportunities/v1/noticedesc?noticeid=abc123",
    "placeOfPerformance": {"city": {"code": "1", "name": "Atlanta"}, "state": {"code": "GA", "name": "Georgia"},
                           "country": {"code": "USA", "name": "UNITED STATES"}},
    "pointOfContact": [{"type": "secondary", "fullName": "B"}, {"type": "primary", "fullName": "A", "email": "a@x"}],
}


def test_from_api_maps_fields():
    o = from_api(API_ROW)
    assert o.notice_id == "abc123" and o.title == "Data Platform"
    assert o.pop_state == "GA" and o.pop_city == "Atlanta" and o.pop_country == "USA"
    assert o.contact_name == "A" and o.set_aside_category == "small_business"
    assert o.response_deadline == datetime(2026, 12, 15, 19, 0, tzinfo=UTC)
    assert o.posted_date == date(2026, 11, 25) and o.source == "api"


def test_from_api_handles_nulls():
    o = from_api({"noticeId": "x", "title": "T", "placeOfPerformance": None, "pointOfContact": None,
                  "typeOfSetAside": "NONE", "responseDeadLine": None})
    assert o.set_aside_code == "" and o.set_aside_category is None and o.response_deadline is None


def test_from_csv_row():
    row = {"NoticeId": "c1", "Title": "Widgets", "Sol#": "S", "Department/Ind.Agency": "DOD", "Sub-Tier": "ARMY",
           "Office": "OFC", "PostedDate": "2026-11-25 07:16:29", "Type": "Sources Sought", "SetASideCode": '["SBA"]',
           "SetASide": "", "ResponseDeadLine": "2026-12-01", "NaicsCode": "333924", "PopState": "PA",
           "Active": "Yes", "Link": "https://sam.gov/x", "Description": "Full text"}
    o = from_csv_row(row)
    assert o.agency == "DOD.ARMY.OFC" and o.set_aside_code == "SBA" and o.description == "Full text"
    assert o.response_deadline.hour == 23  # bare date -> end of day
    assert o.source == "extract"


def test_clean_code_variants():
    assert clean_code('["SBA"]') == "SBA"
    assert clean_code('[""]') == ""
    assert clean_code(" 8a ") == "8A"
    assert clean_code(None) == ""


def test_parse_datetime_variants():
    assert parse_datetime("2026-12-01T10:00:00").tzinfo is not None
    assert parse_datetime("not a date") is None
    assert parse_datetime("") is None


def test_is_open_and_roundtrip():
    o = make_opp()
    assert o.is_open(NOW)
    assert not make_opp(response_deadline=NOW - timedelta(days=1)).is_open(NOW)
    assert not make_opp(response_deadline=None).is_open(NOW)
    assert not make_opp(active=False).is_open(NOW)
    assert Opportunity.from_dict(o.to_dict()) == o
