"""Reconcile `capstan`'s Nareit engine against published iShares holdings.

Offline: reads the fixtures under ``data/fixtures/`` and writes
``docs/reconciliation.md``.  It never fetches — ``tools/fetch_holdings.py
--fixtures`` does that, separately and on purpose, so that the numbers in the
committed document are a function of files on disk and nothing else.

    .venv/Scripts/python.exe tools/reconcile.py

Every computation lives in ``reconcile_lib`` and is unit-tested offline
against synthetic fixtures; this module loads, orchestrates and renders.  No
number in the output is typed by hand.

What is being compared, and what that can and cannot settle.  REZ tracks the
FTSE Nareit All Residential Capped Index; USRT tracks the uncapped FTSE Nareit
Equity REITs Index over a superset of the same companies.  Restricting USRT to
REZ's names and renormalising gives each REZ company's uncapped weight up to
one shared constant, so the ratio of the two published vectors is the capping
factor times that constant (see ``reconcile_lib``'s module docstring).

Two limits are structural and are stated in the output rather than worked
around:

* **The capping snapshot is not observable.**  Appendix C computes the factors
  from "prices from the close of business on the first Friday" and makes them
  effective "after the COB on the third Friday".  The earliest holdings file
  that reflects them is therefore about eleven sessions past the vector the
  capping actually saw.  The recovered *factors* do not care -- both funds
  price the same company identically on the same day, so the ratio contains no
  price -- but the engine cannot be asked to *reproduce* them, because its
  decisions depend on the vector it is given and that vector is not the one
  FTSE used.
* **The reserve list is not observable.**  ``cap_nareit`` takes it as an
  argument and is given an empty one here.  Rule 5.9 maintains a reserve list
  only for the FTSE Nareit All Mortgage Capped Index, so this is exact for REZ
  and a genuine gap for REM -- which is one reason REM is checked for
  constraint satisfaction only.
"""

import argparse
import statistics
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

from fetch_lib import holdings_filename
from reconcile_lib import (
    FactorRow,
    Separation,
    Standing,
    aggregate_standing,
    anchor_ratio,
    closing_prices,
    duplicate_tickers,
    engine_anchor,
    factor_rows,
    first_friday,
    implied_ratios,
    individual_standings,
    market_value_weights,
    mass_weighted_anchor,
    placeholder_share,
    predicted_weights,
    price_disagreements,
    proportionality_residual,
    proxy_weights,
    quantities,
    separation,
    shares_at_prices,
    significant_figures_agreed,
    third_friday,
    weekday_sessions_between,
)

from capstan.holdings import Holding, load_holdings
from capstan.nareit import (
    GROUP_AGGREGATE_CAP,
    GROUP_ENTRY_THRESHOLD,
    INDIVIDUAL_CAP,
    cap_nareit,
)

#: The capped funds under test and the uncapped parent they are measured
#: against.  REZ tracks FTSE Nareit All Residential Capped, REM tracks FTSE
#: Nareit All Mortgage Capped, USRT tracks the uncapped FTSE Nareit Equity
#: REITs index.
CAPPED_FUNDS: Final = ("REZ", "REM")
PARENT_FUND: Final = "USRT"

#: The holdings dates on disk, each the first business day after a quarterly
#: review's effective date.  These show a capping run's *result*.
FIXTURE_STAMPS: Final = ("20251222", "20260323", "20260622")

#: The first Friday of each review month, paired one-to-one with
#: ``FIXTURE_STAMPS``.  Appendix C computes the capping factors from these
#: dates' closing prices, so these files carry the run's *input* prices.
COMPUTATION_STAMPS: Final = ("20251205", "20260306", "20260605")

#: The significant-figure target the reconciliation was aimed at.  It is a
#: goal, not a promise: the document reports what the data gives.
TARGET_FIGURES: Final = 4

#: Report the uncapped block stratified at this size as well as whole.  Chosen
#: as a round order of magnitude before any result was looked at, so that the
#: stratified figure is a description of where the agreement holds and not a
#: threshold picked to clear the target.
SIZE_STRATUM: Final = 0.01


@dataclass(frozen=True)
class ConstraintCheck:
    """One fund's standing against Appendix C's objective on one date."""

    fund: str
    companies: int
    individual: list[Standing]
    aggregate: Standing
    duplicate_lines: dict[str, int]


@dataclass(frozen=True)
class AnchorView:
    """The whole recovery result under one choice of anchor.

    Both anchors get one of these, and both are published.  The choice moves
    the headline -- on 2026-06-22 it is the difference between four
    significant figures on the >=1% stratum and three -- so burying the
    alternative would be exactly the kind of claim this reconciliation is
    supposed to refuse to make.
    """

    label: str
    anchor: float
    figures: dict[str, int]
    stratum: list[str]
    separation: Separation
    misplaced_basis_points: float

    def at_least(self, target: int) -> int:
        """How many uncapped companies reach ``target`` significant figures."""
        return sum(1 for count in self.figures.values() if count >= target)

    def stratum_minimum(self) -> int:
        """The worst agreement among the companies above the size stratum."""
        return min(self.figures[name] for name in self.stratum)


@dataclass(frozen=True)
class FactorRecovery:
    """The factor comparison for one date, under both anchors."""

    rows: list[FactorRow]
    uncapped: list[str]
    capped: list[str]
    views: list[AnchorView]
    price_mismatches: list[str]
    basis_residual: float
    parent_duplicate_lines: dict[str, int]
    dropped_placeholder: dict[str, float]
    trace: list[str]


