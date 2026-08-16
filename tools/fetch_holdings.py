"""Download iShares holdings CSVs into ``data/`` (gitignored).

Thin by design: the endpoint pattern, the fund ids, the reconciliation dates
and the filenames all live in ``fetch_lib``; the parsing lives in
``capstan.holdings``.  Both are covered by offline tests.  What is left here is
the HTTP call, the file write, and the progress reporting.

Usage::

    python tools/fetch_holdings.py --fixtures
    python tools/fetch_holdings.py --fund REZ --date 20251222
"""

import argparse
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fetch_lib import (
    FIXTURE_DATES,
    FUNDS,
    holdings_filename,
    holdings_url,
)

from capstan.holdings import HoldingsError, load_holdings, weights_from_holdings

USER_AGENT = "capstan-fetch/0.1 (research holdings downloader)"

DEFAULT_OUT_DIR = Path("data")
FIXTURES_SUBDIR = "fixtures"
DEFAULT_TIMEOUT_SECONDS = 120


def download(url: str, timeout: int) -> bytes:
    """Fetch a URL and return its bytes."""
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=timeout) as response:
        data: bytes = response.read()
    return data


def fetch_holdings(ticker: str, as_of_date: str, out_dir: Path, timeout: int) -> Path:
    """Download one fund's holdings for one date and save the CSV."""
    data = download(holdings_url(FUNDS[ticker], as_of_date), timeout)
    path = out_dir / holdings_filename(ticker, as_of_date)
    path.write_bytes(data)
    return path


def report(path: Path) -> str:
    """Summarise a saved holdings file by parsing it."""
    holdings = load_holdings(path)
    equities = [holding for holding in holdings if holding.is_equity]
    weights = weights_from_holdings(holdings)
    return (
        f"{len(holdings)} rows, {len(equities)} equity, "
        f"{len(weights)} weights, {path.stat().st_size:,} bytes"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixtures",
        action="store_true",
        help="download every fund at every reconciliation date",
    )
    parser.add_argument("--fund", choices=sorted(FUNDS), help="fund ticker")
    parser.add_argument("--date", help="as-of date, YYYYMMDD")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    args = parser.parse_args(argv)

    out_dir: Path = args.out_dir
    if args.fixtures:
        requests = [(ticker, date) for ticker in FUNDS for date in FIXTURE_DATES]
        out_dir = out_dir / FIXTURES_SUBDIR
    elif args.fund and args.date:
        requests = [(args.fund, args.date)]
    else:
        parser.error("pass --fixtures, or both --fund and --date")

    out_dir.mkdir(parents=True, exist_ok=True)

    failures: list[str] = []
    for ticker, as_of_date in requests:
        label = f"{ticker} {as_of_date}"
        try:
            path = fetch_holdings(ticker, as_of_date, out_dir, args.timeout)
            summary = report(path)
        except (HoldingsError, HTTPError, URLError, OSError, ValueError) as error:
            failures.append(f"{label}: {error}")
            print(f"FAIL {label}: {error}", file=sys.stderr)
            continue
        print(f"OK   {label}  {summary}")

    print(f"\n{len(requests) - len(failures)}/{len(requests)} files -> {out_dir}")
    if failures:
        print(f"{len(failures)} download(s) failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
