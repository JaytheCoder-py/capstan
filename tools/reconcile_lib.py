"""Pure helpers behind the reconciliation of `capengine` against published funds.

Nothing here touches the network, the filesystem or the clock, so all of it is
covered by offline tests.  ``reconcile.py`` reads the fixtures and renders the
document; every number that ends up in ``docs/reconciliation.md`` is computed
by something in this module.

The construction the whole reconciliation rests on, stated once.  A capped
index publishes ``w_i = c_i m_i / sum_j c_j m_j``, where ``m`` is the uncapped
float market cap and ``c`` the capping factor.  An uncapped parent index over
a superset of the same companies publishes ``p_i = m_i / sum_k m_k``.
Restricting the parent to the capped index's names and renormalising leaves
each ``m_i`` over a different constant, so the ratio of the two published
vectors is

    R_i = w_i / p_i = c_i x (sum_J m / sum_J c m)

for the capped index's name set J -- the capping factor times one constant
shared by every name.  Every company the capping left alone carries ``c = 1``
(DECISIONS.md section 30), so those companies all share the same ``R``, and
that common value is the constant.  Dividing it out recovers ``c`` itself.

Two facts make this sharper than it sounds, and both are checked rather than
assumed.  The two funds publish on the same date and at the same price per
company, so ``R_i`` reduces to a ratio of *share counts* and contains no price
at all: price drift between the capping snapshot and the holdings date cannot
move it.  And the choice of what to renormalise over multiplies every ``R_i``
by one constant, so it cannot move one company relative to another.  What
survives both is a per-company measurement, which is what the reconciliation
reports.
"""

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

from capengine.holdings import EQUITY_ASSET_CLASS, Holding, parse_number

#: The most significant figures worth reporting for a ratio of two floats.  A
#: double holds about 15.95 decimal digits, so two distinct doubles can differ
#: by less than 1e-15 relative and the logarithm would claim more precision
#: than the type carries.
RATIO_CEILING_FIGURES: Final = 15

#: ``date.weekday()`` for Friday, which Appendix C's review calendar is built
#: on: "the first Friday in March, June, September and December" for the
#: prices, "the third Friday" for the effective date.
FRIDAY: Final = 4

#: Weekdays, for the session count.  Monday is 0.
WEEKEND: Final = frozenset({5, 6})

#: Ticker cells the publisher uses to mean "no identifier".  Kept in step with
#: ``holdings._NULL_CELLS`` rather than importing it, so that the two weight
#: bases agree about what counts as a constituent without this module reaching
#: into the package's internals.
PLACEHOLDER_TICKERS: Final = frozenset({"", "-", "--", "n/a", "na"})


class ReconciliationError(Exception):
    """A reconciliation input is not something these helpers can measure.

    Separate from ``capengine.errors.CappingError``: nothing here is a capping
    rule.  These are failures of the *comparison* -- a parent index that does
    not contain the capped index, two weight vectors over different names, a
    ratio that came out non-positive -- and every one of them means the
    construction above has broken rather than that a number came out badly.
    """


def market_value_weights(records: Iterable[Holding]) -> dict[str, float]:
    """Return ticker to weight over the equity rows, from ``Market Value``.

    The reconciliation's weight basis, and deliberately not
    ``holdings.weights_from_holdings``.  That function reads the published
    ``Weight (%)`` column, which is rounded to two decimal places: a 3%
    holding carries three significant figures and a 0.10% holding carries
    two.  The measurement this feeds is aimed at four.  ``Market Value`` is
    published to the cent on positions in the tens of millions, so it carries
    nine or ten, and it is the only column in the file with room for the
    question being asked.

    Repeated tickers are summed, because a fund can hold two lines of one
    issue and the capping rules are written about companies (guide rule
    3.2.1).  REM holds Arbor Realty on two lines on 2025-12-22, so this is a
    live case and not a defensive one.

    Rows whose ticker is the publisher's ``-`` placeholder are dropped, on the
    same reasoning ``holdings.weights_from_holdings`` records: ``-`` is "no
    value", not an identifier, and keying by it would invent a constituent
    that two such rows could collide in.  They are not always empty -- USRT
    files a "NEXPOINT DIVERSIFIED CASH ACCRUAL" row under the placeholder with
    real money on it -- so ``placeholder_share`` measures what the drop costs
    and the reconciliation reports it rather than leaving it silent.

    Raises:
        ReconciliationError: no equity rows carry a market value, or they do
            not total a positive number.
    """
    weights: dict[str, float] = {}
    for record in records:
        if record.asset_class != EQUITY_ASSET_CLASS or record.market_value is None:
            continue
        if record.ticker.strip().lower() in PLACEHOLDER_TICKERS:
            continue
        weights[record.ticker] = weights.get(record.ticker, 0.0) + record.market_value

    if not weights:
        raise ReconciliationError(
            "no equity rows with a market value to build weights from"
        )
    total = sum(weights.values())
    if not total > 0.0:
        raise ReconciliationError(
            f"equity market values total {total!r}, expected a positive number"
        )
    return {ticker: value / total for ticker, value in weights.items()}


