"""Parse committed excerpts of real iShares exports.

Each fixture under ``tests/fixtures/holdings/`` is a hand-trimmed excerpt of a
file this repo actually downloaded — preamble, header and a dozen rows kept
verbatim — so these tests pin the parser to the published format rather than
to a format we imagined.  They read files from disk and never use the network.
"""

from pathlib import Path

import pytest

from capengine.holdings import (
    EmptyHoldingsError,
    Holding,
    load_holdings,
    weights_from_holdings,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "holdings"

REZ = FIXTURE_DIR / "rez_20251222_excerpt.csv"
REM = FIXTURE_DIR / "rem_20251222_excerpt.csv"
USRT = FIXTURE_DIR / "usrt_20260622_excerpt.csv"
EMPTY_TEMPLATE = FIXTURE_DIR / "rez_20261231_empty_template.csv"

POPULATED = [REZ, REM, USRT]


def test_every_fixture_file_is_present() -> None:
    assert sorted(path.name for path in FIXTURE_DIR.glob("*.csv")) == [
        "rem_20251222_excerpt.csv",
        "rez_20251222_excerpt.csv",
        "rez_20261231_empty_template.csv",
        "usrt_20260622_excerpt.csv",
    ]


@pytest.mark.parametrize("path", POPULATED, ids=lambda path: path.stem)
def test_populated_fixtures_parse_into_weights_summing_to_one(path: Path) -> None:
    weights = weights_from_holdings(load_holdings(path))

    assert weights
    assert sum(weights.values()) == pytest.approx(1.0)
    assert all(0.0 <= weight <= 1.0 for weight in weights.values())


def test_rez_excerpt_is_the_fifteen_column_shape() -> None:
    holdings = load_holdings(REZ)

    assert len(holdings) == 12
    assert len(holdings[0].raw) == 15
    assert "Type" not in holdings[0].raw

    first = holdings[0]
    assert first == Holding(
        ticker="WELL",
        name="WELLTOWER INC",
        sector="Real Estate",
        asset_class="Equity",
        weight_pct=20.94,
        market_value=162_289_179.30,
        quantity=870_510.00,
        raw=first.raw,
    )


def test_rez_excerpt_separates_equity_from_cash_and_futures() -> None:
    holdings = load_holdings(REZ)

    non_equity = {h.ticker: h.asset_class for h in holdings if not h.is_equity}
    assert non_equity == {
        "JPFFT": "Cash Collateral and Margins",
        "DJEH6": "Futures",
    }
    assert set(weights_from_holdings(holdings)).isdisjoint(non_equity)


def test_rem_excerpt_is_the_sixteen_column_shape_with_type() -> None:
    holdings = load_holdings(REM)

    assert len(holdings[0].raw) == 16
    assert holdings[0].raw["Type"] == "EQUITY"
    # ``Type`` sits between ``Name`` and ``Sector``, shifting every later
    # column right; name-mapping means the typed fields are unaffected.
    assert holdings[0].ticker == "NLY"
    assert holdings[0].sector == "Financials"
    assert holdings[0].weight_pct == 22.58
    assert holdings[0].market_value == 143_560_022.20


def test_rem_excerpt_aggregates_the_two_published_abr_lines() -> None:
    holdings = load_holdings(REM)

    abr_rows = [h for h in holdings if h.ticker == "ABR"]
    assert [h.weight_pct for h in abr_rows] == [2.93, 0.24]

    weights = weights_from_holdings(holdings)
    equity_total = sum(h.weight_pct for h in holdings if h.is_equity)
    assert weights["ABR"] == pytest.approx((2.93 + 0.24) / equity_total)


def test_rem_excerpt_keeps_the_negative_cash_row_out_of_the_weights() -> None:
    holdings = load_holdings(REM)

    cash = next(h for h in holdings if h.ticker == "USD")
    assert cash.weight_pct == -0.07
    assert cash.market_value == -473_723.31
    assert "USD" not in weights_from_holdings(holdings)


def test_usrt_excerpt_drops_the_placeholder_ticker_row() -> None:
    holdings = load_holdings(USRT)

    placeholder = next(h for h in holdings if h.ticker == "-")
    assert placeholder.is_equity
    assert placeholder.weight_pct == 0.0
    assert placeholder.name == "NEXPOINT DIVERSIFIED REAL ESTATE T"

    assert "-" not in weights_from_holdings(holdings)


def test_empty_template_fixture_raises_empty_holdings_error() -> None:
    with pytest.raises(EmptyHoldingsError, match="asOfDate"):
        load_holdings(EMPTY_TEMPLATE)
