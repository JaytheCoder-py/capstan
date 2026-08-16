"""Parse iShares holdings CSV exports into typed records.

The published files are not plain CSV tables: a preamble of fund-level rows
(name, as-of date, shares outstanding, ...) sits above the real header, the
header itself varies in width between funds, and a disclaimer block trails the
holdings.  Everything here is stdlib-only and offline; fetching the files is
the job of ``tools/fetch_holdings.py``.

Format facts this module is built around, all verified against live exports:

* The real header row is the first row whose first two cells are ``Ticker``
  and ``Name``.  The number of preamble rows above it varies by vintage, so it
  is located by scanning, never by a fixed offset.
* REZ/USRT publish 15 columns; REM publishes 16 — an extra ``Type`` column
  sits between ``Name`` and ``Sector`` and shifts every later column right.
  Columns are therefore mapped by header name, not by position.
* Numeric cells carry comma thousands separators and are quoted, and missing
  values are written as ``-``.
* Rows below the holdings are cash, cash collateral and futures lines rather
  than index constituents, and one fund publishes an equity row whose ticker
  is the ``-`` placeholder.
* A too-recent ``asOfDate`` returns a header-only template with no holdings.
"""

import csv
import io
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

#: Cell values used by the publisher to mean "no value".
_NULL_CELLS: Final = frozenset({"", "-", "--", "n/a", "na"})

#: Header cells identifying the real (non-preamble) header row.
_HEADER_PREFIX: Final = ("Ticker", "Name")

#: Columns the parser's own logic depends on: ``Ticker``/``Asset Class`` decide
#: whether a row is a holding, and ``Weight (%)`` carries the only number the
#: capping engine consumes.  Missing any of these is a format break, not an
#: empty export — see ``_validate_header``.  Every other column is optional and
#: reads as ``None``/``""`` when absent.
_REQUIRED_COLUMNS: Final = ("Ticker", "Name", "Asset Class", "Weight (%)")

#: ``Asset Class`` value marking a row as an index constituent.
EQUITY_ASSET_CLASS: Final = "Equity"


class HoldingsError(Exception):
    """Base class for holdings-parsing failures."""


class HoldingsFormatError(HoldingsError):
    """The text does not look like an iShares holdings export."""


class EmptyHoldingsError(HoldingsError):
    """The export is a header-only template with no holdings rows.

    iShares serves this when the requested ``asOfDate`` is more recent than
    the latest published file, so it means "ask for an earlier date", not
    "this fund is empty".
    """


@dataclass(frozen=True)
class Holding:
    """One row of an iShares holdings export.

    ``raw`` keeps every cell keyed by its header name so callers can reach
    columns this type does not promote (``Location``, ``Exchange``, ``Type``,
    ...).  It takes no part in equality, which compares the typed fields only.
    """

    ticker: str
    name: str
    sector: str
    asset_class: str
    weight_pct: float
    market_value: float | None
    quantity: float | None
    raw: Mapping[str, str] = field(compare=False, repr=False)

    @property
    def is_equity(self) -> bool:
        """Whether this row is an equity constituent rather than cash."""
        return self.asset_class == EQUITY_ASSET_CLASS


def parse_number(text: str) -> float | None:
    """Parse a published numeric cell, or return ``None`` when it has no value.

    Handles comma thousands separators, surrounding whitespace, and the
    publisher's ``-`` placeholder.  Anything that is not a number reads as no
    value rather than raising, because these cells are free-form in practice.
    """
    cleaned = text.strip().strip('"').replace(",", "")
    if cleaned.lower() in _NULL_CELLS:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _find_header_index(rows: Sequence[Sequence[str]]) -> int:
    """Return the index of the real header row, scanning from the top."""
    for index, row in enumerate(rows):
        cells = [cell.strip() for cell in row[: len(_HEADER_PREFIX)]]
        if tuple(cells) == _HEADER_PREFIX:
            return index
    raise HoldingsFormatError(
        "no holdings header row found: expected a row starting with "
        f"{','.join(_HEADER_PREFIX)}"
    )