def proxy_weights(
    parent: Mapping[str, float], names: Sequence[str]
) -> dict[str, float]:
    """Restrict ``parent`` to ``names`` and renormalise onto 1.

    The uncapped vector the capped index is measured against.  Restriction
    changes the denominator and nothing else, so every ratio between two of
    the parent's names survives it -- which is what makes the result a
    statement about the companies rather than about the parent's universe.

    Raises:
        ReconciliationError: ``names`` is empty, ``parent`` does not hold one
            of them, or the restricted block has no positive mass.  The
            containment check is the important one: if the capped index holds
            a company the parent does not, the parent is not a superset and
            the restricted vector is not that company's uncapped weight.
            Dropping the name would leave a proxy that looks right.
    """
    if not names:
        raise ReconciliationError("no names to restrict the parent index to")
    absent = [name for name in names if name not in parent]
    if absent:
        raise ReconciliationError(
            "the parent index does not hold "
            f"{', '.join(sorted(absent))}, so it is not a superset of the "
            "capped index and cannot serve as its uncapped proxy"
        )

    block = {name: parent[name] for name in names}
    total = sum(block.values())
    if not total > 0.0:
        raise ReconciliationError(
            f"the restricted parent block totals {total!r}, which cannot be "
            "renormalised"
        )
    return {name: weight / total for name, weight in block.items()}


def implied_ratios(
    published: Mapping[str, float], proxy: Mapping[str, float]
) -> dict[str, float]:
    """Return ``published_i / proxy_i`` per company.

    Each ratio is the company's capping factor times one constant shared by
    every name; ``anchor_ratio`` estimates the constant.

    Raises:
        ReconciliationError: the two vectors are not over the same names, or a
            proxy weight is not positive.
    """
    missing = set(published) ^ set(proxy)
    if missing:
        raise ReconciliationError(
            "the published and proxy vectors cover different companies: "
            f"{', '.join(sorted(missing))}"
        )
    offenders = [name for name, weight in proxy.items() if not weight > 0.0]
    if offenders:
        raise ReconciliationError(
            f"proxy weight for {', '.join(sorted(offenders))} is not positive, "
            "so there is no ratio to take"
        )
    return {name: published[name] / proxy[name] for name in published}


def anchor_ratio(ratios: Mapping[str, float], uncapped: Sequence[str]) -> float:
    """Estimate the shared constant from the companies the capping left alone.

    Every uncapped company carries ``c = 1``, so in exact arithmetic they all
    share one ratio and any of them fixes the constant.  The published files
    are not exact -- a fund replicates its index to whole shares and to
    whatever tracking discretion it takes on a 0.03% position -- so the
    estimate is a *median* over the uncapped names rather than a mean.

    The model says the free ratios are a single number; what the files add is
    per-name noise whose size scales with how small the position is.  A median
    is a location estimator for a spike with a tail.  A mean, weighted or not,
    is pulled by the tail by construction.  ``mass_weighted_anchor`` computes
    the other estimator, and the reconciliation quotes both so the sensitivity
    is on the page rather than in this docstring.

    Raises:
        ReconciliationError: no uncapped names were given, or one of them is
            missing from ``ratios``.
    """
    if not uncapped:
        raise ReconciliationError(
            "no uncapped companies to anchor the capping factors on"
        )
    absent = [name for name in uncapped if name not in ratios]
    if absent:
        raise ReconciliationError(
            f"no implied ratio for uncapped name(s) {', '.join(sorted(absent))}"
        )
    return statistics.median(ratios[name] for name in uncapped)


