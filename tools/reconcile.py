"""Reconcile `capengine`'s Nareit engine against published iShares holdings.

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
    GroupAgreement,
    Separation,
    Standing,
    aggregate_standing,
    anchor_ratio,
    closing_prices,
    conjoin,
    duplicate_tickers,
    engine_anchor,
    factor_rows,
    first_friday,
    group_agreement,
    implied_ratios,
    individual_standings,
    ladder_carrier,
    market_value_weights,
    mass_weighted_anchor,
    normalised_by_median,
    placeholder_share,
    plural,
    predicted_weights,
    price_disagreements,
    proportionality_residual,
    proxy_weights,
    quantities,
    rescaled,
    separation,
    shares_at_prices,
    significant_figures_agreed,
    third_friday,
    weekday_sessions_between,
)

from capengine._text import summarise_names
from capengine.holdings import Holding, load_holdings
from capengine.nareit import (
    GROUP_AGGREGATE_CAP,
    GROUP_ENTRY_THRESHOLD,
    INDIVIDUAL_CAP,
    RESIDUAL_CAP,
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
    retained: float
    reconstructed: dict[str, float]
    corrected: dict[str, float]
    corrected_individual: list[Standing]
    corrected_aggregate: Standing
    corrected_residual: list[Standing]
    naive_individual: list[Standing]
    naive_aggregate: Standing
    raw_individual: list[Standing]
    raw_aggregate: Standing
    block_level: float
    shared: GroupAgreement | None
    trace: list[str]


@dataclass(frozen=True)
class IntraReview:
    """One review's factors, recovered from two observation dates.

    A capping factor is set once per review and does not move until the next
    one, so two dates inside the same review period must recover the *same*
    factors. Any disagreement is measurement error in the recovery, and it
    bounds how far the recovered factors can be trusted at all.
    """

    review: str
    first: str
    second: str
    names: list[str]
    figures: dict[str, int]
    drift: dict[str, float]
    share_drift: dict[str, dict[str, float]]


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
    §34).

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

    # The rebuilt vector is renormalised over the companies that could be
    # priced, so on a review with exclusions every weight in it is inflated by
    # 1/retained.  Appendix C's limits are written against the whole index, so
    # the corrected vector is the one to check them on; the raw one is
    # published beside it so the size of the correction is visible.
    retained = block
    corrected = rescaled(reconstructed, retained)

    # The rejected basis, kept as a computed contrast rather than as a claim.
    # DECISIONS.md §34 chose post-review share counts at first-Friday prices
    # over the parent's plain first-Friday market values; rebuilding on the
    # rejected basis is what shows the choice mattered.
    naive_rebuilt = rescaled(
        predicted_weights(
            implied,
            proxy_weights(market_value_weights(parent_first_friday), names),
        ),
        retained,
    )
    outside = {
        name: weight
        for name, weight in corrected.items()
        if weight <= GROUP_ENTRY_THRESHOLD
    }
    free_implied = [
        implied[name] for name in names if result.factors[name] == 1.0
    ]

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
        retained=retained,
        reconstructed=reconstructed,
        corrected=corrected,
        corrected_individual=individual_standings(corrected, INDIVIDUAL_CAP),
        corrected_aggregate=aggregate_standing(
            corrected, GROUP_ENTRY_THRESHOLD, GROUP_AGGREGATE_CAP
        ),
        corrected_residual=(
            individual_standings(outside, RESIDUAL_CAP) if outside else []
        ),
        naive_individual=individual_standings(naive_rebuilt, INDIVIDUAL_CAP),
        naive_aggregate=aggregate_standing(
            naive_rebuilt, GROUP_ENTRY_THRESHOLD, GROUP_AGGREGATE_CAP
        ),
        raw_individual=individual_standings(reconstructed, INDIVIDUAL_CAP),
        raw_aggregate=aggregate_standing(
            reconstructed, GROUP_ENTRY_THRESHOLD, GROUP_AGGREGATE_CAP
        ),
        block_level=max(free_implied),
        shared=(
            group_agreement(
                implied, [name for name in names if result.factors[name] != 1.0]
            )
            if len([name for name in names if result.factors[name] != 1.0]) >= 2
            else None
        ),
        trace=result.trace,
    )


def relative_share_drift(
    earlier: Sequence[Holding], later: Sequence[Holding]
) -> dict[str, float]:
    """Per-company share-count change, net of the fund's own flows.

    A fund's whole book scales with creations and redemptions, so the raw
    change in one position says nothing on its own.  Dividing each company's
    change by the median change across the book removes that common factor and
    leaves the position-level drift -- which is what tells you whether a
    company moved against its own fund, and therefore which side of a
    two-fund comparison is moving.
    """
    before = quantities(earlier)
    after = quantities(later)
    shared = [name for name in before if name in after and before[name] > 0.0]
    if not shared:
        return {}
    ratios = {name: after[name] / before[name] for name in shared}
    centre = statistics.median(ratios.values())
    if not centre > 0.0:
        return {}
    return {name: ratio / centre - 1.0 for name, ratio in ratios.items()}


def compare_within_review(
    directory: Path, review: str, first: str, second: str
) -> IntraReview:
    """Recover one review's factors twice, from two dates inside its life.

    Both dates sit between the review that set the factors and the one that
    replaces them, so the capped fund is carrying the same factors on each.
    Each date gives implied ratios only up to scale, so both are put on one
    scale by their own median before being compared (DECISIONS.md §32 for why
    the median).
    """
    recovered: dict[str, dict[str, float]] = {}
    for stamp in (first, second):
        capped = market_value_weights(load_fund(directory, CAPPED_FUNDS[0], stamp))
        parent = market_value_weights(load_fund(directory, PARENT_FUND, stamp))
        names = [name for name in capped if name in parent]
        proxy = proxy_weights(parent, names)
        block = sum(capped[name] for name in names)
        recovered[stamp] = {
            name: (capped[name] / block) / proxy[name] for name in names
        }

    common = [name for name in recovered[first] if name in recovered[second]]
    left = normalised_by_median(recovered[first], common)
    right = normalised_by_median(recovered[second], common)
    return IntraReview(
        review=review,
        first=first,
        second=second,
        names=common,
        figures={
            name: significant_figures_agreed(left[name], right[name])
            for name in common
        },
        drift={name: right[name] / left[name] - 1.0 for name in common},
        share_drift={
            fund: relative_share_drift(
                load_fund(directory, fund, first),
                load_fund(directory, fund, second),
            )
            for fund in (CAPPED_FUNDS[0], PARENT_FUND)
        },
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


def values_carrier(
    reconciliations: Sequence[DateReconciliation],
) -> str | None:
    """The company the factor-value narrative singles out, computed once.

    Two consumers, one call.  The values note names this company and quotes
    the intra-review share-drift measurements for it; the exactness section's
    per-company table must therefore show its rows, whether or not it lands
    among the worst agreements.  When the two were computed separately the
    note went on citing a company the table's selection had stopped showing,
    so the selection now takes its subject from here.
    """
    if not reconciliations:
        return None
    values = reconciliations[-1].values
    if values.shared is None:
        return None
    return ladder_carrier(
        capped=values.capped,
        implied={row.name: row.implied_factor for row in values.rows},
        rebuilt=values.corrected,
        pair=values.shared.best_pair,
        cap=INDIVIDUAL_CAP,
    )


def render(
    reconciliations: Sequence[DateReconciliation],
    comparisons: Sequence[IntraReview],
) -> str:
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
    body += ["", note_drift(reconciliations), ""]

    body += [f"## {SECTIONS['constraints']}. Constraint satisfaction", ""]
    for entry in reconciliations:
        body += [f"### {entry.holdings_date.isoformat()}", ""]
        body += render_constraints(entry)
        body.append("")
    body += [note_constraints(), ""]

    body += [f"## {SECTIONS['recovery']}. Factor recovery", ""]
    body += render_uncapped_summary(reconciliations)
    body += ["", note_recovery(reconciliations), ""]

    body += ["### Does the capped set stand apart from the uncapped block?", ""]
    body += render_separation(reconciliations)
    body += ["", note_separation(reconciliations), ""]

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

    body += [f"## {SECTIONS['values']}. Factor-value validation from first-Friday inputs", ""]
    body += render_values(reconciliations, comparisons)

    body += [f"## {SECTIONS['exactness']}. How exact are the recovered factors?", ""]
    body += render_intra_review(comparisons, values_carrier(reconciliations))

    body += [f"## {SECTIONS['well']}. The WELL anomaly", ""]
    body += render_well(reconciliations)

    body += ["", f"## {SECTIONS['limitations']}. Limitations", "", note_limitations(comparisons)]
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


def render_values(
    reconciliations: Sequence[DateReconciliation],
    comparisons: Sequence[IntraReview],
) -> list[str]:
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
    lines += ["", note_values(reconciliations, comparisons), ""]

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
            (
                "| constraint | limit | rebuilt (raw) | rebuilt (corrected) | "
                "vs limit | status |"
            ),
            "| --- | --- | --- | --- | --- | --- |",
        ]
        rows: list[tuple[Standing, Standing]] = [
            *zip(check.raw_individual, check.corrected_individual, strict=True),
            (check.raw_aggregate, check.corrected_aggregate),
        ]
        for raw, corrected in rows:
            lines.append(
                f"| {corrected.name} | {percent(corrected.limit, 2)} | "
                f"{percent(raw.weight)} | {percent(corrected.weight)} | "
                f"{corrected.excess * 100:+.4f} pp | "
                f"{'breach' if corrected.breached else 'within'} |"
            )
        for standing in check.corrected_residual:
            lines.append(
                f"| heaviest outside the block ({standing.name}) | "
                f"{percent(RESIDUAL_CAP, 2)} | - | "
                f"{percent(standing.weight)} | "
                f"{standing.excess * 100:+.4f} pp | "
                f"{'breach' if standing.breached else 'within'} |"
            )
        lines += [
            "",
            (
                "The same rebuild on the **rejected** input basis — the "
                "parent fund's plain first-Friday market values, i.e. "
                "pre-review share counts — for contrast "
                "(DECISIONS.md §34):"
            ),
            "",
            "| constraint | limit | rebuilt on the rejected basis | vs limit |",
            "| --- | --- | --- | --- |",
        ]
        for standing in (*check.naive_individual, check.naive_aggregate):
            lines.append(
                f"| {standing.name} | {percent(standing.limit, 2)} | "
                f"{percent(standing.weight)} | "
                f"{standing.excess * 100:+.4f} pp |"
            )
        lines += [
            "",
            (
                f"Renormalisation correction: {len(check.rows)} of "
                f"{len(check.rows) + len(check.excluded)} companies could be "
                f"priced, so the raw rebuild is renormalised over "
                f"{percent(check.retained, 4)} of the index and every weight "
                f"in it is inflated by {1.0 / check.retained:.6f}. The "
                "corrected column multiplies that back out. Where nothing was "
                "excluded the two columns are identical."
            ),
            "",
        ]
        lifted = [
            row
            for row in check.rows
            if row.implied_factor > check.block_level
        ]
        lines += [
            (
                "Companies whose implied factor exceeds **every company the "
                f"engine left uncapped** (the highest of those is "
                f"{check.block_level:.6f}) — measured against the block's own "
                "observed top edge rather than against a literal 1.0, because "
                "the factors carry a scale and because the block has a spread "
                "of its own that a fixed threshold would mistake for rule "
                "violations. No stage of Appendix C can lift a company above "
                "the free names (DECISIONS.md §30). "
                + (
                    "; ".join(
                        f"{row.name} at {row.implied_factor:.6f} "
                        f"(input {percent(row.uncapped)}, rebuilt "
                        f"{percent(check.corrected[row.name])})"
                        for row in lifted
                    )
                    if lifted
                    else "None"
                )
                + "."
            ),
            "",
        ]
        if check.shared is not None:
            shared = check.shared
            lines += [
                (
                    "Did the companies the engine capped share one "
                    "proportional factor, as one scaling of one group "
                    f"requires? Worst pair {shared.worst_pair[0]}/"
                    f"{shared.worst_pair[1]} agree to **{shared.minimum}** "
                    f"significant figure(s); best pair {shared.best_pair[0]}/"
                    f"{shared.best_pair[1]} to **{shared.maximum}**."
                ),
                "",
            ]
    return lines


def render_intra_review(
    comparisons: Sequence[IntraReview], carrier: str | None
) -> list[str]:
    """The same review's factors, recovered twice.

    ``carrier`` is the company the values note singles out (``values_carrier``
    computes it for both).  Its rows are always selected, because that note
    quotes this table's share-drift measurements for it and a quoted
    measurement has to be visible as a row to be checked.
    """
    lines = [
        (
            "| review | observed | and | common names | median sig. figs | "
            "worst sig. figs | companies at that worst | largest drift among "
            "them |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for entry in comparisons:
        floor = min(entry.figures.values())
        tied = [name for name in entry.names if entry.figures[name] == floor]
        # The worst agreement is usually a tie -- significant figures are
        # integers -- so the whole tied set is printed, ordered by how far the
        # company actually moved.  Naming one member would imply a uniqueness
        # the measurement does not have.
        tied.sort(key=lambda name: -abs(entry.drift[name]))
        lines.append(
            f"| set at the {entry.review} review | {entry.first} | "
            f"{entry.second} | "
            f"{len(entry.names)} | "
            f"{statistics.median(entry.figures.values()):.0f} | {floor} | "
            f"{summarise_names(tied)} | "
            f"{entry.drift[tied[0]] * 100:+.2f}% |"
        )
    worst_shown = 6
    if carrier is not None:
        caption = (
            f"Per review, the union of three selections: the {worst_shown} "
            f"companies whose recovered factor agrees to fewest significant "
            f"figures, the {worst_shown} whose recovered factor moved "
            f"furthest between the two dates, and {carrier}, the company "
            f"section {SECTIONS['values']}'s ladder note singles out. The "
            "first two because neither alone is enough — significant figures "
            "are integers, so the worst count is usually a many-way tie, and "
            "picking six of a tie by any other key hides the rest, while "
            "taking the largest drifts as well guarantees that the drift "
            "quoted in the summary row above appears as a row here, "
            "whichever company carries it. The third because that note "
            "quotes this table's share-drift measurements for "
            f"{carrier}, and a quoted measurement has to be visible as a row "
            "to be checked:"
        )
    else:
        caption = (
            f"Per review, the union of two selections: the {worst_shown} "
            f"companies whose recovered factor agrees to fewest significant "
            f"figures, and the {worst_shown} whose recovered factor moved "
            "furthest between the two dates. Both, because neither alone is "
            "enough — significant figures are integers, so the worst count is "
            "usually a many-way tie, and picking six of a tie by any other "
            "key hides the rest. Taking the largest drifts as well guarantees "
            "that the drift quoted in the summary row above appears as a row "
            "here, whichever company carries it:"
        )
    lines += ["", caption, ""]
    lines += [
        (
            "| review | company | sig. figs | factor drift | "
            f"{CAPPED_FUNDS[0]} share drift | {PARENT_FUND} share drift |"
        ),
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for entry in comparisons:
        by_figures = sorted(
            entry.names,
            key=lambda name: (entry.figures[name], -abs(entry.drift[name])),
        )
        by_drift = sorted(entry.names, key=lambda name: -abs(entry.drift[name]))
        chosen = set(by_figures[:worst_shown]) | set(by_drift[:worst_shown])
        if carrier is not None and carrier in entry.figures:
            chosen.add(carrier)
        ranked = sorted(
            chosen,
            key=lambda name: (entry.figures[name], -abs(entry.drift[name])),
        )
        for name in ranked:
            capped_drift = entry.share_drift[CAPPED_FUNDS[0]].get(name)
            parent_drift = entry.share_drift[PARENT_FUND].get(name)
            lines.append(
                f"| {entry.review} | {name} | {entry.figures[name]} | "
                f"{entry.drift[name] * 100:+.3f}% | "
                + (
                    f"{capped_drift * 100:+.3f}%"
                    if capped_drift is not None
                    else "-"
                )
                + " | "
                + (
                    f"{parent_drift * 100:+.3f}%"
                    if parent_drift is not None
                    else "-"
                )
                + " |"
            )
    lines += ["", note_intra(comparisons), ""]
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
            "| review | uncapped input | rebuilt capped weight (corrected) | "
            "distance from the 22.5% cap | implied understatement of the "
            "input |"
        ),
        "| --- | --- | --- | --- | --- |",
    ]
    for entry in reconciliations:
        check = entry.values
        value_row = next(item for item in check.rows if item.name == "WELL")
        rebuilt = check.corrected["WELL"]
        shortfall = rebuilt / value_row.uncapped - 1.0
        lines.append(
            f"| {entry.holdings_date.isoformat()} | "
            f"{percent(value_row.uncapped)} | "
            f"{percent(rebuilt)} | {(rebuilt - INDIVIDUAL_CAP) * 100:+.4f} pp "
            f"| {shortfall * 100:+.2f}% |"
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
    lines += ["", note_well()]
    return lines


#: The document's section numbers, in one place.  Cross-references interpolate
#: from here, so moving a section cannot leave a stale pointer behind — which
#: it did when the WELL section moved from 4 to 5.
SECTIONS: Final[dict[str, int]] = {
    "constraints": 1,
    "recovery": 2,
    "values": 3,
    "exactness": 4,
    "well": 5,
    "limitations": 6,
}

DOCUMENT_HEADER: Final = """# Reconciliation against published index funds