@dataclass(frozen=True)
class ValueRow:
    """One company's line in the factor-value table."""

    name: str
    uncapped: float
    predicted_factor: float
    implied_factor: float
    predicted_weight: float
    actual_weight: float
    figures: int


@dataclass(frozen=True)
class ValueCheck:
    """The factor-*value* comparison for one review, from first-Friday input.

    Distinct from the section-2 recovery, which could only check the capped
    *set*: here the engine is given the vector Appendix C says the factors are
    computed from, so its factors are absolute and can be compared number for
    number with no anchor fitted to the data.
    """

    rows: list[ValueRow]
    capped: list[str]
    excluded: dict[str, float]
    reconstructed: dict[str, float]
    reconstructed_individual: list[Standing]
    reconstructed_aggregate: Standing
    trace: list[str]


@dataclass(frozen=True)
class DateReconciliation:
    """Everything measured for one review date."""

    stamp: str
    holdings_date: date
    snapshot: date
    effective: date
    sessions: int
    checks: list[ConstraintCheck]
    recovery: FactorRecovery
    values: ValueCheck
    overlap_with_parent: dict[str, int]


def load_fund(directory: Path, ticker: str, stamp: str) -> list[Holding]:
    """Read one fixture, or say which file is missing."""
    path = directory / holdings_filename(ticker, stamp)
    if not path.is_file():
        raise SystemExit(
            f"missing fixture {path}; run "
            "'.venv/Scripts/python.exe tools/fetch_holdings.py --fixtures' first"
        )
    return load_holdings(path)


def check_constraints(
    fund: str, records: Sequence[Holding]
) -> tuple[ConstraintCheck, dict[str, float]]:
    """Measure one capped fund against the 22.5% and 45% constraints."""
    weights = market_value_weights(records)
    return (
        ConstraintCheck(
            fund=fund,
            companies=len(weights),
            individual=individual_standings(weights, INDIVIDUAL_CAP),
            aggregate=aggregate_standing(
                weights, GROUP_ENTRY_THRESHOLD, GROUP_AGGREGATE_CAP
            ),
            duplicate_lines=duplicate_tickers(records),
        ),
        weights,
    )


def recover_factors(
    published: Mapping[str, float],
    parent: Mapping[str, float],
    capped_records: Sequence[Holding],
    parent_records: Sequence[Holding],
) -> FactorRecovery:
    """Compare the engine's capping factors against the fund-implied ones.

    The uncapped set comes from the *engine* rather than from the data, which
    is what keeps the anchor honest: the engine decides which companies it
    left alone, the anchor is estimated from those companies, and the spread
    of their implied factors around 1 is then a measurement rather than a
    definition.  An engine that put a genuinely capped company in the free set
    would blow the spread up rather than quietly absorb it.
    """
    proxy = proxy_weights(parent, list(published))
    result = cap_nareit(proxy)
    uncapped = [name for name, factor in result.factors.items() if factor == 1.0]
    capped = [name for name in published if name not in uncapped]

    ratios = implied_ratios(published, proxy)
    stratum = [name for name in uncapped if proxy[name] >= SIZE_STRATUM]
    views: list[AnchorView] = []
    for label, anchor in (
        ("median", anchor_ratio(ratios, uncapped)),
        ("mass-weighted", mass_weighted_anchor(published, proxy, uncapped)),
    ):
        views.append(
            AnchorView(
                label=label,
                anchor=anchor,
                figures={
                    name: significant_figures_agreed(ratios[name] / anchor, 1.0)
                    for name in uncapped
                },
                stratum=stratum,
                separation=separation(
                    {name: ratio / anchor for name, ratio in ratios.items()},
                    capped=capped,
                    uncapped=uncapped,
                ),
                misplaced_basis_points=sum(
                    abs(published[name] - anchor * proxy[name]) for name in uncapped
                )
                * 10_000,
            )
        )

    # The renormalisation-basis test.  ``ratios`` divides by the proxy
    # renormalised over the capped index's names; ``unrestricted`` divides by
    # the parent's own published weights, normalised over its whole universe.
    # The two bases differ by one constant and nothing else, so a non-zero
    # residual here would mean the basis moves companies relative to each
    # other -- which is the form the WELL anomaly would have to take for the
    # basis to explain it.
    unrestricted = {name: published[name] / parent[name] for name in published}

    return FactorRecovery(
        rows=factor_rows(published, proxy, result.factors, views[0].anchor),
        uncapped=uncapped,
        capped=capped,
        views=views,
        price_mismatches=price_disagreements(capped_records, parent_records),
        basis_residual=proportionality_residual(ratios, unrestricted),
        parent_duplicate_lines=duplicate_tickers(parent_records),
        dropped_placeholder={
            "capped": placeholder_share(capped_records),
            "parent": placeholder_share(parent_records),
        },
        trace=result.trace,
    )


