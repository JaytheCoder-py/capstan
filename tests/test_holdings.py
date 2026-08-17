"""Tests for the iShares holdings CSV parser.

Every case here is offline: the inputs are literal CSV text or files written
into ``tmp_path``.  No test in this module opens a network connection.
"""

from pathlib import Path

import pytest

from capengine.holdings import (
    EmptyHoldingsError,
    Holding,
    HoldingsError,
    HoldingsFormatError,
    load_holdings,
    parse_holdings,
    parse_number,
    weights_from_holdings,
)

# A REZ/USRT-shaped file: 15 columns, a multi-row preamble, quoted thousands
# separators, and a trailing disclaimer block after the holdings.
REZ_STYLE_CSV = """\
iShares Residential and Multisector Real Estate ETF
Fund Holdings as of,"Dec 22, 2025"
Inception Date,"May 01, 2007"
Shares Outstanding,"5,850,000.00"
Stock,"-"
Bond,"-"
\x20
Ticker,Name,Sector,Asset Class,Market Value,Weight (%),Notional Value,Quantity,Price,Location,Exchange,Currency,FX Rate,Market Currency,Accrual Date
WELL,WELLTOWER INC,Real Estate,Equity,"79,988,290.44",12.62,"79,988,290.44","521,905.00",153.26,United States,New York Stock Exchange Inc.,USD,1.00,USD,-
PSA,"PUBLIC STORAGE REIT, INC",Real Estate,Equity,"41,120,006.10",6.49,"41,120,006.10","152,300.00",270.00,United States,New York Stock Exchange Inc.,USD,1.00,USD,-
XTSLA,BLK CSH FND TREASURY SL AGENCY,Cash and/or Derivatives,Money Market,"1,254,300.00",0.20,"1,254,300.00","1,254,300.00",1.00,United States,-,USD,1.00,USD,-
USD,USD CASH,Cash and/or Derivatives,Cash,"-12,500.00",-0.01,"-12,500.00","-12,500.00",1.00,-,-,USD,1.00,USD,-
\x20
\x20
The performance quoted represents past performance and does not guarantee future results.
"""

# A REM-shaped file: 16 columns (an extra ``Type`` column), and a shorter
# preamble, so header position differs from the REZ vintage above.
REM_STYLE_CSV = """\
iShares Mortgage Real Estate ETF
Fund Holdings as of,"Dec 22, 2025"
\x20
Ticker,Name,Sector,Asset Class,Market Value,Weight (%),Notional Value,Quantity,Price,Location,Exchange,Currency,FX Rate,Market Currency,Type,Accrual Date
AGNC,AGNC INVESTMENT CORP,Financials,Equity,"71,027,846.00",14.03,"71,027,846.00","7,412,300.00",9.58,United States,Nasdaq,USD,1.00,USD,Equity,-
STWD,STARWOOD PROPERTY TRUST INC,Financials,Equity,"31,988,120.50",6.32,"31,988,120.50","1,650,420.00",19.38,United States,New York Stock Exchange Inc.,USD,1.00,USD,Equity,-
"""


def test_parses_rez_style_rows_after_variable_preamble() -> None:
    holdings = parse_holdings(REZ_STYLE_CSV)

    assert [h.ticker for h in holdings] == ["WELL", "PSA", "XTSLA", "USD"]
    assert holdings[0] == Holding(
        ticker="WELL",
        name="WELLTOWER INC",
        sector="Real Estate",
        asset_class="Equity",
        weight_pct=12.62,
        market_value=79_988_290.44,
        quantity=521_905.00,
        raw=holdings[0].raw,
    )


def test_quoted_fields_with_embedded_commas_stay_intact() -> None:
    holdings = parse_holdings(REZ_STYLE_CSV)

    psa = holdings[1]
    assert psa.name == "PUBLIC STORAGE REIT, INC"
    assert psa.market_value == 41_120_006.10
    assert psa.quantity == 152_300.00


