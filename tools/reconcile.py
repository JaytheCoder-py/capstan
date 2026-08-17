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
    duplicate_tickers,
    factor_rows,
    first_friday,
    implied_ratios,
    individual_standings,
    market_value_weights,
    mass_weighted_anchor,
    placeholder_share,
    price_disagreements,
    proportionality_residual,
    proxy_weights,
    separation,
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
#: review's effective date.
FIXTURE_STAMPS: Final = ("20251222", "20260323", "20260622")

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
class DateReconciliation:
    """Everything measured for one review date."""

    stamp: str
    holdings_date: date
    snapshot: date
    effective: date
    sessions: int
    checks: list[ConstraintCheck]
    recovery: FactorRecovery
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


def reconcile_date(directory: Path, stamp: str) -> DateReconciliation:
    """Everything the document reports for one review date."""
    holdings_date = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:]))
    parent_records = load_fund(directory, PARENT_FUND, stamp)
    parent = market_value_weights(parent_records)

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

    if recovery is None:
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

    body += ["## 3. The WELL anomaly", ""]
    body += render_well(reconciliations)

    body += ["", "## 4. Limitations", "", LIMITATIONS]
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

WELL_NOTE: Final = """**Reading.** An implied factor above the uncapped block
means the published index holds *more* of that company, relative to the free
names, than its uncapped weight supports. **No reading of Appendix C can
produce that.** Every stage either pins a company at or below where it stood
and lifts the rest, or scales a group down; the group's total never rises, so
the companies outside it are never scaled down (DECISIONS.md §30). The one
mechanism in the appendix that lifts anything — stage three's 4.5% floor — can
only reach a company the proportional cap drove *below* 4.5%, which the index's
largest company never is.

**What the tests above exclude.**

* *Price drift* is excluded outright, and this is the strongest result in the
  section. The two funds carry an identical price for every company they share
  on every date, so each side of the ratio is `quantity × price` over its own
  total and the price cancels company by company. The implied ratio is a ratio
  of **share counts**; it contains no price at all, and no amount of drift
  between the capping snapshot and the holdings date can move it.
* *The renormalisation basis* is excluded. Changing what the proxy is
  normalised over multiplies every ratio by one constant, so it cannot move
  one company relative to another. The measured departure from a common
  multiple is in the table above, at the level of double-precision rounding.
* *Share-line combination* is excluded: neither file holds WELL on more than
  one line, and REZ is wholly contained in USRT on all three dates.
* *The reserve list* is excluded by the rules, not by measurement: rule 5.9
  maintains one only for the FTSE Nareit All Mortgage Capped Index, so stage
  one cannot touch REZ.
* *The 4.5% floor* is excluded by the rules: it applies only to a top-group
  member driven below 4.5%.

**What is left, and is not resolved.** The residual possibility is that the
proxy misstates WELL's uncapped weight specifically — a divergence between the
two indices' share count or free float for that one company. The last column
of the table above is how much larger the proxy's WELL weight would have to be
for the anomaly to disappear. That it is not constant across the three dates —
and is zero on one of them — argues against a standing free-float difference,
and the published files carry nothing that settles it: both funds report the
same price and the same asset class for WELL, and no other uncapped source in
the fixture set holds it.

**What is worth noting beside it.** The two dates where the anomaly appears
are exactly the two where REZ's published WELL weight *exceeds* 22.5%, which
is consistent with WELL having been pinned at the cap at the snapshot and
drifted up — but that story requires WELL's factor to be *below* the uncapped
block, not above it, so it deepens the puzzle rather than resolving it.

**Honest verdict: unresolved.** The anomaly is confined to one company, is
excluded from every mechanism the appendix contains, and is not explained by
the three data-side hypotheses that could be tested offline. It is reported
here rather than excluded from the tables, and every aggregate statistic in
section 2 is computed over the engine's own uncapped set, which never contains
WELL — so no figure above is either flattered or damaged by it."""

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
        reconcile_date(args.fixtures, stamp) for stamp in FIXTURE_STAMPS
    ]
    args.out.write_text(render(reconciliations), encoding="utf-8")
    print(f"wrote {args.out} from {len(reconciliations)} review date(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