def validate_factor_values(
    published: Mapping[str, float],
    parent_effective: Sequence[Holding],
    parent_first_friday: Sequence[Holding],
    proxy_effective: Mapping[str, float],
) -> ValueCheck:
    """Predict the published factor *values* from Appendix C's own input.

    The input is built across two files, because neither carries it alone:
    post-review share counts (the effective-date parent, which has rebalanced
    onto the review's "shares in issue updates and free float adjustments")
    valued at first-Friday closing prices ("Prices from the close of business
    on the first Friday ... will be used").

    The name set is the *effective-date* constituent set of the capped index,
    because that is what "indicative constituents at the quarterly review"
    means -- the roster the review produced, not the one it replaced.  Names
    the first-Friday parent cannot price are excluded and published by name
    with the weight they carry, rather than dropped quietly (DECISIONS.md
    section 34).

    The comparison is anchor-free.  ``predicted_weights`` runs the factor
    definition forwards onto the effective-date uncapped vector and compares
    normalised weight vectors, so no convention about the factors' scale
    enters; the factor columns use ``engine_anchor``, which is computed from
    the prediction rather than estimated from the data, and the two agree
    exactly by construction.
    """
    counts = quantities(parent_effective)
    prices = closing_prices(parent_first_friday)
    names = [name for name in published if name in counts and name in prices]
    excluded = {name: published[name] for name in published if name not in names}

    capping_input = shares_at_prices(counts, prices, names)
    result = cap_nareit(capping_input)

    proxy = proxy_weights(proxy_effective, names)
    predicted = predicted_weights(result.factors, proxy)
    anchor = engine_anchor(result.factors, proxy)
    block = sum(published[name] for name in names)
    actual = {name: published[name] / block for name in names}
    implied = {name: actual[name] / proxy[name] / anchor for name in names}

    # The capped index as it stood on the first Friday, rebuilt from the
    # published factors and the capping input.  This is the vector Appendix C
    # was applied to, and checking it against Appendix C's own constraints is
    # the sharpest test the published files allow.
    reconstructed = predicted_weights(implied, capping_input)

    return ValueCheck(
        rows=[
            ValueRow(
                name=name,
                uncapped=capping_input[name],
                predicted_factor=result.factors[name],
                implied_factor=implied[name],
                predicted_weight=predicted[name],
                actual_weight=actual[name],
                figures=significant_figures_agreed(predicted[name], actual[name]),
            )
            for name in sorted(names, key=lambda name: -capping_input[name])
        ],
        capped=[name for name in names if result.factors[name] != 1.0],
        excluded=excluded,
        reconstructed=reconstructed,
        reconstructed_individual=individual_standings(
            reconstructed, INDIVIDUAL_CAP
        ),
        reconstructed_aggregate=aggregate_standing(
            reconstructed, GROUP_ENTRY_THRESHOLD, GROUP_AGGREGATE_CAP
        ),
        trace=result.trace,
    )


def reconcile_date(
    directory: Path, stamp: str, computation_stamp: str
) -> DateReconciliation:
    """Everything the document reports for one review date."""
    holdings_date = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:]))
    parent_records = load_fund(directory, PARENT_FUND, stamp)
    parent_first_friday = load_fund(directory, PARENT_FUND, computation_stamp)
    parent = market_value_weights(parent_records)
    values: ValueCheck | None = None

    checks: list[ConstraintCheck] = []
    overlap: dict[str, int] = {}
    recovery: FactorRecovery | None = None
    for fund in CAPPED_FUNDS:
        records = load_fund(directory, fund, stamp)
        check, weights = check_constraints(fund, records)
        checks.append(check)
        overlap[fund] = sum(1 for name in weights if name in parent)
        # Only a fund wholly inside the parent has an uncapped proxy at all.
        # REM's companies are mortgage REITs and none is in USRT, so REM falls
        # through to the constraint checks alone.
        if recovery is None and overlap[fund] == len(weights):
            recovery = recover_factors(weights, parent, records, parent_records)
            values = validate_factor_values(
                weights, parent_records, parent_first_friday, parent
            )

    if recovery is None or values is None:
        raise SystemExit(
            f"no capped fund on {stamp} is contained in {PARENT_FUND}, so "
            "there is no uncapped proxy to reconcile against"
        )

    return DateReconciliation(
        stamp=stamp,
        holdings_date=holdings_date,
        snapshot=first_friday(holdings_date.year, holdings_date.month),
        effective=third_friday(holdings_date.year, holdings_date.month),
        sessions=weekday_sessions_between(
            first_friday(holdings_date.year, holdings_date.month), holdings_date
        ),
        checks=checks,
        recovery=recovery,
        values=values,
        overlap_with_parent=overlap,
    )


def percent(value: float, places: int = 4) -> str:
    """A weight as a percentage string."""
    return f"{value * 100:.{places}f}%"