def mass_weighted_anchor(
    published: Mapping[str, float],
    proxy: Mapping[str, float],
    uncapped: Sequence[str],
) -> float:
    """The uncapped block's own lift: ``sum published / sum proxy`` over it.

    The estimator that is exact when the model holds with no noise, since
    ``published = K x proxy`` name by name implies it for the sums.  Reported
    beside ``anchor_ratio`` because it is the one that moves when a small
    position misbehaves: the gap between the two is the reconciliation's own
    estimate of how much the anchor choice is worth.

    Raises:
        ReconciliationError: no uncapped names, or their proxy block has no
            positive mass.
    """
    if not uncapped:
        raise ReconciliationError(
            "no uncapped companies to anchor the capping factors on"
        )
    proxy_mass = sum(proxy[name] for name in uncapped)
    if not proxy_mass > 0.0:
        raise ReconciliationError(
            f"the uncapped companies' proxy mass is {proxy_mass!r}, which "
            "cannot anchor a ratio"
        )
    return sum(published[name] for name in uncapped) / proxy_mass


def significant_figures_agreed(
    first: float, second: float, ceiling: int = RATIO_CEILING_FIGURES
) -> int:
    """How many leading significant figures ``first`` and ``second`` share.

    ``floor(-log10(|a-b| / max(|a|,|b|)))``, floored at zero and capped at
    ``ceiling``.  Conservative at the boundary on purpose: two numbers
    differing by 1.0999e-4 are reported as agreeing to three figures rather
    than four, because a measurement that rounds its own precision up is not
    a measurement.

    The relative difference is taken against the larger of the two, so the
    answer does not depend on which side is called the reference.  Both sides
    here are computed from published files and neither is privileged.

    Raises:
        ReconciliationError: either value is not positive.  Everything
            compared here is a weight ratio; a zero or negative one means the
            construction broke upstream, and reporting "0 figures" would file
            that as a bad measurement rather than a broken one.
    """
    if not first > 0.0 or not second > 0.0:
        raise ReconciliationError(
            f"significant-figure agreement compares weight ratios, which are "
            f"positive; got {first!r} and {second!r}"
        )
    if first == second:
        return ceiling
    relative = abs(first - second) / max(first, second)
    return max(0, min(ceiling, math.floor(-math.log10(relative))))


def relative_return_for_weight(level: float, observed: float) -> float:
    """The relative price move that takes index weight ``level`` to ``observed``.

    A company at weight ``w`` whose price outruns the rest of the index by a
    factor ``g`` finishes the window at ``w g / (w g + 1 - w)``, because the
    index renormalises.  Inverting:

        g = observed (1 - level) / (level (1 - observed))

    This is how the reconciliation quantifies a constraint breach.  A cap of
    22.5% observed at 22.92% needs the company to have outrun the rest of the
    index by 2.42%, not by the 1.87% the raw ratio of the two weights
    suggests; the gap is the renormalisation, and it is the reason this is a
    helper rather than a division.

    Raises:
        ReconciliationError: either weight is outside ``(0, 1)``.  A company
            holding none of the index or all of it has no rest-of-index to
            outrun.
    """
    for label, weight in (("level", level), ("observed", observed)):
        if not 0.0 < weight < 1.0:
            raise ReconciliationError(
                f"{label} weight {weight!r} must be strictly between 0 and 1 "
                "for a relative return to be defined"
            )
    return observed * (1.0 - level) / (level * (1.0 - observed))


def first_friday(year: int, month: int) -> date:
    """The capping snapshot date for a review month.

    Appendix C: "Prices from the close of business on the first Friday in
    March, June, September and December will be used."
    """
    opening = date(year, month, 1)
    return opening + timedelta(days=(FRIDAY - opening.weekday()) % 7)