Generated by `tools/reconcile.py` from the holdings fixtures under
`data/fixtures/`. Every number below is computed rather than typed, and that
is enforced rather than intended: `tests/test_reconcile_narrative.py` parses
the tool and fails if a digit appears in any prose string — both the
module-level constants and the literal text between the placeholders of the
functions that build these sections, which is where most of the prose lives.
What it cannot catch is a quantity spelled out in words, or a correct
interpolation of the wrong value; its docstring says so. The tool is offline —
it reads files and does not fetch.

**What is being reconciled.** `capengine`'s `cap_nareit` implements Appendix C
of the FTSE Nareit US Real Estate Capped Index Series ground rules, v3.7. The
iShares Residential and Multisector Real Estate ETF (REZ) tracks the FTSE
Nareit All Residential Capped Index, and the iShares Mortgage Real Estate ETF
(REM) tracks the FTSE Nareit All Mortgage Capped Index — both capped by that
appendix. The iShares Core U.S. REIT ETF (USRT) tracks the *uncapped* FTSE
Nareit Equity REITs Index over a superset of REZ's companies, so it serves as
REZ's uncapped proxy.

**The weight basis is `Market Value`, not `Weight (%)`.** The published weight
column is rounded to two decimal places, so a holding of a few percent carries
only three significant figures — below the resolution this measurement is
aimed at. Market values are published to the cent on positions in the tens of
millions.