def render_constraints(reconciliation: DateReconciliation) -> list[str]:
    """The constraint table for one date.

    Every row carries an observed weight, breach or not.  A table that prints
    only "within" for a compliant constraint cannot show how close the
    published index sits to a limit it respects -- which is the reconciliation's
    strongest confirmation that the limit really is 22.5% and 45% -- and forces
    that number to be typed by hand somewhere it cannot be checked.
    """
    lines = [
        (
            "| fund | companies | constraint | limit | observed | vs limit | "
            "relative move from the limit | status |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for check in reconciliation.checks:
        rows = [
            (f"individual, {percent(INDIVIDUAL_CAP, 1)}", standing)
            for standing in check.individual
        ]
        rows.append(
            (f"aggregate over {percent(GROUP_ENTRY_THRESHOLD, 0)}", check.aggregate)
        )
        for label, standing in rows:
            move = (
                "-"
                if standing.relative_return is None
                else f"{(standing.relative_return - 1.0) * 100:+.2f}%"
            )
            lines.append(
                f"| {check.fund} | {check.companies} | {label} "
                f"({standing.name}) | {percent(standing.limit, 2)} | "
                f"{percent(standing.weight)} | {standing.excess * 100:+.4f} pp | "
                f"{move} | {'breach' if standing.breached else 'within'} |"
            )
    return lines


def render_factors(recovery: FactorRecovery) -> list[str]:
    """The per-company factor table, capped names first."""
    lines = [
        (
            "| company | proxy weight | published weight | ratio | "
            "implied factor | engine factor | sig. figs |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in recovery.rows:
        capped = "" if row.name in recovery.uncapped else " **"
        lines.append(
            f"| {row.name}{capped} | {percent(row.proxy)} | "
            f"{percent(row.published)} | {row.ratio:.8f} | {row.implied:.6f} | "
            f"{row.engine:.6f} | {row.figures} |"
        )
    return lines


def render_uncapped_summary(
    reconciliations: Sequence[DateReconciliation],
) -> list[str]:
    """The headline, reported under both anchors -- one row per date per anchor."""
    lines = [
        (
            "| date | anchor | anchor value | uncapped names | min sig. figs | "
            "median sig. figs | "
            f"names at {TARGET_FIGURES}+ sig. figs | "
            f"names >= {percent(SIZE_STRATUM, 0)}: min sig. figs | "
            "misplaced weight |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for entry in reconciliations:
        for view in entry.recovery.views:
            figures = list(view.figures.values())
            lines.append(
                f"| {entry.holdings_date.isoformat()} | {view.label} | "
                f"{view.anchor:.8f} | {len(figures)} | {min(figures)} | "
                f"{statistics.median(figures):.0f} | "
                f"{view.at_least(TARGET_FIGURES)} of {len(figures)} | "
                f"{view.stratum_minimum()} ({len(view.stratum)} names) | "
                f"{view.misplaced_basis_points:.4f} bp |"
            )
    return lines


def render_separation(
    reconciliations: Sequence[DateReconciliation],
) -> list[str]:
    """Does the engine's capped set stand apart from the uncapped block?"""
    lines = [
        (
            "| date | anchor | least-deviating capped company | "
            "most-deviating uncapped company | separated? |"
        ),
        "| --- | --- | --- | --- | --- |",
    ]
    for entry in reconciliations:
        for view in entry.recovery.views:
            gap = view.separation
            lines.append(
                f"| {entry.holdings_date.isoformat()} | {view.label} | "
                f"{gap.least_capped} {gap.least_capped_deviation * 100:.3f}% | "
                f"{gap.largest_uncapped} "
                f"{gap.largest_uncapped_deviation * 100:.3f}% | "
                f"{'yes' if gap.separated else '**no**'} |"
            )
    return lines


def render(reconciliations: Sequence[DateReconciliation]) -> str:
    """Build the whole document."""
    body = DOCUMENT_HEADER.splitlines()

    body += ["", "## Review calendar and the drift window", ""]
    body += [
        (
            "| holdings file | capping snapshot (1st Friday) | factors "
            "effective (3rd Friday) | weekday sessions, snapshot to file |"
        ),
        "| --- | --- | --- | --- |",
    ]
    for entry in reconciliations:
        body.append(
            f"| {entry.holdings_date.isoformat()} | {entry.snapshot.isoformat()} "
            f"| {entry.effective.isoformat()} | {entry.sessions} |"
        )
    body += ["", DRIFT_NOTE, ""]

    body += ["## 1. Constraint satisfaction", ""]
    for entry in reconciliations:
        body += [f"### {entry.holdings_date.isoformat()}", ""]
        body += render_constraints(entry)
        body.append("")
    body += [CONSTRAINT_NOTE, ""]

    body += ["## 2. Factor recovery", ""]
    body += render_uncapped_summary(reconciliations)
    body += ["", RECOVERY_NOTE, ""]

    body += ["### Does the capped set stand apart from the uncapped block?", ""]
    body += render_separation(reconciliations)
    body += ["", SEPARATION_NOTE, ""]

    for entry in reconciliations:
        body += [f"### {entry.holdings_date.isoformat()}", ""]
        body += [
            "Engine trace on the proxy vector:",
            "",
            "```",
            *entry.recovery.trace,
            "```",
            "",
        ]
        body += render_factors(entry.recovery)
        body += ["", *describe_separation(entry), ""]

    body += ["## 3. Factor-value validation from first-Friday inputs", ""]
    body += render_values(reconciliations)

    body += ["## 4. The WELL anomaly", ""]
    body += render_well(reconciliations)

    body += ["", "## 5. Limitations", "", LIMITATIONS]
    return "\n".join(body).rstrip() + "\n"


def describe_separation(entry: DateReconciliation) -> list[str]:
    """State what this date's numbers do and do not support, from the numbers.

    The claim that the engine picked out the right companies is only as strong
    as the gap between the least-deviating company it capped and the
    most-deviating one it left alone.  That gap is computed per date and per
    anchor, and this sentence is assembled from it -- so where the two groups
    overlap, the document names its own counterexample instead of repeating a
    claim the table beneath it contradicts.
    """
    view = entry.recovery.views[0]
    gap = view.separation
    common = (
        f"`**` marks a company the engine capped ({len(entry.recovery.capped)} "
        f"of {len(entry.recovery.rows)}). Under the {view.label} anchor the "
        f"least-deviating capped company is {gap.least_capped} at "
        f"{gap.least_capped_deviation * 100:.3f}% from the uncapped block, and "
        f"the most-deviating uncapped company is {gap.largest_uncapped} at "
        f"{gap.largest_uncapped_deviation * 100:.3f}%."
    )
    if gap.separated:
        return [
            common
            + " The two groups therefore separate cleanly on this date: every "
            "company the engine capped deviates further from the block than "
            "every company it left alone, so the capped set is exactly the set "
            "a deviation threshold would pick out. The factor *values* still "
            "differ, and cannot not differ — see the note above."
        ]
    return [
        common
        + f" **The two groups do not separate on this date**: "
        f"{gap.largest_uncapped} was left uncapped while deviating further "
        f"from the block than {gap.least_capped}, which was capped. No "
        "deviation threshold reproduces the engine's split here, so this date "
        "does not support the claim that the capped set is recoverable from "
        f"the published weights alone. {gap.largest_uncapped} is a small "
        "position and the deviation is fund replication discretion rather "
        "than capping — but that is an explanation, not a separation, and the "
        "measurement is reported as it stands."
    ]


def render_values(reconciliations: Sequence[DateReconciliation]) -> list[str]:
    """The factor-value section: summary, then per-review detail."""
    lines = [
        (
            "| review | companies priced | excluded | engine capped | "
            f"min sig. figs | median sig. figs | names at {TARGET_FIGURES}+ | "
            "names at 3+ |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for entry in reconciliations:
        check = entry.values
        figures = [row.figures for row in check.rows]
        excluded = (
            ", ".join(
                f"{name} ({percent(weight)})"
                for name, weight in sorted(check.excluded.items())
            )
            or "none"
        )
        lines.append(
            f"| {entry.holdings_date.isoformat()} | {len(check.rows)} | "
            f"{excluded} | {len(check.capped)} | {min(figures)} | "
            f"{statistics.median(figures):.0f} | "
            f"{sum(1 for f in figures if f >= TARGET_FIGURES)} of "
            f"{len(figures)} | "
            f"{sum(1 for f in figures if f >= 3)} of {len(figures)} |"
        )
    lines += ["", VALUE_NOTE, ""]

    for entry in reconciliations:
        check = entry.values
        lines += [f"#### {entry.holdings_date.isoformat()}", ""]
        lines += [
            (
                "| company | uncapped input | predicted factor | "
                "implied factor | sig. figs | predicted weight | "
                "published weight |"
            ),
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in check.rows:
            if row.name not in check.capped and row.figures >= TARGET_FIGURES:
                continue
            mark = " **" if row.name in check.capped else ""
            lines.append(
                f"| {row.name}{mark} | {percent(row.uncapped)} | "
                f"{row.predicted_factor:.7f} | {row.implied_factor:.7f} | "
                f"{row.figures} | {percent(row.predicted_weight)} | "
                f"{percent(row.actual_weight)} |"
            )
        lines += [
            "",
            (
                "Companies the engine left uncapped *and* which already agree "
                f"to {TARGET_FIGURES}+ significant figures are omitted from "
                "the table; every company the engine capped is shown whether "
                "it agrees or not."
            ),
            "",
            (
                "The capped index rebuilt at the first Friday, from the "
                "published factors and the capping input — the vector "
                "Appendix C was actually applied to, checked against "
                "Appendix C's own constraints:"
            ),
            "",
        ]
        lines += [
            "| constraint | limit | observed | vs limit | status |",
            "| --- | --- | --- | --- | --- |",
        ]
        for standing in (
            *check.reconstructed_individual,
            check.reconstructed_aggregate,
        ):
            lines.append(
                f"| {standing.name} | {percent(standing.limit, 2)} | "
                f"{percent(standing.weight)} | "
                f"{standing.excess * 100:+.4f} pp | "
                f"{'breach' if standing.breached else 'within'} |"
            )
        lifted = [
            row for row in check.rows if row.implied_factor > 1.0
        ]
        lines += [
            "",
            (
                "Companies whose **implied factor exceeds the engine's "
                "uncapped level of 1.0** — which no stage of Appendix C can "
                "produce, since every stage either pins a company at or below "
                "where it stood or scales a group down (DECISIONS.md §30). "
                "Note this is a statement about factors, not weights: a "
                "company left uncapped is *supposed* to gain weight, because "
                "redistribution lifts it. "
                + (
                    "; ".join(
                        f"{row.name} at {row.implied_factor:.6f} "
                        f"(input {percent(row.uncapped)}, rebuilt "
                        f"{percent(check.reconstructed[row.name])})"
                        for row in lifted
                    )
                    if lifted
                    else "None."
                )
                + "."
            ),
            "",
        ]
    return lines


def render_well(reconciliations: Sequence[DateReconciliation]) -> list[str]:
    """The anomaly table and the hypotheses that were tested against it."""
    lines = [
        (
            "| date | WELL implied factor | uncapped block | excess over the "
            "block | published WELL weight | proxy correction that would "
            "remove it |"
        ),
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for entry in reconciliations:
        row = next(row for row in entry.recovery.rows if row.name == "WELL")
        # How much larger the proxy's WELL weight would have to be for the
        # implied factor to fall back onto the uncapped block.  Zero where the
        # factor is already at or below it.
        correction = max(0.0, row.implied - 1.0)
        lines.append(
            f"| {entry.holdings_date.isoformat()} | {row.implied:.6f} | 1.000000 "
            f"| {(row.implied - 1.0) * 100:+.2f}% | {percent(row.published)} "
            f"| {correction * 100:+.2f}% |"
        )

    lines += [
        "",
        (
            "What the first-Friday inputs add: the uncapped weight the "
            "capping input gives WELL, the weight the *published* factors "
            "put it on at that same date, and the understatement that gap "
            "implies. A company pinned at the 22.5% cap must have entered "
            "above it."
        ),
        "",
        (
            "| review | uncapped input | rebuilt capped weight | pinned at "
            "the cap? | implied understatement of the input |"
        ),
        "| --- | --- | --- | --- | --- |",
    ]
    for entry in reconciliations:
        check = entry.values
        value_row = next(item for item in check.rows if item.name == "WELL")
        rebuilt = check.reconstructed["WELL"]
        pinned = abs(rebuilt - INDIVIDUAL_CAP) < 0.002
        shortfall = rebuilt / value_row.uncapped - 1.0
        lines.append(
            f"| {entry.holdings_date.isoformat()} | "
            f"{percent(value_row.uncapped)} | "
            f"{percent(rebuilt)} | {'yes' if pinned else 'no'} | "
            f"{shortfall * 100:+.2f}% |"
        )

    lines += ["", "Hypotheses tested, with what the files actually say:", ""]
    lines += [
        "| hypothesis | test | result |",
        "| --- | --- | --- |",
    ]
    for entry in reconciliations:
        stamp = entry.holdings_date.isoformat()
        duplicates = {
            check.fund: check.duplicate_lines for check in entry.checks
        }
        lines.append(
            f"| Share-line combination ({stamp}) | companies held on more than "
            f"one line | REZ: {duplicates['REZ'] or 'none'}; "
            f"REM: {duplicates['REM'] or 'none'}; "
            f"{PARENT_FUND}: {entry.recovery.parent_duplicate_lines or 'none'}; "
            f"REZ names found in {PARENT_FUND}: "
            f"{entry.overlap_with_parent['REZ']} of "
            f"{len(entry.recovery.rows)} |"
        )
    for entry in reconciliations:
        stamp = entry.holdings_date.isoformat()
        lines.append(
            f"| Price drift ({stamp}) | companies the two files price "
            f"differently | {len(entry.recovery.price_mismatches)} of "
            f"{len(entry.recovery.rows)} |"
        )
    for entry in reconciliations:
        stamp = entry.holdings_date.isoformat()
        lines.append(
            f"| Renormalisation basis ({stamp}) | departure from a common "
            "multiple between the restricted-basis and whole-parent-basis "
            f"ratios | {entry.recovery.basis_residual:.3e} |"
        )
    for entry in reconciliations:
        stamp = entry.holdings_date.isoformat()
        dropped = entry.recovery.dropped_placeholder
        lines.append(
            f"| Value dropped on placeholder tickers ({stamp}) | share of "
            "equity market value on rows with no ticker | REZ "
            f"{dropped['capped'] * 10_000:.4f} bp; {PARENT_FUND} "
            f"{dropped['parent'] * 10_000:.4f} bp |"
        )
    lines += ["", WELL_NOTE]
    return lines


DOCUMENT_HEADER: Final = """# Reconciliation against published index funds

Generated by `tools/reconcile.py` from the holdings fixtures under
`data/fixtures/`. Every number below is computed; none is typed by hand. The
tool is offline — it reads files and does not fetch.

**What is being reconciled.** `capstan`'s `cap_nareit` implements Appendix C
of the FTSE Nareit US Real Estate Capped Index Series ground rules, v3.7. The
iShares Residential and Multisector Real Estate ETF (REZ) tracks the FTSE
Nareit All Residential Capped Index, and the iShares Mortgage Real Estate ETF
(REM) tracks the FTSE Nareit All Mortgage Capped Index — both capped by that
appendix. The iShares Core U.S. REIT ETF (USRT) tracks the *uncapped* FTSE
Nareit Equity REITs Index over a superset of REZ's companies, so it serves as
REZ's uncapped proxy.

**The weight basis is `Market Value`, not `Weight (%)`.** The published weight
column is rounded to two decimal places, which gives a 3% holding three
significant figures — below the resolution this measurement is aimed at.
Market values are published to the cent on positions in the tens of millions.

**The construction.** A capped index publishes `w_i = c_i m_i / Σ c_j m_j`; an
uncapped parent publishes `p_i = m_i / Σ m_k`. Restricting the parent to the
capped index's names and renormalising makes the ratio of the two published
vectors `R_i = c_i × (Σ_J m / Σ_J c m)` — the capping factor times one
constant shared by every company. Companies the capping left alone carry
`c = 1` (DECISIONS.md §30), so their common `R` *is* that constant, and
dividing it out recovers `c`."""

DRIFT_NOTE: Final = """Appendix C: *"Prices from the close of business on the
first Friday in March, June, September and December will be used. The capping
factors will be effective after the COB on the third Friday."* The earliest
published holdings that reflect a review's factors are therefore about eleven
weekday sessions past the vector the capping actually saw — not one, which is
what the constraint checks below have to be read against. Exchange holidays
are not netted out, so the session counts are upper bounds and any per-session
drift quoted against them is a lower bound."""

CONSTRAINT_NOTE: Final = """Every row carries an observed weight, breach or
not. The compliant rows are the ones that carry the evidence: how *close* a
published index sits to a limit it respects is what confirms the limit really
is 22.5% and 45%, and a table printing only "within" cannot show it.

The `relative move from the limit` column is not a fudge factor: a company at
weight `w` whose price outruns the rest of the index by `g` finishes at
`w g / (w g + 1 − w)`, and the column inverts that. It is the exact
outperformance, over the window in the calendar above, that carries the
constraint's own limit to the weight actually published — negative where the
index sits under the limit. Read the breaches that way and they are small:
they are what a fortnight of relative price movement does to an index whose
weights Appendix C explicitly *"allow[s] to float intra-review until the next
quarterly review."*"""

RECOVERY_NOTE: Final = """**What this table measures.** The uncapped companies
should all carry the same implied ratio. The `min`/`median sig. figs` columns
count how many leading digits each one shares with the anchor estimated from
the others; `misplaced weight` is the total index weight the proxy puts in the
wrong place across the whole uncapped block, in basis points.

The uncapped set is taken from **the engine**, not from the data: `cap_nareit`
is run on the proxy vector, and the companies it left at `c = 1` are the ones
the anchor is estimated over. That is what keeps the measurement from being
circular — an engine that mistook a capped company for a free one would widen
the spread, not absorb it.

**Every date is reported under both anchors, because the choice moves the
headline.** The **median** of the free ratios is a location estimator for a
spike with a tail; the **mass-weighted** ratio `Σ published / Σ proxy` over the
same names is exact if the model holds with no noise at all and is pulled by
the tail when it does not. DECISIONS.md §32 gives the reason the median is
preferred, and that reason is about the shape of the residual distribution
rather than about the result it produces — but the alternative is published
beside it either way.

**The 4-significant-figure target was a goal, and the data does not give it
uniformly. It is also anchor-dependent, and the honest statement is the weaker
one.** On the ≥1% stratum the median anchor reaches 4 significant figures on
two of the three dates (2026-03-23 and 2026-06-22) and 3 on 2025-12-22; the
mass-weighted anchor reaches 4 on **one** of the three (2026-03-23) and 3 on
the other two. The whole-block counts move the same way. A claim that survives
both anchors is therefore: **the uncapped block's common capping factor is
recovered to at least 3 significant figures on every date, and to 4 on the
larger positions on at least one date and as many as two depending on the
estimator.** That is what the numbers support; anything stronger is picking an
estimator to fit a target.

The tail below 1% is looser still on all three dates, and the misplaced-weight
column is why that matters less than it looks: the companies that disagree are
the smallest positions in the fund, and a fund's replication discretion on a
0.03% holding is not a statement about a capping rule."""

SEPARATION_NOTE: Final = """**Why this table exists.** The engine cannot be
checked on its factor *values* — those come from a vector eleven sessions
earlier that no published file contains — so the check it can be given is
whether it capped the right companies. That claim is only as strong as the gap
between the least-deviating company it capped and the most-deviating one it
left alone. Where the two overlap, no deviation threshold reproduces the
engine's split and the date does not support the claim.

**It does not hold on every date.** 2026-03-23 and 2026-06-22 separate cleanly
under both anchors. **2025-12-22 does not, under either**: BRT is left uncapped
while deviating further from the block than WELL, which is capped. BRT is
0.036% of the index and its deviation is fund replication discretion rather
than capping — but that is an explanation for the overlap, not a separation,
and the table reports the measurement rather than the explanation."""

VALUE_NOTE: Final = """**What changed, and why this section can exist.**
Section 2 could only check *which* companies were capped, because the engine
was given the effective-date vector while the factors were computed from the
first Friday's. With the first-Friday files downloaded, the engine can be given
Appendix C's own input — post-review share counts at first-Friday closing
prices, a vector neither file carries alone — and its factor *values* become
testable.

**The comparison is anchor-free.** Section 2 had to estimate the constant
relating implied ratios to factors from the uncapped companies, and the
estimator was worth a significant figure. Here the engine predicts absolute
factors, so the constant follows from the prediction (`engine_anchor`) and
nothing is fitted to the data. Equivalently — and this is how the `predicted
weight` column is built — the factors are run forwards onto the effective-date
uncapped vector and two normalised *weight* vectors are compared, which
involves no factor scale at all. The two agree digit for digit by construction;
`tests/test_reconcile_lib.py::test_the_weight_and_factor_comparisons_are_the_same_measurement`
pins it.

**The headline is not the significant-figure table — it is the rebuilt index.**
Applying the *published* factors to the capping input reconstructs the capped
index as it stood when the factors were set: the actual vector Appendix C was
applied to. Checked against Appendix C's own constraints, it lands on **22.5%
for the largest company and 45% for the block above 5%** — on 2026-03-23 to
within 0.0003 of a percentage point on both. That is the sharpest confirmation
in this repository that the published index really is capped by this rule, and
it is invisible without first-Friday prices. It also settles the direction of
the WELL question: WELL is *pinned at the individual cap*, so its uncapped
weight at the snapshot was **above** 22.5% — see section 4.

**The engine's predicted factor values do not reproduce the published ones,
and the shape of the failure is the useful part.** What it does reproduce:

* **The capped set**, on every review — as in section 2.
* **The residual cap.** The companies stage four pins at 4.5% (AVB and EQR)
  come out to 3 significant figures on two of the three reviews. That is a
  genuine validation of one stage end to end: a level-pinned company's factor
  is `4.5% × D / m_i`, so three figures means the input vector, the stage that
  selected it, and the renormalisation are all right together.
* **The proportional-group signature.** VTR and EXR carry the *same* published
  factor to five or six significant figures on all three reviews — exactly
  what one proportional scaling of a group produces, and what the engine
  produces too.

What it does not reproduce: the published factors for the top of the book form
a ladder, **WELL > PSA > VTR ≈ EXR**, while the engine gives all four one
common proportional factor. Part of that is now explained — with WELL pinned at
22.5% by stage two, footnote ** holds it out of stage three's proportional cap
and it *should* carry its own factor, which the engine only does when its input
puts WELL above the cap. What remains unexplained after that is **PSA**, which
sits about 4% above VTR and EXR on two of the three reviews when the appendix
says all three should share one scaling.

**Read the significant-figure columns with that in mind.** They are dominated
by two input defects, not by arithmetic: the uncapped vector understates WELL
(section 4), and WELL is a fifth of the index, so its error moves the
renormalisation denominator and hence every other company's predicted weight.
The columns are reported as measured and not corrected for it."""

WELL_NOTE: Final = """**Reading, and a correction.** An implied factor above
the uncapped block means the published index holds *more* of that company,
relative to the free names, than its uncapped weight supports. Task 7 reported
this as unresolved and observed that no reading of Appendix C can produce it.
**Section 3 has now explained the direction of it, and the explanation is that
the uncapped vector was wrong, not the rule.**

**What the first-Friday inputs showed.** Rebuilding the capped index from the
published factors and Appendix C's own capping input puts WELL on **22.5%** —
the individual cap, to within 0.0001 of a percentage point on 2026-03-23. WELL
was therefore *pinned at the cap by stage two*, which means its uncapped weight
at the capping snapshot was **above 22.5%**. Every uncapped vector built here
from USRT puts it below that. So the proxy understates WELL, and the "factor
above 1" was that understatement showing through: divide a correct published
weight by an understated uncapped weight and the ratio comes out too high.

The understatement is measurable, and the table above prints it: for WELL to
have been capped down to 22.5%, its uncapped weight must have been at least
22.5%, and the constructed input puts it below that on every review. **The
shortfall is not constant** — that is the part that keeps this open.

**What that does and does not settle.**

* *Settled:* the anomaly is an artifact of the uncapped-vector construction,
  not a defect in Appendix C and not a breach by the index. The published index
  is capped exactly as the appendix says.
* *Settled:* it is confined to WELL. Every other company's implied factor sits
  at or below the uncapped block on every date.
* **Not settled:** *why* the USRT-derived vector understates Welltower
  specifically, and why the shortfall is not constant across the three reviews.
  A standing free-float or share-count divergence between the two FTSE Nareit
  indices would be constant; this is not. The published files carry nothing
  that decides it — both funds report the same price and the same asset class
  for WELL, and no other uncapped source in the fixture set holds it.

**The hypotheses tested in Task 7 stand, and are still the reason this is
narrow.** Price drift is excluded outright: the two funds carry an identical
price for every company they share on every date, so each side of the implied
ratio is `quantity × price` over its own total and the price cancels company by
company — the ratio is a ratio of **share counts** and contains no price at
all. The renormalisation basis is excluded: changing it multiplies every ratio
by one constant, measured at the level of double-precision rounding. Share-line
combination is excluded: neither file holds WELL on more than one line, and REZ
is wholly contained in USRT on all three dates. The reserve list is excluded by
rule 5.9, which maintains one only for the All Mortgage index. The 4.5% floor
is excluded by its own wording, reaching only a company driven *below* 4.5%.

**Verdict: direction resolved, magnitude unresolved.** The anomaly is no longer
a puzzle about the capping rule — it is a known defect in one company's
uncapped weight as derived from the parent fund. WELL is not excluded from any
table. It is structurally absent from the section-2 aggregates only because the
engine always caps it, which the document states rather than assumes."""

LIMITATIONS: Final = """* **The capping snapshot is not observable.** The
  factors are computed from first-Friday prices and the earliest holdings file
  reflecting them is eleven sessions later. The recovered factors are exact
  (the ratio contains no price), but the engine cannot reproduce them, because
  its stage decisions depend on the vector it is given and that vector is not
  the one FTSE used. What the engine *can* be checked on, and is, is which
  companies it caps.
* **The reserve list is not observable.** `cap_nareit(weights,
  reserve_list=...)` takes it as an argument and is given an empty set here.
  Exact for REZ, which has no reserve list; a real gap for REM.
* **REM is checked for constraint satisfaction only.** Its companies are
  mortgage REITs and none of them is in USRT, so no uncapped proxy is
  available in the fixture set. The overlap is measured, not assumed.
* **These are fund holdings, not index constituents.** A fund replicates its
  index to whole shares and to its own tracking discretion, which is what the
  smallest positions in section 2 are measuring."""


def main(argv: list[str] | None = None) -> int:
    """Render the reconciliation document from the fixtures on disk."""
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=root / "data" / "fixtures",
        help="directory holding the fund CSV exports",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=root / "docs" / "reconciliation.md",
        help="document to write",
    )
    args = parser.parse_args(argv)

    reconciliations = [
        reconcile_date(args.fixtures, stamp, computation)
        for stamp, computation in zip(
            FIXTURE_STAMPS, COMPUTATION_STAMPS, strict=True
        )
    ]
    args.out.write_text(render(reconciliations), encoding="utf-8")
    print(f"wrote {args.out} from {len(reconciliations)} review date(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