def test_negative_and_placeholder_numbers() -> None:
    holdings = parse_holdings(REZ_STYLE_CSV)

    cash = holdings[3]
    assert cash.asset_class == "Cash"
    assert cash.weight_pct == -0.01
    assert cash.market_value == -12_500.00


def test_trailing_disclaimer_rows_are_not_holdings() -> None:
    holdings = parse_holdings(REZ_STYLE_CSV)

    assert all("performance quoted" not in h.ticker for h in holdings)
    assert len(holdings) == 4


def test_rem_style_extra_type_column_mapped_by_header_name() -> None:
    holdings = parse_holdings(REM_STYLE_CSV)

    assert [h.ticker for h in holdings] == ["AGNC", "STWD"]
    # ``Type`` shifts ``Accrual Date`` right; name-mapping must be unaffected.
    assert holdings[0].weight_pct == 14.03
    assert holdings[0].quantity == 7_412_300.00
    assert holdings[0].raw["Type"] == "Equity"
    assert holdings[0].raw["Market Currency"] == "USD"


def test_header_is_found_by_scanning_not_by_fixed_offset() -> None:
    padded = "extra vintage note\n" * 9 + REM_STYLE_CSV

    assert [h.ticker for h in parse_holdings(padded)] == ["AGNC", "STWD"]


def test_missing_header_row_raises_format_error() -> None:
    with pytest.raises(HoldingsFormatError, match="Ticker,Name"):
        parse_holdings("Fund Holdings as of,\"Dec 22, 2025\"\nno,header,here\n")


def test_header_without_asset_class_is_a_format_error_not_an_empty_export() -> None:
    # Every row would fail the "is this a holding?" test, leaving no rows — the
    # symptom of a too-recent asOfDate.  A renamed column must not be reported
    # as "ask for an earlier date".
    renamed = REZ_STYLE_CSV.replace("Asset Class", "AssetClass")

    with pytest.raises(HoldingsFormatError) as excinfo:
        parse_holdings(renamed)

    assert "Asset Class" in str(excinfo.value)
    assert not isinstance(excinfo.value, EmptyHoldingsError)


def test_header_without_the_weight_column_is_a_format_error() -> None:
    # The dangerous one: without this check every weight silently reads 0.0
    # and the export looks perfectly valid.
    renamed = REZ_STYLE_CSV.replace("Weight (%)", "Weight Percent")

    with pytest.raises(HoldingsFormatError, match=r"Weight \(%\)"):
        parse_holdings(renamed)


def test_every_missing_required_column_is_named() -> None:
    renamed = REZ_STYLE_CSV.replace("Asset Class", "AssetClass").replace(
        "Weight (%)", "Weight Percent"
    )

    with pytest.raises(HoldingsFormatError) as excinfo:
        parse_holdings(renamed)

    message = str(excinfo.value)
    assert "Asset Class" in message
    assert "Weight (%)" in message


def test_a_complete_header_with_no_rows_still_raises_empty_holdings_error() -> None:
    # The distinct signal must keep firing for the case it actually means.
    header_only = "\n".join(REZ_STYLE_CSV.splitlines()[:8]) + "\n"

    with pytest.raises(EmptyHoldingsError, match="asOfDate"):
        parse_holdings(header_only)


# What iShares serves when the requested asOfDate is more recent than the
# latest published file: the header, and nothing under it.
HEADER_ONLY_CSV = """\
iShares Residential and Multisector Real Estate ETF
Fund Holdings as of,"Aug 17, 2026"
\x20
Ticker,Name,Sector,Asset Class,Market Value,Weight (%),Notional Value,Quantity,Price,Location,Exchange,Currency,FX Rate,Market Currency,Accrual Date
\x20
\x20
"""


def test_header_only_template_raises_empty_holdings_error() -> None:
    with pytest.raises(EmptyHoldingsError, match="asOfDate"):
        parse_holdings(HEADER_ONLY_CSV)


def test_empty_and_format_errors_are_distinguishable() -> None:
    assert issubclass(EmptyHoldingsError, HoldingsError)
    assert issubclass(HoldingsFormatError, HoldingsError)
    assert not issubclass(EmptyHoldingsError, HoldingsFormatError)