def third_friday(year: int, month: int) -> date:
    """The date the capping factors take effect.

    Appendix C: "The capping factors will be effective after the COB on the
    third Friday in March, June, September and December."
    """
    return first_friday(year, month) + timedelta(days=14)


def weekday_sessions_between(start: date, end: date) -> int:
    """Weekdays after ``start``, up to and including ``end``.

    The window over which prices could move between the capping snapshot and
    a published holdings file.  Exchange holidays are *not* netted out -- this
    module has no calendar and does not pretend to -- so the count is an upper
    bound on the sessions in the window.  That is the conservative direction:
    it makes any per-session drift quoted against it a lower bound.

    Raises:
        ReconciliationError: ``end`` falls before ``start``.
    """
    if end < start:
        raise ReconciliationError(
            f"the window ends {end.isoformat()}, before it starts "
            f"{start.isoformat()}"
        )
    sessions = 0
    day = start
    while day < end:
        day += timedelta(days=1)
        if day.weekday() not in WEEKEND:
            sessions += 1
    return sessions


def duplicate_tickers(records: Iterable[Holding]) -> dict[str, int]:
    """Tickers appearing on more than one equity row, with their line counts.

    Guide rule 3.2.1 combines "all lines of the same company" before capping,
    so a company on two lines is one constituent to the rules and two rows in
    the file.  This is how the reconciliation rules the share-line hypothesis
    in or out per file, instead of asserting it.
    """
    counts: dict[str, int] = {}
    for record in records:
        if record.asset_class != EQUITY_ASSET_CLASS:
            continue
        counts[record.ticker] = counts.get(record.ticker, 0) + 1
    return {ticker: count for ticker, count in counts.items() if count > 1}


def price_disagreements(
    left: Iterable[Holding], right: Iterable[Holding]
) -> list[str]:
    """Companies the two files price differently, in ticker order.

    Where the list is empty, the implied ratio contains no price at all: each
    side of it is ``quantity x price`` over that fund's own total, so an
    identical price cancels company by company and the ratio reduces to a
    ratio of share counts.  Price drift between the capping snapshot and the
    holdings date therefore cannot move it, which excludes drift as an
    explanation for anything the ratio shows.

    Only the overlap is compared; a company one file does not hold is a
    containment question, which ``proxy_weights`` raises on.
    """
    prices = {
        record.ticker: record.raw.get("Price", "")
        for record in right
        if record.asset_class == EQUITY_ASSET_CLASS
    }
    return sorted(
        record.ticker
        for record in left
        if record.asset_class == EQUITY_ASSET_CLASS
        and record.ticker in prices
        and record.raw.get("Price", "") != prices[record.ticker]
    )


def proportionality_residual(
    first: Mapping[str, float], second: Mapping[str, float]
) -> float:
    """The largest relative departure of ``second/first`` from a common multiple.

    Zero exactly when the two vectors are proportional, whatever the constant.
    This is how the reconciliation tests the renormalisation-basis hypothesis:
    changing what the proxy is renormalised over multiplies every implied
    ratio by one number, so it cannot move one company relative to another,
    and a residual of zero says so as a measurement rather than an argument.

    Raises:
        ReconciliationError: the vectors are over different names, or a value
            is not positive.
    """
    missing = set(first) ^ set(second)
    if missing:
        raise ReconciliationError(
            "proportionality compares vectors over the same names; these "
            f"differ on {', '.join(sorted(missing))}"
        )
    offenders = [
        name
        for name in first
        if not first[name] > 0.0 or not second[name] > 0.0
    ]
    if offenders:
        raise ReconciliationError(
            f"proportionality needs positive values; {', '.join(sorted(offenders))} "
            "is not"
        )

    quotients = {name: second[name] / first[name] for name in first}
    centre = statistics.median(quotients.values())
    return max(abs(quotient - centre) / centre for quotient in quotients.values())