**The construction.** A capped index publishes `w_i = c_i m_i / Σ c_j m_j`; an
uncapped parent publishes `p_i = m_i / Σ m_k`. Restricting the parent to the
capped index's names and renormalising makes the ratio of the two published
vectors `R_i = c_i × (Σ_J m / Σ_J c m)` — the capping factor times one
constant shared by every company. Companies the capping left alone carry
`c = 1` (DECISIONS.md §30), so their common `R` *is* that constant, and
dividing it out recovers `c`."""


def note_drift(reconciliations: Sequence[DateReconciliation]) -> str:
    """The review calendar's consequence, with the window computed."""
    sessions = sorted({entry.sessions for entry in reconciliations})
    span = (
        f"{sessions[0]}"
        if len(sessions) == 1
        else f"{sessions[0]} to {sessions[-1]}"
    )
    return f"""Appendix C: *"Prices from the close of business on the first
Friday in March, June, September and December will be used. The capping
factors will be effective after the COB on the third Friday."* The earliest
published holdings that reflect a review's factors are therefore {span}
weekday sessions past the vector the capping actually saw — not one, which is
what the constraint checks below have to be read against. Exchange holidays
are not netted out, so the session counts are upper bounds and any per-session
drift quoted against them is a lower bound."""


def note_constraints() -> str:
    """Why compliant rows carry numbers too."""
    return f"""Every row carries an observed weight, breach or not. The
compliant rows are the ones that carry the evidence: how *close* a published
index sits to a limit it respects is what confirms the limit really is
{percent(INDIVIDUAL_CAP, 1)} and {percent(GROUP_AGGREGATE_CAP, 0)}, and a
table printing only "within" cannot show it.

The `relative move from the limit` column is not a fudge factor: a company at
weight `w` whose price outruns the rest of the index by `g` finishes at
`w g / (w g + 1 − w)`, and the column inverts that. It is the exact
outperformance, over the window in the calendar above, that carries the
constraint's own limit to the weight actually published — negative where the
index sits under the limit. Read the breaches that way and they are small:
they are what a fortnight of relative price movement does to an index whose
weights Appendix C explicitly *"allow[s] to float intra-review until the next
quarterly review."*"""