def test_load_holdings_reads_a_file_including_a_byte_order_mark(
    tmp_path: Path,
) -> None:
    path = tmp_path / "REZ_20251222.csv"
    path.write_text(REZ_STYLE_CSV, encoding="utf-8-sig")

    holdings = load_holdings(path)

    assert [h.ticker for h in holdings] == ["WELL", "PSA", "XTSLA", "USD"]


def make_holding(
    ticker: str, weight_pct: float, asset_class: str = "Equity"
) -> Holding:
    return Holding(
        ticker=ticker,
        name=f"{ticker} NAME",
        sector="Real Estate",
        asset_class=asset_class,
        weight_pct=weight_pct,
        market_value=None,
        quantity=None,
        raw={},
    )


def test_weights_normalize_to_one_from_percentages() -> None:
    # Published percentages summing to 99.98, not 100.
    records = [
        make_holding("AAA", 50.00),
        make_holding("BBB", 30.00),
        make_holding("CCC", 19.98),
    ]

    weights = weights_from_holdings(records)

    assert sum(weights.values()) == pytest.approx(1.0)
    assert weights["AAA"] == pytest.approx(50.00 / 99.98)
    assert weights["CCC"] == pytest.approx(19.98 / 99.98)


def test_weights_exclude_non_equity_rows() -> None:
    records = [
        make_holding("AAA", 60.0),
        make_holding("BBB", 39.0),
        make_holding("XTSLA", 0.9, asset_class="Money Market"),
        make_holding("USD", 0.1, asset_class="Cash"),
    ]

    weights = weights_from_holdings(records)

    assert set(weights) == {"AAA", "BBB"}
    assert sum(weights.values()) == pytest.approx(1.0)
    assert weights["AAA"] == pytest.approx(60.0 / 99.0)


def test_weights_aggregate_repeated_tickers() -> None:
    records = [
        make_holding("AAA", 40.0),
        make_holding("AAA", 20.0),
        make_holding("BBB", 40.0),
    ]

    weights = weights_from_holdings(records)

    assert weights == pytest.approx({"AAA": 0.6, "BBB": 0.4})


def test_weights_from_real_style_file_use_equity_rows_only() -> None:
    weights = weights_from_holdings(parse_holdings(REZ_STYLE_CSV))

    assert set(weights) == {"WELL", "PSA"}
    assert weights["WELL"] == pytest.approx(12.62 / (12.62 + 6.49))


def test_weights_drop_unidentifiable_zero_weight_rows() -> None:
    # USRT publishes a "-" ticker for at least one 0.00% equity line; keying a
    # weight vector by "-" would invent a constituent and could merge two
    # different ones.
    records = [
        make_holding("AAA", 60.0),
        make_holding("BBB", 40.0),
        make_holding("-", 0.0),
    ]

    weights = weights_from_holdings(records)

    assert set(weights) == {"AAA", "BBB"}


def test_weights_reject_an_unidentifiable_row_that_carries_weight() -> None:
    records = [make_holding("AAA", 60.0), make_holding("-", 40.0)]

    with pytest.raises(HoldingsFormatError, match="- NAME"):
        weights_from_holdings(records)


def test_weights_without_equity_rows_raise_empty_holdings_error() -> None:
    records = [make_holding("USD", 100.0, asset_class="Cash")]

    with pytest.raises(EmptyHoldingsError, match="Equity"):
        weights_from_holdings(records)


def test_weights_summing_to_zero_raise_format_error() -> None:
    records = [make_holding("AAA", 0.0), make_holding("BBB", 0.0)]

    with pytest.raises(HoldingsFormatError, match="positive"):
        weights_from_holdings(records)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12,345.67", 12_345.67),
        ("1,254,300.00", 1_254_300.00),
        ("-12,500.00", -12_500.00),
        ("153.26", 153.26),
        ("-", None),
        ("", None),
        ("  ", None),
        ("N/A", None),
    ],
)
def test_parse_number(text: str, expected: float | None) -> None:
    assert parse_number(text) == expected