@dataclass(frozen=True)
class Standing:
    """Where a published index sits against one of Appendix C's constraints.

    Reported whether or not the constraint is breached, because the compliant
    side carries the evidence: how *close* a published index sits to a limit it
    does not breach is what confirms the limit is really 22.5% or 45%.  A table
    that prints only "within" cannot show that, and forces the number to be
    typed by hand somewhere else.

    ``excess`` is signed -- positive is a breach, negative or zero a margin --
    and ``relative_return`` is the relative price move that carries the limit
    to the observed weight.  It is ``None`` for the two degenerate blocks that
    have no such move: nothing over the threshold, and everything over it.
    """

    name: str
    weight: float
    limit: float
    excess: float
    relative_return: float | None
    breached: bool


@dataclass(frozen=True)
class Separation:
    """The gap between the companies an engine capped and those it did not.

    The engine's claim to have identified the right companies from a published
    file is only as strong as this gap: if the least-deviating company it
    capped sits closer to the uncapped block than the most-deviating company it
    left alone, no threshold separates the two sets and the claim is not
    supported by that date's data.
    """

    least_capped: str
    least_capped_deviation: float
    largest_uncapped: str
    largest_uncapped_deviation: float

    @property
    def separated(self) -> bool:
        """Whether every capped company deviates more than every free one."""
        return self.least_capped_deviation > self.largest_uncapped_deviation


@dataclass(frozen=True)
class FactorRow:
    """One company's line in the factor-recovery table.

    ``implied`` is what the two published funds say the capping factor was;
    ``engine`` is what ``cap_nareit`` produced from the proxy vector.
    ``figures`` counts the leading digits they share, so a row where the two
    disagree reads as a disagreement rather than as a precision claim.
    """

    name: str
    proxy: float
    published: float
    ratio: float
    implied: float
    engine: float
    figures: int


def _standing(name: str, weight: float, limit: float) -> Standing:
    """Assemble a ``Standing``, leaving the relative return out where it has
    no meaning: a block holding none of the index cannot move, and one holding
    all of it has no rest-of-index to move against.
    """
    move: float | None = None
    if 0.0 < weight < 1.0 and 0.0 < limit < 1.0:
        move = relative_return_for_weight(limit, weight)
    return Standing(
        name=name,
        weight=weight,
        limit=limit,
        excess=weight - limit,
        relative_return=move,
        breached=weight > limit,
    )


def individual_standings(
    weights: Mapping[str, float], cap: float
) -> list[Standing]:
    """Every company over ``cap``, heaviest first -- or the heaviest company.

    Where nothing breaches, the single heaviest company is returned with its
    margin, so the table always publishes an observed number.  A weight sitting
    exactly on the cap is within it (DECISIONS.md section 2), which matters
    here: capped names land on the cap exactly at the snapshot, so a strict
    comparison is what distinguishes drift from nothing having happened.

    Raises:
        ReconciliationError: ``weights`` is empty.
    """
    if not weights:
        raise ReconciliationError("no companies to measure against the cap")
    ranked = sorted(weights, key=lambda name: -weights[name])
    breaching = [name for name in ranked if weights[name] > cap]
    reported = breaching or ranked[:1]
    return [_standing(name, weights[name], cap) for name in reported]


def aggregate_standing(
    weights: Mapping[str, float], threshold: float, limit: float
) -> Standing:
    """Where the companies over ``threshold`` sit against ``limit``.

    Appendix C's second constraint: "all stocks above 5% to not exceed 45%".
    Returned whether or not it breaches -- see ``Standing`` for why the
    compliant case is the one that carries the evidence.
    """
    block = sorted(
        (name for name, weight in weights.items() if weight > threshold),
        key=lambda name: -weights[name],
    )
    return _standing(
        ", ".join(block) if block else "(none)",
        sum(weights[name] for name in block),
        limit,
    )


