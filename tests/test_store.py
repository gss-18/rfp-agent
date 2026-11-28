import csv
from datetime import timedelta

from conftest import NOW, make_opp

from rfp_agent import store

HEADER = ["NoticeId", "Title", "Sol#", "Department/Ind.Agency", "Sub-Tier", "Office", "PostedDate", "Type",
          "SetASideCode", "SetASide", "ResponseDeadLine", "NaicsCode", "PopState", "Active", "Link", "Description"]


def write_csv(path, rows):
    with path.open("w", encoding="cp1252", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HEADER)
        w.writeheader()
        for r in rows:
            w.writerow({h: r.get(h, "") for h in HEADER})


def test_read_extract_filters_open(tmp_path):
    p = tmp_path / "x.csv"
    write_csv(p, [
        {"NoticeId": "open", "Title": "Data ’s", "ResponseDeadLine": "2026-12-20", "Active": "Yes"},
        {"NoticeId": "past", "Title": "Old", "ResponseDeadLine": "2026-01-01", "Active": "Yes"},
        {"NoticeId": "nodl", "Title": "Award", "ResponseDeadLine": "", "Active": "Yes"},
    ])
    ids = [o.notice_id for o in store.read_extract(p, now=NOW)]
    assert ids == ["open"]
    assert len(list(store.read_extract(p, open_only=False, now=NOW))) == 3


def test_merge_prefers_api_but_keeps_extract_text():
    ext = make_opp(notice_id="a", description="full text", source="extract", title="old")
    api = make_opp(notice_id="a", description="https://api.sam.gov/desc", source="api", title="new")
    other = make_opp(notice_id="b", source="extract")
    merged = {o.notice_id: o for o in store.merge([api], [ext, other])}
    assert merged["a"].title == "new" and merged["a"].description == "full text" and "b" in merged


def test_save_load_roundtrip(tmp_path):
    p = tmp_path / "s.jsonl"
    opps = [make_opp(notice_id="a"), make_opp(notice_id="b")]
    assert store.save(opps, p) == 2
    assert store.load(p) == opps
    assert store.load(tmp_path / "missing.jsonl") == []


def test_build_store_counts(tmp_path):
    p = tmp_path / "x.csv"
    write_csv(p, [{"NoticeId": "e1", "Title": "E", "ResponseDeadLine": "2026-12-20", "Active": "Yes"}])
    api_rows = [{"noticeId": "a1", "title": "A", "responseDeadLine": (NOW + timedelta(days=5)).isoformat()},
                {"noticeId": "a2", "title": "B", "responseDeadLine": None}]
    out = tmp_path / "o.jsonl"
    counts = store.build_store(api_rows, p, out, now=NOW)
    assert counts == {"api_rows": 2, "extract_rows": 1, "merged": 3, "duplicates_removed": 0, "open_saved": 2}
    assert {o.notice_id for o in store.load(out)} == {"e1", "a1"}


def test_dedupe_keeps_latest_amendment():
    from datetime import date

    base = make_opp(notice_id="v1", solicitation_number="W912-26-R-0001", agency="DEPT OF THE ARMY.ACC",
                    posted_date=date(2026, 11, 1), title="Help desk")
    amend = make_opp(notice_id="v2", solicitation_number="w912 26 r 0001", agency="DEPT OF THE ARMY.ACC-2",
                     posted_date=date(2026, 11, 20), title="Help desk - Amendment 1")
    same_id = make_opp(notice_id="v2", solicitation_number="", posted_date=date(2026, 11, 2))
    other_agency = make_opp(notice_id="n1", solicitation_number="W912-26-R-0001", agency="DEPT OF THE NAVY")
    placeholder_a = make_opp(notice_id="p1", solicitation_number="N/A")
    placeholder_b = make_opp(notice_id="p2", solicitation_number="N/A")
    kept, removed = store.dedupe([base, amend, same_id, other_agency, placeholder_a, placeholder_b])
    assert [o.notice_id for o in kept] == ["v2", "n1", "p1", "p2"]
    assert kept[0].title == "Help desk - Amendment 1" and removed == 2


def test_build_store_and_toolbox_drop_duplicates(tmp_path):
    from rfp_agent.tools import Toolbox

    p = tmp_path / "x.csv"
    write_csv(p, [
        {"NoticeId": "old", "Sol#": "ABC-123", "Department/Ind.Agency": "GSA", "Title": "Data",
         "PostedDate": "2026-10-01", "ResponseDeadLine": "2026-12-20", "Active": "Yes"},
        {"NoticeId": "new", "Sol#": "ABC-123", "Department/Ind.Agency": "GSA", "Title": "Data (amended)",
         "PostedDate": "2026-11-01", "ResponseDeadLine": "2026-12-22", "Active": "Yes"},
    ])
    out = tmp_path / "o.jsonl"
    counts = store.build_store([], p, out, now=NOW)
    assert counts["duplicates_removed"] == 1 and counts["open_saved"] == 1
    # The toolbox also dedupes an older store file that still holds both versions.
    store.save([make_opp(notice_id="a", solicitation_number="X-1234"),
                make_opp(notice_id="b", solicitation_number="X-1234", posted_date=NOW.date())], out)
    res = Toolbox(store_file=out, now=NOW).search_opportunities()
    assert [r["notice_id"] for r in res["results"]] == ["b"]


def test_download_extract_streams_to_file(tmp_path):
    import httpx

    def handler(req):
        assert req.url.host == "falextracts.s3.amazonaws.com"
        return httpx.Response(200, content=b"NoticeId,Title\n1,A\n")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    dest = store.download_extract(tmp_path / "raw" / "x.csv", client=client)
    assert dest.read_bytes().startswith(b"NoticeId") and not dest.with_suffix(".part").exists()
