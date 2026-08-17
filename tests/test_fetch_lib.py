"""Tests for the pure helpers behind the fetch tools.

Offline by construction: every input here is a literal ``bytes``/``str``.  The
network calls themselves live in ``tools/fetch_docs.py`` and
``tools/fetch_holdings.py`` and are deliberately not exercised.
"""

import json
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fetch_lib import (
    COMPUTATION_DATES,
    CORPUS_FILENAMES,
    DOCUMENT_URLS,
    FIXTURE_DATES,
    FIXTURE_REQUESTS,
    FUNDS,
    LSEG_NOT_FOUND_BYTES,
    FetchError,
    ManifestEntry,
    ManifestFormatError,
    NotAPdfError,
    build_manifest_entry,
    extract_version_string,
    filename_for_url,
    holdings_filename,
    holdings_url,
    manifest_json,
    merge_manifest_entries,
    parse_manifest_entries,
    sha256_hex,
    validate_pdf_bytes,
)

PDF_HEAD = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n"

ICB_URL = (
    "https://www.lseg.com/content/dam/ftse-russell/en_us/documents/"
    "ground-rules/icb-ground-rules.pdf"
)
MSCI_URL = (
    "https://www.msci.com/eqb/methodology/meth_docs/"
    "MSCI_10_40_Indexes_Methodology_Aug2021.pdf"
)


def test_document_urls_are_the_nine_corpus_documents() -> None:
    assert len(DOCUMENT_URLS) == 9
    assert len(set(DOCUMENT_URLS)) == 9
    assert all(url.startswith("https://") for url in DOCUMENT_URLS)
    assert all(url.endswith(".pdf") for url in DOCUMENT_URLS)
    assert sum("msci.com" in url for url in DOCUMENT_URLS) == 1


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (ICB_URL, "icb-ground-rules.pdf"),
        (MSCI_URL, "MSCI_10_40_Indexes_Methodology_Aug2021.pdf"),
        (
            "https://example.com/a/b/guide.pdf?download=true&v=2",
            "guide.pdf",
        ),
    ],
)
def test_filename_for_url(url: str, expected: str) -> None:
    assert filename_for_url(url) == expected


@pytest.mark.parametrize(
    "url",
    ["https://example.com/", "https://example.com/docs/", "https://example.com"],
)
def test_filename_for_url_rejects_urls_without_a_filename(url: str) -> None:
    with pytest.raises(ValueError, match="no filename"):
        filename_for_url(url)


def test_validate_pdf_bytes_accepts_a_pdf() -> None:
    validate_pdf_bytes("https://example.com/a.pdf", PDF_HEAD + b"trailing bytes")


def test_validate_pdf_bytes_rejects_html_and_names_the_size() -> None:
    html = b"<!DOCTYPE html><html><body>Page not found</body></html>" + b"x" * 5_000

    with pytest.raises(NotAPdfError) as excinfo:
        validate_pdf_bytes("https://example.com/a.pdf", html)

    message = str(excinfo.value)
    assert "https://example.com/a.pdf" in message
    assert f"{len(html):,} bytes" in message


def test_validate_pdf_bytes_flags_the_known_lseg_not_found_page() -> None:
    sentinel = b"<!DOCTYPE html>" + b"x" * (LSEG_NOT_FOUND_BYTES - 15)
    assert len(sentinel) == LSEG_NOT_FOUND_BYTES

    with pytest.raises(NotAPdfError) as excinfo:
        validate_pdf_bytes("https://example.com/a.pdf", sentinel)

    message = str(excinfo.value)
    assert "54,872 bytes" in message
    assert "LSEG" in message


def test_validate_pdf_bytes_rejects_an_empty_response() -> None:
    with pytest.raises(NotAPdfError) as excinfo:
        validate_pdf_bytes("https://example.com/a.pdf", b"")

    assert "0 bytes" in str(excinfo.value)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # FTSE Russell cover page: title, version, then the publication month.
        (
            "Ground Rules\nRussell US Indexes\nv5.2\nJune 2026\nftserussell.com",
            "v5.2, June 2026",
        ),
        # Same facts, written on one line with a comma already.
        ("Ground Rules v5.2, June 2026", "v5.2, June 2026"),
        # "Version" spelled out, and a parenthesised date.
        ("Capping Methodology Guide\nVersion 4.1 (March 2026)", "v4.1, March 2026"),
        # MSCI cover pages carry a month and year but no version number.
        ("MSCI 10/40 Indexes Methodology\nAugust 2021", "August 2021"),
        # A version with no date at all.
        ("ICB Ground Rules\nv2.10.1", "v2.10.1"),
        # Month case is normalised.
        ("ground rules\nv1.0\njune 2026", "v1.0, June 2026"),
        # A day-precise date still reports month and year.
        ("Ground Rules\n1 June 2026", "June 2026"),
        # Neither a version nor a date is present.
        ("Ground Rules\nPage 1 of 87\nContents", None),
        ("", None),
    ],
)
def test_extract_version_string(text: str, expected: str | None) -> None:
    assert extract_version_string(text) == expected