def separation(
    implied: Mapping[str, float],
    capped: Sequence[str],
    uncapped: Sequence[str],
) -> Separation:
    """Measure the gap between the capped and uncapped groups' deviations.

    Deviation is ``|implied - 1|``: the uncapped companies should sit on 1 and
    the capped ones away from it.  Returning the two extremes by name lets the
    document name its own counterexample where the groups overlap, instead of
    asserting a separation the numbers do not support.

    Raises:
        ReconciliationError: either group is empty, or a name has no implied
            factor.
    """
    if not capped:
        raise ReconciliationError(
            "no capped companies, so there is no separation to measure"
        )
    if not uncapped:
        raise ReconciliationError(
            "no uncapped companies, so there is no separation to measure"
        )
    absent = [name for name in (*capped, *uncapped) if name not in implied]
    if absent:
        raise ReconciliationError(
            f"no implied factor for {', '.join(sorted(absent))}"
        )

    def furthest(names: Sequence[str], pick: str) -> tuple[str, float]:
        deviations = {name: abs(implied[name] - 1.0) for name in names}
        chooser = min if pick == "min" else max
        winner = chooser(deviations, key=lambda name: deviations[name])
        return winner, deviations[winner]

    least, least_deviation = furthest(capped, "min")
    largest, largest_deviation = furthest(uncapped, "max")
    return Separation(least, least_deviation, largest, largest_deviation)


def factor_rows(
    published: Mapping[str, float],
    proxy: Mapping[str, float],
    factors: Mapping[str, float],
    anchor: float,
) -> list[FactorRow]:
    """One row per company, heaviest proxy weight first.

    That order is the order the appendix ranks in, so the table reads down
    from the companies the capping acts on into the tail it leaves alone.
    """
    ratios = implied_ratios(published, proxy)
    return [
        FactorRow(
            name=name,
            proxy=proxy[name],
            published=published[name],
            ratio=ratios[name],
            implied=ratios[name] / anchor,
            engine=factors[name],
            figures=significant_figures_agreed(ratios[name] / anchor, factors[name]),
        )
        for name in sorted(proxy, key=lambda name: -proxy[name])
    ]


def placeholder_share(records: Iterable[Holding]) -> float:
    """The fraction of equity market value sitting on placeholder-ticker rows.

    ``market_value_weights`` drops those rows because ``-`` identifies no
    company, but they are not always empty: USRT files a cash-accrual line
    under the placeholder with real money on it.  Dropping value silently is
    the thing this measurement cannot afford, so the amount dropped is
    computed and published beside the results.

    Returns 0.0 when there is no equity value at all, which is the case
    ``market_value_weights`` raises on.
    """
    dropped = 0.0
    total = 0.0
    for record in records:
        if record.asset_class != EQUITY_ASSET_CLASS or record.market_value is None:
            continue
        total += record.market_value
        if record.ticker.strip().lower() in PLACEHOLDER_TICKERS:
            dropped += record.market_value
    return dropped / total if total > 0.0 else 0.0


def quantities(records: Iterable[Holding]) -> dict[str, float]:
    """Share counts per company, summed over a company's lines.

    Half of Appendix C's capping input.  For a fully replicating fund the
    share count is proportional to the index's float-adjusted shares in issue,
    which is the quantity the review updates -- so the *effective-date* file is
    where the post-review share counts live.
    """
    counts: dict[str, float] = {}
    for record in records:
        if record.asset_class != EQUITY_ASSET_CLASS or record.quantity is None:
            continue
        if record.ticker.strip().lower() in PLACEHOLDER_TICKERS:
            continue
        counts[record.ticker] = counts.get(record.ticker, 0.0) + record.quantity
    return counts


def closing_prices(records: Iterable[Holding]) -> dict[str, float]:
    """Closing price per company, from the file's own ``Price`` column.

    The other half of the capping input: "Prices from the close of business on
    the first Friday in March, June, September and December will be used."
    Rows with no usable price are left out, so a caller asking for one gets a
    refusal rather than a zero.
    """
    prices: dict[str, float] = {}
    for record in records:
        if record.asset_class != EQUITY_ASSET_CLASS:
            continue
        if record.ticker.strip().lower() in PLACEHOLDER_TICKERS:
            continue
        price = parse_number(record.raw.get("Price", ""))
        if price is not None and price > 0.0:
            prices[record.ticker] = price
    return prices