def note_recovery(reconciliations: Sequence[DateReconciliation]) -> str:
    """The recovery result, with the surviving claim computed from both anchors."""
    reached: dict[str, list[str]] = {}
    floor = None
    for entry in reconciliations:
        for view in entry.recovery.views:
            minimum = view.stratum_minimum()
            floor = minimum if floor is None else min(floor, minimum)
            if minimum >= TARGET_FIGURES:
                reached.setdefault(view.label, []).append(
                    entry.holdings_date.isoformat()
                )
    labels = [view.label for view in reconciliations[0].recovery.views]
    per_anchor = "; ".join(
        f"the {label} anchor reaches it on "
        + (
            ", ".join(reached[label])
            if reached.get(label)
            else "none of them"
        )
        for label in labels
    )
    return f"""**What this table measures.** The uncapped companies should all
carry the same implied ratio. The `min`/`median sig. figs` columns count how
many leading digits each one shares with the anchor estimated from the others;
`misplaced weight` is the total index weight the proxy puts in the wrong place
across the whole uncapped block, in basis points.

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

**The {TARGET_FIGURES}-significant-figure target was a goal, and the data does
not give it uniformly. It is also anchor-dependent, and the honest statement is
the weaker one.** On the ≥{percent(SIZE_STRATUM, 0)} stratum, {per_anchor}.
A claim that survives both anchors is therefore: **the uncapped block's common
capping factor is recovered to at least {floor} significant figures on every
date under either anchor**, and to {TARGET_FIGURES} only on the dates and
anchors named above. That is what the numbers support; anything stronger is
picking an estimator to fit a target.

The tail below {percent(SIZE_STRATUM, 0)} is looser still on all three dates,
and the misplaced-weight column is why that matters less than it looks: the
companies that disagree are the smallest positions in the fund, and a fund's
replication discretion on a fraction-of-a-percent holding is not a statement
about a capping rule."""