def _validate_header(header: Sequence[str]) -> None:
    """Raise unless the located header carries every column the parser needs.

    Without this check a renamed or dropped column is misdiagnosed: a missing
    ``Asset Class`` makes every row fail the holding test and surfaces as
    ``EmptyHoldingsError`` ("your as-of date is too recent"), and a missing
    ``Weight (%)`` is worse still — silent, with every weight reading 0.0.
    """
    present = set(header)
    missing = [name for name in _REQUIRED_COLUMNS if name not in present]
    if missing:
        raise HoldingsFormatError(
            "holdings header is missing required column(s): "
            f"{', '.join(missing)}; found {', '.join(header)}"
        )


def _row_to_mapping(header: Sequence[str], row: Sequence[str]) -> dict[str, str]:
    """Zip a data row onto the header names, padding short rows with ``''``."""
    return {
        name: (row[index].strip() if index < len(row) else "")
        for index, name in enumerate(header)
    }


def _is_data_row(record: Mapping[str, str]) -> bool:
    """Whether a mapped row is a holding rather than blank or disclaimer text.

    Every real row carries both a ticker and an asset class; the trailing
    disclaimer paragraphs and blank separator rows carry neither.
    """
    return bool(record.get("Ticker")) and bool(record.get("Asset Class"))


def parse_holdings(text: str) -> list[Holding]:
    """Parse holdings-export text into records, in published order.

    Raises:
        HoldingsFormatError: no ``Ticker,Name`` header row is present, or the
            header is missing a column the parser depends on.
        EmptyHoldingsError: a complete header is present but no holdings
            follow it.
    """
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    header_index = _find_header_index(rows)
    header = [cell.strip() for cell in rows[header_index]]
    _validate_header(header)

    holdings: list[Holding] = []
    for row in rows[header_index + 1 :]:
        record = _row_to_mapping(header, row)
        if not _is_data_row(record):
            continue
        weight = parse_number(record.get("Weight (%)", ""))
        holdings.append(
            Holding(
                ticker=record.get("Ticker", ""),
                name=record.get("Name", ""),
                sector=record.get("Sector", ""),
                asset_class=record.get("Asset Class", ""),
                weight_pct=0.0 if weight is None else weight,
                market_value=parse_number(record.get("Market Value", "")),
                quantity=parse_number(record.get("Quantity", "")),
                raw=record,
            )
        )

    if not holdings:
        raise EmptyHoldingsError(
            "holdings export contains a header but no holdings rows; the "
            "requested asOfDate is probably more recent than the latest "
            "published file"
        )
    return holdings


def load_holdings(path: Path) -> list[Holding]:
    """Read and parse a holdings export from disk."""
    return parse_holdings(path.read_text(encoding="utf-8-sig"))


def weights_from_holdings(records: Iterable[Holding]) -> dict[str, float]:
    """Return ticker to weight over equity rows, normalized to sum to 1.0.

    Published weights are percentages that do not sum to exactly 100 — cash
    and derivative rows take a slice, and each weight is rounded — so equity
    weights are renormalized over their own total.  Repeated tickers (a fund
    can hold two lines of the same issue) are summed before normalizing.

    Equity rows published without a ticker are dropped when they carry no
    weight, because ``-`` is a placeholder rather than an identifier and would
    otherwise become a fabricated constituent that two such rows could collide
    in.  A weight-carrying row with no ticker is an error instead of a silent
    guess.

    Raises:
        EmptyHoldingsError: no equity rows are present.
        HoldingsFormatError: an equity row carries weight but no ticker, or
            the equity weights do not sum to a positive total, which means the
            weight column did not parse as expected.
    """
    equities = [record for record in records if record.is_equity]
    if not equities:
        raise EmptyHoldingsError(
            f"no rows with asset class {EQUITY_ASSET_CLASS!r} to build weights from"
        )

    weights: dict[str, float] = {}
    for record in equities:
        if record.ticker.lower() in _NULL_CELLS:
            if record.weight_pct != 0.0:
                raise HoldingsFormatError(
                    f"equity row {record.name!r} carries "
                    f"{record.weight_pct}% but no ticker to key it by"
                )
            continue
        weights[record.ticker] = weights.get(record.ticker, 0.0) + record.weight_pct

    total = sum(weights.values())
    if total <= 0.0:
        raise HoldingsFormatError(
            f"equity weights sum to {total}, expected a positive total"
        )
    return {ticker: weight / total for ticker, weight in weights.items()}