def shares_at_prices(
    quantities: Mapping[str, float],
    prices: Mapping[str, float],
    names: Sequence[str],
) -> dict[str, float]:
    """Build Appendix C's capping input: share counts valued at given prices.

    "The constituents used to calculate capping factors will be indicative
    constituents at the quarterly review.  This will incorporate stocks
    additions/deletions, shares in issue updates and free float adjustments.
    Prices from the close of business on the first Friday in March, June,
    September and December will be used."

    Neither published file carries that vector on its own.  The first-Friday
    file has the right prices against the *pre-review* share counts; the
    effective-date file has the post-review share counts at the *wrong*
    prices.  Multiplying across the two is the only way to reach what the
    appendix describes, and it is why the first-Friday files are worth
    downloading at all.

    Raises:
        ReconciliationError: a requested name has no share count or no price,
            or the block has no positive value.  Refuse rather than drop: a
            silently omitted constituent moves every other company's weight.
    """
    missing = sorted(
        name
        for name in names
        if name not in quantities or name not in prices
    )
    if missing:
        raise ReconciliationError(
            "cannot value " + ", ".join(missing) + ": no share count or no "
            "closing price for it in the files given"
        )
    values = {name: quantities[name] * prices[name] for name in names}
    total = sum(values.values())
    if not total > 0.0:
        raise ReconciliationError(
            f"the capping input totals {total!r}, which cannot be renormalised"
        )
    return {name: value / total for name, value in values.items()}


def predicted_weights(
    factors: Mapping[str, float], proxy: Mapping[str, float]
) -> dict[str, float]:
    """Run the capping-factor definition forwards: ``c_i m_i / sum_j c_j m_j``.

    A capped index is a fixed set of factors floating on current market
    values, which is what Appendix C means by "the weights within the index
    are allowed to float intra-review".  Predicting the published weights this
    way is what makes the comparison **anchor-free**: both sides are
    normalised weight vectors, so no convention about the factors' scale
    enters it.

    Raises:
        ReconciliationError: the two mappings cover different names, or the
            weighted total is not positive.
    """
    missing = set(factors) ^ set(proxy)
    if missing:
        raise ReconciliationError(
            "factors and proxy cover different companies: "
            f"{', '.join(sorted(missing))}"
        )
    weighted = {name: factors[name] * proxy[name] for name in proxy}
    total = sum(weighted.values())
    if not total > 0.0:
        raise ReconciliationError(
            f"the factor-weighted masses total {total!r}, which cannot be "
            "renormalised"
        )
    return {name: value / total for name, value in weighted.items()}


def engine_anchor(
    factors: Mapping[str, float], proxy: Mapping[str, float]
) -> float:
    """The constant relating implied ratios to factors, from the prediction.

    ``K = sum(proxy) / sum(factor x proxy)``.  Task 7 had to *estimate* this
    from the uncapped companies, because an effective-date input only pins the
    factors up to scale.  A first-Friday input makes the engine predict
    absolute factors, so the constant follows from the prediction and nothing
    is fitted to the data -- the anchor degree of freedom is gone.

    Raises:
        ReconciliationError: the weighted total is not positive.
    """
    weighted = sum(factors[name] * proxy[name] for name in proxy)
    if not weighted > 0.0:
        raise ReconciliationError(
            f"the factor-weighted masses total {weighted!r}, which cannot "
            "anchor a ratio"
        )
    return sum(proxy.values()) / weighted


@dataclass(frozen=True)
class GroupAgreement:
    """How nearly a set of companies shares one capping factor.

    A proportional cap multiplies every member of a group by the same number,
    so the pairwise agreement of their published factors is the test of
    whether they were in fact one group.  ``minimum`` answers that; ``maximum``
    and ``best_pair`` name the members that *do* share, which is what separates
    "this is not one group" from "nothing here shares anything".
    """

    minimum: int
    maximum: int
    worst_pair: tuple[str, str]
    best_pair: tuple[str, str]


def group_agreement(
    values: Mapping[str, float], names: Sequence[str]
) -> GroupAgreement:
    """Pairwise significant-figure agreement across ``names``.

    Raises:
        ReconciliationError: fewer than two names, or one is missing a value.
    """
    if len(names) < 2:
        raise ReconciliationError(
            "a shared factor needs at least two companies to be shared between"
        )
    absent = sorted(name for name in names if name not in values)
    if absent:
        raise ReconciliationError(f"no value for {', '.join(absent)}")

    pairs = [
        (
            significant_figures_agreed(values[first], values[second]),
            (first, second),
        )
        for index, first in enumerate(names)
        for second in names[index + 1 :]
    ]
    worst = min(pairs, key=lambda pair: pair[0])
    best = max(pairs, key=lambda pair: pair[0])
    return GroupAgreement(worst[0], best[0], worst[1], best[1])