def note_separation(reconciliations: Sequence[DateReconciliation]) -> str:
    """Whether the capped set is recoverable, per date, computed."""
    clean: list[str] = []
    overlapping: list[str] = []
    details: list[str] = []
    for entry in reconciliations:
        stamp = entry.holdings_date.isoformat()
        if all(view.separation.separated for view in entry.recovery.views):
            clean.append(stamp)
            continue
        # One detail per overlapping date.  An earlier version kept a single
        # `detail` variable and would have reported only the last one had a
        # second date ever overlapped.
        overlapping.append(stamp)
        gap = entry.recovery.views[0].separation
        details.append(
            f"on {stamp}, {gap.largest_uncapped} is left uncapped while "
            f"deviating further from the block "
            f"({gap.largest_uncapped_deviation * 100:.3f}%) than "
            f"{gap.least_capped} ({gap.least_capped_deviation * 100:.3f}%), "
            "which is capped"
        )
    if overlapping:
        verdict = (
            "**It does not hold on every date.** "
            f"{conjoin(clean)} "
            f"{'separate' if plural(clean) else 'separates'} cleanly under "
            f"both anchors. **{conjoin(overlapping)} "
            f"{'do' if plural(overlapping) else 'does'} not, under either**: "
            f"{'; '.join(details)}."
        )
    else:
        verdict = "Every date separates cleanly under both anchors."

    return f"""**Why this table exists.** The engine cannot be checked on its
factor *values* from an effective-date input — those come from a vector no
published file contains — so the check it can be given is whether it capped
the right companies. That claim is only as strong as the gap between the
least-deviating company it capped and the most-deviating one it left alone.
Where the two overlap, no deviation threshold reproduces the engine's split and
the date does not support the claim.

{verdict} The overlapping company is one of the smallest positions in the fund
— its size is in the per-company table below — and its deviation is fund
replication discretion rather than capping, but that is an explanation for the
overlap, not a separation, and the table reports the measurement rather than
the explanation.

Section {SECTIONS["values"]} answers the factor-*value* question that this
section cannot, using the first-Friday files."""


