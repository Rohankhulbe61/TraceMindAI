from types import SimpleNamespace

from app.services.timeline_service import _ocr_timestamp_events, is_event_worthy_record
from app.services.timestamp_utils import parse_timestamp_to_utc
from app.services.verification_service import _source_dependency
from app.services.entity_service import _normalize_amount


def row(index, text, file="file", page=1):
    return SimpleNamespace(
        id=str(index), evidence_id=file, record_index=index,
        page_or_row=f"OCR page {page} line {index}",
        content="Displayed text: " + text, structured_json={"kind": "ocr_displayed_text"},
    )


def test_explicit_ocr_date_time_pair_and_utc():
    rows = [row(1, "Transaction Date: 20/12/2026"), row(2, "Transaction Time: 11:15:42 AM")]
    recovered = _ocr_timestamp_events(rows)
    raw, dt, zone, date_row = recovered["2"]
    assert dt.isoformat() == "2026-12-20T05:45:42+00:00"
    assert date_row.id == "1"
    assert "assumed" in zone.lower()


def test_do_not_join_unrelated_fields_or_pages_or_unreadable_times():
    assert not _ocr_timestamp_events([row(1, "Date: 20/12/2026"), row(2, "Transaction Time: 11:15 AM")])
    assert not _ocr_timestamp_events([row(1, "Date: 20/12/2026"), row(2, "Time: 11:15 AM", page=2)])
    assert not _ocr_timestamp_events([row(1, "Date: 20/12/2026"), row(2, "Time: 0000 11:30 g00")])


def test_report_and_email_headers_are_distinct_from_metadata():
    rows = [row(0, "POLICE INCIDENT REPORT"), row(1, "Date: 18/12/2026 Time: 09:45 AM")]
    assert _ocr_timestamp_events(rows)["1"][1].isoformat() == "2026-12-18T04:15:00+00:00"
    assert not _ocr_timestamp_events([row(0, "PERSONAL NOTES"), row(1, "Date: 20 December 2026")])
    assert _ocr_timestamp_events([row(0, "From: a@example.test"), row(1, "To: b@example.test"),
                                  row(2, "Date: 19 December 2026, 10:32 AM")])["2"][1] is not None


def test_file_distinction_does_not_prove_independence():
    a = row(1, "A repeated statement from the original source", file="a")
    b = row(2, "A repeated statement from the original source", file="b")
    assert _source_dependency(a, b) == "POSSIBLY_DERIVED_OR_DUPLICATED"
    b.content = "A different account of the event"
    assert _source_dependency(a, b) == "INDEPENDENCE_UNVERIFIED"
    b.evidence_id = "a"
    assert _source_dependency(a, b) == "SAME_EVIDENCE_FILE"


def test_chat_dates_are_scoped_and_damaged_clocks_are_not_repaired():
    rows = [row(0, "EXPORTED CHAT"), row(1, "20/12/2026"),
            row(2, "09:15 AM - Alex: Hello"), row(3, "0:32 AM - Alex: Hello"),
            row(4, "09:18 AM - Sam: Hello", page=2)]
    result = _ocr_timestamp_events(rows)
    assert set(result) == {"2"}
    assert result["2"][3].id == "1"


def test_ocr_wrapped_prose_is_not_a_separate_event():
    assert not is_event_worthy_record(row(1, "reported receiving suspicious communication from an unknown"))
    assert is_event_worthy_record(row(2, "20 Dec 2026, 11:30 AM - Statement recorded."))


def test_amount_normalization_preserves_currency():
    assert _normalize_amount("INR 45,000.00") == _normalize_amount("₹45000") == "INR 45000"
    assert _normalize_amount("$45,000") == "USD 45000"
    assert _normalize_amount("45000") != _normalize_amount("INR 45000")