def test_extract_version_string_ignores_v_inside_words() -> None:
    assert extract_version_string("Overview 2026 covers 19 markets") is None


FETCHED_AT = datetime(2026, 8, 17, 9, 15, 0, tzinfo=UTC)


def test_manifest_entry_records_every_documented_field() -> None:
    entry = build_manifest_entry(
        "https://example.com/docs/icb-ground-rules.pdf",
        PDF_HEAD,
        version="v5.2, June 2026",
        fetched_at=FETCHED_AT,
    )

    assert entry.to_dict() == {
        "url": "https://example.com/docs/icb-ground-rules.pdf",
        "filename": "icb-ground-rules.pdf",
        "sha256": sha256_hex(PDF_HEAD),
        "bytes": len(PDF_HEAD),
        "version": "v5.2, June 2026",
        "fetched_at": "2026-08-17T09:15:00+00:00",
    }


def test_manifest_entry_keeps_a_missing_version_as_null() -> None:
    entry = build_manifest_entry(
        "https://example.com/docs/a.pdf", PDF_HEAD, version=None, fetched_at=FETCHED_AT
    )

    assert entry.version is None
    assert entry.to_dict()["version"] is None


def test_manifest_entry_defaults_the_timestamp_to_the_clock() -> None:
    before = datetime.now(UTC)

    entry = build_manifest_entry("https://example.com/a.pdf", PDF_HEAD, version=None)

    stamped = datetime.fromisoformat(entry.fetched_at)
    assert stamped.tzinfo is not None
    assert before <= stamped <= datetime.now(UTC)


def test_manifest_entry_rejects_a_timezone_naive_timestamp() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        build_manifest_entry(
            "https://example.com/a.pdf",
            PDF_HEAD,
            version=None,
            fetched_at=datetime(2026, 8, 17, 9, 15, 0),  # noqa: DTZ001
        )


def test_manifest_json_is_a_readable_document_list() -> None:
    entries = [
        build_manifest_entry(
            "https://example.com/docs/a.pdf",
            PDF_HEAD,
            version="v1.0, June 2026",
            fetched_at=FETCHED_AT,
        ),
        build_manifest_entry(
            "https://example.com/docs/b.pdf",
            PDF_HEAD + b"more",
            version=None,
            fetched_at=FETCHED_AT,
        ),
    ]

    text = manifest_json(entries)

    assert text.endswith("\n")
    payload: dict[str, Any] = json.loads(text)
    assert [doc["filename"] for doc in payload["documents"]] == ["a.pdf", "b.pdf"]
    assert payload["documents"][1]["version"] is None
    assert payload["documents"][1]["bytes"] == len(PDF_HEAD) + 4


def make_entry(
    filename: str, version: str | None = None, data: bytes = PDF_HEAD
) -> ManifestEntry:
    return build_manifest_entry(
        f"https://example.com/docs/{filename}",
        data,
        version=version,
        fetched_at=FETCHED_AT,
    )


def test_manifest_entries_round_trip_through_json() -> None:
    entries = [make_entry("a.pdf", "v1.0, June 2026"), make_entry("b.pdf", None)]

    assert parse_manifest_entries(manifest_json(entries)) == entries


@pytest.mark.parametrize(
    "text",
    [
        "not json at all",
        '{"documents": {}}',
        '{"documents": [[]]}',
        '{"documents": [{"url": "https://example.com/a.pdf"}]}',
        "[]",
    ],
)
def test_parse_manifest_entries_rejects_a_malformed_manifest(text: str) -> None:
    with pytest.raises(ManifestFormatError, match="manifest"):
        parse_manifest_entries(text)


def test_manifest_format_error_is_both_a_fetch_error_and_a_value_error() -> None:
    # fetch_docs.py falls back to "no previous manifest" by catching
    # ValueError; the FetchError base keeps it in the tools' own family.
    assert issubclass(ManifestFormatError, FetchError)
    assert issubclass(ManifestFormatError, ValueError)


def test_merge_keeps_previous_entries_for_documents_still_on_disk() -> None:
    previous = [make_entry("a.pdf"), make_entry("b.pdf"), make_entry("c.pdf")]
    current = [make_entry("b.pdf", "v2.0")]

    merged = merge_manifest_entries(
        previous, current, on_disk={"a.pdf", "b.pdf", "c.pdf"}
    )

    assert [item.filename for item in merged] == ["a.pdf", "b.pdf", "c.pdf"]
    assert {item.filename: item.version for item in merged}["b.pdf"] == "v2.0"


def test_merge_prefers_this_runs_entry_over_the_previous_manifest() -> None:
    previous = [make_entry("a.pdf", "v1.0", data=b"%PDF-old")]
    current = [make_entry("a.pdf", "v2.0", data=b"%PDF-new-and-longer")]

    merged = merge_manifest_entries(previous, current, on_disk={"a.pdf"})

    assert merged == list(current)