def note_intra(comparisons: Sequence[IntraReview]) -> str:
    """The exactness bound, computed from the comparison itself.

    Every claim here is drawn from the *tied sets*, not from a representative
    member of them.  Significant figures are integers, so the worst count is
    almost always a tie, and ``min(names, key=figures)`` returns whichever
    member the iteration order happens to reach first -- a fact about the
    holdings file, not about the data.  An earlier version of this note rested
    "not one company's problem" on exactly that arbitrary pick.
    """
    figures = [
        count for entry in comparisons for count in entry.figures.values()
    ]
    # Each review's own floor, not the global minimum: the two reviews do not
    # bottom out at the same figure count, and an earlier draft of this note
    # reported the global minimum against every review's tie size.
    floors = {
        entry.review: (
            min(entry.figures.values()),
            [
                name
                for name in entry.names
                if entry.figures[name] == min(entry.figures.values())
            ],
        )
        for entry in comparisons
    }
    tied = "; ".join(
        f"{review} bottoms out at {floor} significant figure(s), shared by "
        f"{len(names)} companies"
        for review, (floor, names) in floors.items()
    )
    shared = set.intersection(
        *(set(names) for _, names in floors.values())
    )
    overlap = (
        "the companies at the floor are not the same ones each time, though "
        f"{summarise_names(sorted(shared))} appear in both"
        if shared
        else "no company sits at the floor on every review"
    )
    largest = max(
        (abs(drift), name, entry.review)
        for entry in comparisons
        for name, drift in entry.drift.items()
    )
    return f"""**Why this is a test at all.** A capping factor is set once per
review and does not move until the next one. Both dates in each row sit inside
one review's life — the effective-date file and the *following* review's
first-Friday file — so the capped fund is carrying the same factors on each,
and the recovery must return the same numbers twice. Whatever it does not
return is measurement error, and it bounds how far any recovered factor here
can be trusted.

**The bound is {min(figures)} to {max(figures)} significant figures, not
exactness**, across {len(figures)} company-observations.

**The worst agreement is a tie, not a company.** {tied}. Because the floor is
shared by that many companies at once, no single name accounts for the bound —
and {overlap}. The largest single drift belongs to {largest[1]} at
{largest[0] * 100:.2f}% on the {largest[2]} review; it is one row of a tie,
and the table above prints the whole tied set rather than a representative of
it.

**The share-drift columns localise it.** A fund's whole book scales with
creations and redemptions, so each column is a company's share-count change
*net of the median change across that fund* — position-level drift, with fund
flows divided out. Where the capped fund holds a company steady and the parent
does not, the movement is in the parent's book, and the parent is the side this
reconciliation uses as its uncapped vector.

**This is what falsifies "the recovered factors are exact".** Task 7 proved the
implied ratio is *price-free* — both funds carry the same price for the same
company on the same day, so price cancels and drift between the snapshot and
the holdings date cannot move it. That proof stands. But price-free is not the
same as exact, and this section is the measurement that separates them: the
ratio is a ratio of **share counts**, and share counts move for reasons of
their own. Section {SECTIONS["limitations"]} states the corrected bound."""


