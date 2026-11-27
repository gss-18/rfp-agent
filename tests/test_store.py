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
    assert counts == {"api_rows": 2, "extract_rows": 1, "merged": 3, "open_saved": 2}
    assert {o.notice_id for o in store.load(out)} == {"e1", "a1"}


def test_download_extract_streams_to_file(tmp_path):
    import httpx

    def handler(req):
        assert req.url.host == "falextracts.s3.amazonaws.com"
        return httpx.Response(200, content=b"NoticeId,Title\n1,A\n")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    dest = store.download_extract(tmp_path / "raw" / "x.csv", client=client)
    assert dest.read_bytes().startswith(b"NoticeId") and not dest.with_suffix(".part").exists()