def test_merge_drops_entries_whose_file_is_no_longer_on_disk() -> None:
    previous = [make_entry("a.pdf"), make_entry("gone.pdf")]

    merged = merge_manifest_entries(previous, [], on_disk={"a.pdf"})

    assert [item.filename for item in merged] == ["a.pdf"]


def test_merge_of_a_wholly_failed_run_preserves_the_previous_manifest() -> None:
    previous = [make_entry("a.pdf"), make_entry("b.pdf")]

    merged = merge_manifest_entries(previous, [], on_disk={"a.pdf", "b.pdf"})

    assert merged == previous


def test_merge_orders_by_the_corpus_order_then_appends_extras_sorted() -> None:
    previous = [make_entry("z-extra.pdf"), make_entry("a-extra.pdf")]
    current = [make_entry("second.pdf"), make_entry("first.pdf")]

    merged = merge_manifest_entries(
        previous,
        current,
        on_disk={"first.pdf", "second.pdf", "z-extra.pdf", "a-extra.pdf"},
        order=("first.pdf", "second.pdf"),
    )

    assert [item.filename for item in merged] == [
        "first.pdf",
        "second.pdf",
        "a-extra.pdf",
        "z-extra.pdf",
    ]


def test_corpus_filenames_cover_every_document_url() -> None:
    assert len(CORPUS_FILENAMES) == len(DOCUMENT_URLS)
    assert CORPUS_FILENAMES[0] == "russell-us-indexes-construction-and-methodology.pdf"


def test_funds_and_fixture_dates_are_the_documented_ones() -> None:
    assert FUNDS == {"REZ": "239545", "REM": "239543", "USRT": "239544"}
    assert FIXTURE_DATES == ("20251222", "20260323", "20260622")


def test_the_computation_dates_are_the_first_fridays_of_the_review_months() -> None:
    """Appendix C: "Prices from the close of business on the first Friday in
    March, June, September and December will be used."

    These are the dates the capping factors are actually computed on, which is
    what makes them worth downloading: the effective-date files show the
    *result* of a capping run, and only these show its *input*.  Each one is
    checked to be the first Friday of the month its effective-date partner
    falls in, so the pairing cannot drift.
    """
    assert COMPUTATION_DATES == ("20251205", "20260306", "20260605")

    for effective, computation in zip(
        FIXTURE_DATES, COMPUTATION_DATES, strict=True
    ):
        effective_day = date(
            int(effective[:4]), int(effective[4:6]), int(effective[6:])
        )
        computation_day = date(
            int(computation[:4]), int(computation[4:6]), int(computation[6:])
        )
        assert (computation_day.year, computation_day.month) == (
            effective_day.year,
            effective_day.month,
        )
        assert computation_day.weekday() == 4
        assert computation_day.day <= 7


def test_every_fixture_download_covers_both_date_sets() -> None:
    """``--fixtures`` fetches the input and the output of each capping run.

    Kept as one list rather than two flags: a reconciliation that has the
    effective-date file without its first-Friday partner can only check which
    companies were capped, not by how much, and the pairing is what makes the
    factor values reproducible at all.
    """
    assert FIXTURE_REQUESTS == tuple(
        (ticker, date)
        for ticker in FUNDS
        for date in (*FIXTURE_DATES, *COMPUTATION_DATES)
    )
    assert len(FIXTURE_REQUESTS) == len(FUNDS) * 6


def test_holdings_url_matches_the_verified_endpoint_pattern() -> None:
    assert holdings_url(FUNDS["REZ"], "20251222") == (
        "https://www.blackrock.com/varnish-api/blk-one01-product-data/"
        "product-data/api/v1/get-fund-document"
        "?userType=individual&siteEntryPassthrough=true&locale=en_US"
        "&portfolioId=239545&asOfDate=20251222&component=holdings&fileType=csv"
    )


def test_holdings_url_carries_the_requested_fund_and_date() -> None:
    query = parse_qs(urlsplit(holdings_url(FUNDS["REM"], "20260622")).query)

    assert query["portfolioId"] == ["239543"]
    assert query["asOfDate"] == ["20260622"]
    assert query["component"] == ["holdings"]
    assert query["fileType"] == ["csv"]


@pytest.mark.parametrize(
    "as_of_date", ["2025-12-22", "2025122", "202512220", "20251340", "20260231", "abcd"]
)
def test_holdings_url_rejects_dates_the_endpoint_cannot_use(as_of_date: str) -> None:
    with pytest.raises(ValueError, match="YYYYMMDD"):
        holdings_url("239545", as_of_date)


def test_holdings_url_rejects_a_non_numeric_portfolio_id() -> None:
    with pytest.raises(ValueError, match="portfolio id"):
        holdings_url("REZ", "20251222")


def test_holdings_filename() -> None:
    assert holdings_filename("REZ", "20251222") == "REZ_20251222.csv"


def test_sha256_hex_matches_known_vectors() -> None:
    assert sha256_hex(b"") == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )
    assert sha256_hex(b"abc") == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