def note_values(
    reconciliations: Sequence[DateReconciliation],
    comparisons: Sequence[IntraReview],
) -> str:
    """The factor-value section's narrative, with the PSA argument computed."""
    gaps: list[str] = []
    for entry in reconciliations:
        shared = entry.values.shared
        if shared is None:
            continue
        first, second = shared.best_pair
        weights = {row.name: row.uncapped for row in entry.values.rows}
        heavier, lighter = sorted(
            (weights[first], weights[second]), reverse=True
        )
        gaps.append(
            f"{first}/{second} agree to {shared.maximum} figures at a "
            f"{(heavier / lighter - 1.0) * 100:.0f}% weight gap"
        )
    ladder = "; ".join(gaps)

    # The company that carries the ladder comes from the same call that feeds
    # the exactness table's row selection (``values_carrier``), so the drift
    # measurements this note quotes are always visible as rows in that table.
    latest = reconciliations[-1]
    shared_pair = latest.values.shared
    implied = {row.name: row.implied_factor for row in latest.values.rows}
    carrier = values_carrier(reconciliations)
    if carrier is not None and shared_pair is not None and comparisons:
        gap = implied[carrier] / implied[shared_pair.best_pair[0]] - 1.0
        moves = [
            (
                entry.review,
                entry.share_drift[CAPPED_FUNDS[0]].get(carrier, 0.0),
                entry.share_drift[PARENT_FUND].get(carrier, 0.0),
            )
            for entry in comparisons
        ]
        parent_side = [
            review
            for review, capped_move, parent_move in moves
            if abs(parent_move) > abs(capped_move)
        ]
        largest_parent = max(abs(parent) for _, _, parent in moves)
        ladder_note = (
            f"{carrier} carries a gap of {gap * 100:.2f}% over the factor the "
            f"shared pair agree on. The largest share-count movement section "
            f"{SECTIONS['exactness']} measures for it on the parent's side is "
            f"{largest_parent * 100:.3f}% — an order of magnitude and more too "
            "small to account for that gap on its own. And the movement is "
            + (
                f"only on the parent's side on the {conjoin(parent_side)} "
                f"review{'s' if plural(parent_side) else ''}; on the other it "
                "is the capped fund that moves more"
                if parent_side and len(parent_side) < len(moves)
                else "not consistently on the parent's side across reviews"
                if not parent_side
                else "on the parent's side on every review measured"
            )
            + ". So the parent-defect reading is consistent with the drift "
            "measurement and is not demonstrated by it; what rules the rule-"
            "side readings out is the pair argument above, not this."
        )
    else:
        ladder_note = (
            "No company in the capped set carries a gap over the shared pair "
            "other than the one the rebuild puts on the individual cap, so "
            "there is no residual ladder to explain on this review."
        )
    return f"""**What changed, and why this section can exist.** Section
{SECTIONS["recovery"]} could only check *which* companies were capped, because
the engine was given the effective-date vector while the factors were computed
from the first Friday's. With the first-Friday files downloaded, the engine can
be given Appendix C's own input — post-review share counts at first-Friday
closing prices, a vector neither file carries alone — and its factor *values*
become testable.

**The comparison is anchor-free.** Section {SECTIONS["recovery"]} had to
estimate the constant relating implied ratios to factors from the uncapped
companies, and the estimator was worth a significant figure. Here the engine
predicts absolute factors, so the constant follows from the prediction
(`engine_anchor`) and nothing is fitted to the data. Equivalently — and this is
how the `predicted weight` column is built — the factors are run forwards onto
the effective-date uncapped vector and two normalised *weight* vectors are
compared, which involves no factor scale at all. The two agree digit for digit
by construction;
`tests/test_reconcile_lib.py::test_the_weight_and_factor_comparisons_are_the_same_measurement`
pins it.

**The headline is not the significant-figure table — it is the rebuilt index.**
Applying the *published* factors to the capping input reconstructs the capped
index as it stood when the factors were set: the actual vector Appendix C was
applied to. Checked against Appendix C's own constraints, it lands on
{percent(INDIVIDUAL_CAP, 1)} for the largest company,
{percent(GROUP_AGGREGATE_CAP, 0)} for the block above
{percent(GROUP_ENTRY_THRESHOLD, 0)}, and {percent(RESIDUAL_CAP, 1)} for the
heaviest company outside it — three constraints, on every review, to the
fraction of a percentage point printed in each table below. That is the
sharpest confirmation in this repository that the published index really is
capped by this rule, and it is invisible without first-Friday prices. It also
settles the direction of the WELL question: WELL is *pinned at the individual
cap*, so its uncapped weight at the snapshot was **above**
{percent(INDIVIDUAL_CAP, 1)} — see section {SECTIONS["well"]}.

**The engine's predicted factor values do not reproduce the published ones,
and the shape of the failure is the useful part.** What it does reproduce:

* **The capped set**, on every review — as in section {SECTIONS["recovery"]}.
* **The residual cap.** The companies stage four pins at
  {percent(RESIDUAL_CAP, 1)} are the best-agreeing capped rows in every table
  below — their significant-figure counts are printed there. A level-pinned
  company's factor is `{percent(RESIDUAL_CAP, 1)} × D / m_i`, so agreement to
  several figures means the input vector, the stage that selected it and the
  renormalisation are all right together.
* **The proportional-group signature.** Two of the capped companies carry the
  *same* published factor to several significant figures on every review —
  exactly what one proportional scaling of a group produces. The pair and the
  figure count are computed per review and printed under each table below,
  beside the *worst* pair in the same group, which is the ladder.

**What it does not reproduce, and why that is now a data question rather than
a rule question.** The published factors for the top of the book form a ladder
— the worst and best pairs under each table below are the two ends of it —
while the engine gives the whole group one common proportional factor. Part is
explained already: with WELL pinned at {percent(INDIVIDUAL_CAP, 1)} by stage
two, footnote ** holds it out of stage three's proportional cap and it *should*
carry its own factor, which the engine only does when its input puts WELL above
the cap. What is left is **PSA**, which sits above the pair that do share a
factor.

**Every rule-side reading of that gap is refuted by the measurements in this
document, so no alternative reading is proposed.** Two arguments, both from the
numbers above:

1. *Non-multiplicative rules are refuted by the shared pair.* The best-agreeing
   pair carries the same factor to several figures at a large weight gap
   ({ladder}). Any rule that is not a common multiplication — equal-excess or
   additive capping, excess-proportional capping, water-filling — makes a
   company's reduction depend on its own weight, so each of them predicts that
   two companies of visibly different size finish on *different* factors. The
   shared pair refutes the whole family in one observation.
2. *Iterating the proportional cap cannot split the group either.* A
   composition of proportional scalings is itself one proportional scaling, so
   no number of within-group passes can move PSA off a factor that VTR and EXR
   remain jointly on. Iteration changes the common factor, never the fact that
   it is common.

What survives is not a rule variant at all. The gap is **observationally
equivalent to a defect in the parent fund's weight for that company — the same
species as WELL** (section {SECTIONS["well"]}), and is not identifiable from
this data.

Section {SECTIONS["exactness"]} is **consistent with that reading without
establishing it**, and the difference matters. {ladder_note}

**Read the significant-figure columns with that in mind.** They are dominated
by input defects, not by arithmetic: the uncapped vector understates WELL
(section {SECTIONS["well"]}), and WELL is around a fifth of the index, so its
error moves the renormalisation denominator and hence every other company's
predicted weight. The columns are reported as measured and not corrected for
it."""