def ladder_carrier(
    capped: Sequence[str],
    implied: Mapping[str, float],
    rebuilt: Mapping[str, float],
    pair: tuple[str, str] | None,
    cap: float,
    tolerance: float = 0.001,
) -> str | None:
    """The capped company left carrying the factor ladder, if there is one.

    The factor-value narrative singles out one company: capped, sitting above
    the implied factor the best-agreeing ``pair`` share, and not the company
    the rebuild puts on the individual ``cap`` -- stage two already explains
    that one's gap.  Where more than one company qualifies, the one furthest
    above the pair carries the ladder.  ``tolerance`` is how far a rebuilt
    weight may sit from ``cap`` and still count as pinned there; the default
    is a tenth of a percentage point, generous because the rebuild lands
    within a hundredth.

    This selection is a *narrative subject*, so it is computed here rather
    than inline: the sentence that names the company also quotes the
    intra-review share-drift measurements for it, and the table those
    measurements live in selects its rows through this same function.  One
    computation, two consumers, no way for the prose to cite a row the table
    does not carry.

    Returns ``None`` when there is no shared pair or nothing qualifies.

    Raises:
        ReconciliationError: a capped or pair company is missing an implied
            factor or a rebuilt weight.
    """
    if pair is None:
        return None
    absent = sorted(
        name
        for name in {*capped, *pair}
        if name not in implied or name not in rebuilt
    )
    if absent:
        raise ReconciliationError(
            f"no implied factor or rebuilt weight for {', '.join(absent)}"
        )
    level = implied[pair[0]]
    carriers = [
        name
        for name in capped
        if name not in pair
        and implied[name] > level
        and abs(rebuilt[name] - cap) > tolerance
    ]
    if not carriers:
        return None
    return max(carriers, key=lambda name: implied[name])


def normalised_by_median(
    values: Mapping[str, float], names: Sequence[str]
) -> dict[str, float]:
    """Divide ``values`` by their own median over ``names``.

    Implied capping factors are only defined up to scale, so two of them --
    recovered from two different observation dates, say -- can only be compared
    once both are put on one scale.  The median does that without fitting
    anything to the comparison: it is the location estimator DECISIONS.md §32
    settles on, and both sides get identical treatment.

    Raises:
        ReconciliationError: no names, or the median is not positive.
    """
    if not names:
        raise ReconciliationError("no names to take a median over")
    centre = statistics.median(values[name] for name in names)
    if not centre > 0.0:
        raise ReconciliationError(
            f"the median value is {centre!r}, which is not positive and cannot "
            "set a scale"
        )
    return {name: values[name] / centre for name in values}


def rescaled(weights: Mapping[str, float], retained: float) -> dict[str, float]:
    """Put a subset-normalised vector back on the whole index's scale.

    A vector renormalised over the names that could be priced sums to 1 even
    though the index does not, so every weight in it is inflated by exactly
    ``1 / retained``.  Appendix C's limits are written against the whole
    index, so the comparison has to be made on that scale.

    Raises:
        ReconciliationError: ``retained`` is not a positive fraction.
    """
    if not 0.0 < retained <= 1.0:
        raise ReconciliationError(
            f"the retained share {retained!r} must be a positive fraction of "
            "the index"
        )
    return {name: weight * retained for name, weight in weights.items()}


def conjoin(names: Sequence[str]) -> str:
    """Join names the way English does, with "and" before the last.

    Presentation rather than measurement, and here rather than inline because
    the ungrammatical version shipped once: a bare ``", ".join`` reads as
    "A, B" where the sentence wants "A and B", and it gives no way for the
    surrounding verb to agree with the list.
    """
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return f"{', '.join(names[:-1])} and {names[-1]}"


def plural(names: Sequence[str]) -> bool:
    """Whether a list needs a plural verb, for the sentence around it."""
    return len(names) != 1