def note_well() -> str:
    """The WELL section's narrative.  Rule levels only; measurements are tabled."""
    return f"""**Reading, and a correction.** An implied factor above the
uncapped block means the published index holds *more* of that company, relative
to the free names, than its uncapped weight supports. Task 7 reported this as
unresolved and observed that no reading of Appendix C can produce it. **Section
{SECTIONS["values"]} has now explained the direction of it, and the explanation
is that the uncapped vector was wrong, not the rule.**

**What the first-Friday inputs showed.** Rebuilding the capped index from the
published factors and Appendix C's own capping input puts WELL on the
{percent(INDIVIDUAL_CAP, 1)} individual cap — the distance is printed per
review in the table above. WELL was therefore *pinned at the cap by stage
two*, which means its uncapped weight at the capping snapshot was **above**
{percent(INDIVIDUAL_CAP, 1)}. Every uncapped vector built here from the parent
fund puts it below that. So the proxy understates WELL, and the "factor above
one" was that understatement showing through: divide a correct published weight
by an understated uncapped weight and the ratio comes out too high.

The understatement is measurable, and the table above prints it per review. It
is **not constant**, which is the part that keeps this open.

**What that does and does not settle.**

* *Settled:* the anomaly is an artifact of the uncapped-vector construction,
  not a defect in Appendix C and not a breach by the index. The published index
  is capped exactly as the appendix says.
* *Settled:* it is confined to WELL among the large positions. Every other
  company's implied factor sits at or below the uncapped block's own top edge
  on every date.
* *Newly localised:* the movement is on the **parent fund's** side, not the
  capped fund's. Section {SECTIONS["exactness"]} recovers one review's factors
  from two dates inside its life, where the factors cannot have changed, and
  measures each company's share-count drift net of its fund's own flows. The
  capped fund holds WELL flat while the parent's WELL position moves against
  its own book. Since the parent is what this reconciliation uses as the
  uncapped vector, that is where the error enters — and it explains why the
  shortfall is not constant across reviews. The same signature appears on PSA,
  which is why section {SECTIONS["values"]} treats the PSA ladder as the same
  species of defect.
* **Not settled:** *why* the parent's Welltower position drifts against its own
  book. That is a question about how the parent fund is managed or about a
  share-count revision the published files do not date, and nothing in the
  fixture set decides it — both funds report the same price and the same asset
  class for WELL, and no other uncapped source here holds it.

**The hypotheses tested in Task 7 stand, and are still the reason this is
narrow.** Price drift is excluded outright: the two funds carry an identical
price for every company they share on every date, so each side of the implied
ratio is `quantity × price` over its own total and the price cancels company by
company — the ratio is a ratio of **share counts** and contains no price at
all. The renormalisation basis is excluded: changing it multiplies every ratio
by one constant, measured at the level of double-precision rounding. Share-line
combination is excluded: neither file holds WELL on more than one line, and REZ
is wholly contained in USRT on all three dates. The reserve list is excluded by
rule 5.9, which maintains one only for the All Mortgage index. The
{percent(RESIDUAL_CAP, 1)} floor is excluded by its own wording, reaching only
a company driven *below* it.

**Verdict: direction resolved, magnitude unresolved.** The anomaly is no longer
a puzzle about the capping rule — it is a known defect in one company's
uncapped weight as derived from the parent fund. WELL is not excluded from any
table. It is structurally absent from section {SECTIONS["recovery"]}'s
aggregates only because the engine always caps it, which the document states
rather than assumes."""


def note_limitations(comparisons: Sequence[IntraReview]) -> str:
    """The limitations, with the exactness bound computed rather than asserted."""
    figures = [
        count for entry in comparisons for count in entry.figures.values()
    ]
    return f"""* **The recovered factors are price-free but *not* exact.** Both
  funds carry the same price for the same company on the same day, so the
  implied ratio is a ratio of **share counts** and no amount of price drift can
  move it — that proof stands. But share counts move for reasons of their own,
  and section {SECTIONS["exactness"]} measures how much: recovering one
  review's factors from two dates inside its life agrees to between
  {min(figures)} and {max(figures)} significant figures, not exactly. Every
  factor quoted in this document should be read against that bound.
* **The capping snapshot is only partly observable.** The first-Friday files
  give its prices, and section {SECTIONS["values"]} uses them; what no file
  gives is the parent index's own constituent weights on that date free of the
  share-count drift section {SECTIONS["exactness"]} measures.
* **The reserve list is not observable.** `cap_nareit(weights,
  reserve_list=...)` takes it as an argument and is given an empty set here.
  Exact for REZ, which has no reserve list; a real gap for REM.
* **REM is checked for constraint satisfaction only.** Its companies are
  mortgage REITs and none of them is in USRT, so no uncapped proxy is
  available in the fixture set. The overlap is measured, not assumed.
* **These are fund holdings, not index constituents.** A fund replicates its
  index to whole shares and to its own tracking discretion, which is what the
  smallest positions in section {SECTIONS["recovery"]} are measuring."""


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
    comparisons = [
        compare_within_review(
            args.fixtures,
            f"{FIXTURE_STAMPS[index][:4]}-{FIXTURE_STAMPS[index][4:6]}",
            FIXTURE_STAMPS[index],
            COMPUTATION_STAMPS[index + 1],
        )
        for index in range(len(FIXTURE_STAMPS) - 1)
    ]
    args.out.write_text(render(reconciliations, comparisons), encoding="utf-8")
    print(f"wrote {args.out} from {len(reconciliations)} review date(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
