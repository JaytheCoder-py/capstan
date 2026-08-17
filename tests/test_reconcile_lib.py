"""Tests for the reconciliation's computation helpers.

Offline by construction: every input here is a literal, and the helpers
themselves never read a file or a clock.  The run against the real holdings
lives in ``tools/reconcile.py`` and its output is committed as
``docs/reconciliation.md``.

The fixtures are synthetic and small enough to check by hand, because these
helpers are what the reconciliation's headline numbers are made of.  A helper
that quietly reports one significant figure too many would flatter the result
in exactly the place the measurement is supposed to be honest.
"""

import math
from datetime import date

import pytest
from reconcile_lib import (
    RATIO_CEILING_FIGURES,
    ReconciliationError,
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
    relative_return_for_weight,
    rescaled,
    separation,
    shares_at_prices,
    significant_figures_agreed,
    third_friday,
    weekday_sessions_between,
)

from capengine.holdings import Holding


def holding(ticker: str, market_value: float, price: float = 10.0) -> Holding:
    """One equity row with just the columns the reconciliation reads."""
    return Holding(
        ticker=ticker,
        name=f"{ticker} INC",
        sector="Real Estate",
        asset_class="Equity",
        weight_pct=0.0,
        market_value=market_value,
        quantity=market_value / price,
        raw={"Price": f"{price:.2f}"},
    )


def tail(mass: float, count: int) -> dict[str, float]:
    """``count`` equal names holding ``mass``, each well under any threshold."""
    return {f"T{index:02d}": mass / count for index in range(count)}


def cash(ticker: str, market_value: float) -> Holding:
    """A non-equity row, which every weight basis has to drop."""
    return Holding(
        ticker=ticker,
        name="CASH",
        sector="Cash",
        asset_class="Cash",
        weight_pct=0.0,
        market_value=market_value,
        quantity=None,
        raw={},
    )


# --- weight basis -----------------------------------------------------------


def test_market_value_weights_normalise_over_the_equity_rows() -> None:
    """The reconciliation's weight basis is Market Value, not Weight (%).

    Not a preference: the published ``Weight (%)`` column is rounded to two
    decimal places, so a 3% holding carries three significant figures and a
    0.10% holding carries two.  The measurement this feeds is aimed at four,
    which is below the resolution of that column and above the resolution of
    nothing else in the file.  ``Market Value`` is published to the cent on
    positions in the tens of millions, so it carries nine or ten.
    """
    records = [holding("A", 60.0), holding("B", 40.0), cash("USD", 10.0)]
    assert market_value_weights(records) == {"A": 0.6, "B": 0.4}


def test_market_value_weights_sum_a_companys_share_lines() -> None:
    """A fund can hold two lines of one issue; REM holds two of ABR.

    Summed here rather than left as two constituents, for the reason guide
    rule 3.2.1 gives: the capping rules are written about companies.
    """
    assert market_value_weights(
        [holding("ABR", 30.0), holding("X", 50.0), holding("ABR", 20.0)]
    ) == {"ABR": 0.5, "X": 0.5}


def test_market_value_weights_drop_the_placeholder_ticker() -> None:
    """``-`` is the publisher's "no value", not a company identifier.

    USRT carries such a row for NexPoint Diversified on two of the three
    fixture dates.  Keying by it would invent a constituent, and two such rows
    would silently collide into one -- which is exactly the reasoning
    ``holdings.weights_from_holdings`` records for the same case, so the two
    weight bases agree about what a constituent is.
    """
    records = [holding("A", 60.0), holding("B", 40.0), holding("-", 0.0)]
    assert market_value_weights(records) == {"A": 0.6, "B": 0.4}


def test_placeholder_share_measures_what_the_drop_costs() -> None:
    """A placeholder row can carry real money, so the drop is not free.

    USRT files a "NEXPOINT DIVERSIFIED CASH ACCRUAL" line under ``-`` with
    twelve thousand dollars on it.  It is not a constituent and must not be
    keyed by ``-``, but dropping index value silently is the one thing a
    measurement aimed at four significant figures cannot afford, so the amount
    is computed and published beside the results.
    """
    records = [holding("A", 60.0), holding("B", 39.0), holding("-", 1.0)]
    assert market_value_weights(records) == {
        "A": pytest.approx(0.60 / 0.99),
        "B": pytest.approx(0.39 / 0.99),
    }
    assert placeholder_share(records) == pytest.approx(0.01)
    assert placeholder_share([holding("A", 1.0)]) == 0.0


def test_market_value_weights_reject_a_file_with_nothing_to_weigh() -> None:
    """An empty or valueless equity block is a parse break, not a flat index."""
    with pytest.raises(ReconciliationError, match="no equity rows"):
        market_value_weights([cash("USD", 10.0)])
    with pytest.raises(ReconciliationError, match="positive"):
        market_value_weights([holding("A", 0.0)])


# --- proxy construction -----------------------------------------------------


def test_the_proxy_restricts_the_parent_and_renormalises() -> None:
    """The uncapped proxy: parent weights over the capped index's names.

    The parent is uncapped, so the ratio of two of its names is the ratio of
    their float market caps; restricting to a subset and renormalising keeps
    every one of those ratios and just changes the denominator.
    """
    parent = {"A": 0.5, "B": 0.3, "C": 0.2}
    assert proxy_weights(parent, ["A", "B"]) == {
        "A": pytest.approx(0.625),
        "B": pytest.approx(0.375),
    }


def test_the_proxy_refuses_a_name_the_parent_does_not_hold() -> None:
    """Containment is the assumption the whole construction rests on.

    If the capped index holds a company the parent does not, the parent is not
    a superset and the restricted vector is not that company's uncapped
    weight.  Dropping the name would leave a proxy that looks fine and is
    wrong, so it is refused instead.
    """
    with pytest.raises(ReconciliationError, match="ZZZ"):
        proxy_weights({"A": 1.0}, ["A", "ZZZ"])


def test_the_proxy_preserves_the_parents_internal_ratios() -> None:
    """Restated as the property, because it is what makes the proxy usable."""
    parent = {"A": 0.4, "B": 0.3, "C": 0.2, "D": 0.1}
    proxy = proxy_weights(parent, ["A", "C", "D"])
    assert proxy["A"] / proxy["C"] == pytest.approx(parent["A"] / parent["C"])


# --- implied ratios and the anchor ------------------------------------------


def test_implied_ratios_divide_published_by_proxy() -> None:
    """``R_i = published_i / proxy_i``, which is ``c_i`` times a constant.

    Both vectors are renormalised, so the common denominator survives as one
    factor shared by every name: ``R_i = c_i x (sum m / sum c m)``.  That
    constant is what the anchor removes.
    """
    ratios = implied_ratios({"A": 0.6, "B": 0.4}, {"A": 0.5, "B": 0.5})
    assert ratios == {"A": pytest.approx(1.2), "B": pytest.approx(0.8)}


def test_implied_ratios_require_the_same_names_on_both_sides() -> None:
    """A missing name means the two vectors describe different indices."""
    with pytest.raises(ReconciliationError, match="B"):
        implied_ratios({"A": 0.6, "B": 0.4}, {"A": 1.0})


def test_the_anchor_is_the_median_ratio_over_the_uncapped_names() -> None:
    """The uncapped names all carry ``c = 1``, so they share one ratio.

    Estimated by the median rather than by a mean.  The model says the free
    ratios are one number; what the published files add to it is per-name
    replication discretion, which is bounded for a large position and is not
    for a 0.03% one.  A median is a location estimator for a spike with a
    tail; a mean is pulled by the tail by construction, which is why the
    reconciliation reports both and says how far apart they land.
    """
    ratios = {"A": 1.03, "B": 1.031, "C": 1.032, "D": 0.5, "E": 0.80}
    assert anchor_ratio(ratios, ["A", "B", "C", "D"]) == pytest.approx(1.0305)


def test_the_mass_weighted_anchor_is_the_free_blocks_own_lift() -> None:
    """The other estimator: ``sum published / sum proxy`` over the free names.

    Exact when the model holds with no noise at all -- every free name
    satisfies ``published = K x proxy``, so the sums satisfy it too -- and so
    the natural thing to quote beside the median.  It is reported because it
    is the one that moves when a small name misbehaves, and the gap between
    the two is the reconciliation's own sensitivity estimate.
    """
    published = {"A": 0.4, "B": 0.2, "C": 0.4}
    proxy = {"A": 0.38, "B": 0.19, "C": 0.43}
    assert mass_weighted_anchor(published, proxy, ["A", "B"]) == pytest.approx(
        0.6 / 0.57
    )


def test_the_anchor_needs_at_least_one_uncapped_name() -> None:
    """With every name capped there is no ``c = 1`` to anchor on."""
    with pytest.raises(ReconciliationError, match="no uncapped"):
        anchor_ratio({"A": 1.0}, [])


# --- significant-figure agreement -------------------------------------------


def test_significant_figures_count_the_leading_digits_that_match() -> None:
    """``floor(-log10(relative difference))``, floored at zero.

    Conservative at the boundary on purpose: two numbers differing by
    1.0999e-4 are reported as agreeing to three figures, not four.  A
    measurement that rounds its own precision up is not a measurement.
    """
    assert significant_figures_agreed(1.0, 1.0) == RATIO_CEILING_FIGURES
    assert significant_figures_agreed(1.0, 1.00001) == 5
    assert significant_figures_agreed(1.0, 1.0001) == 4
    assert significant_figures_agreed(1.0, 1.00011) == 3
    assert significant_figures_agreed(1.031082, 1.031081) == 6
    assert significant_figures_agreed(1.0, 1.5) == 0
    assert significant_figures_agreed(1.0, 100.0) == 0


def test_significant_figures_are_symmetric() -> None:
    """The relative difference is taken against the larger of the two.

    So the answer does not depend on which vector is called the measurement
    and which the reference -- there is no privileged side here, since both
    are computed from published files.
    """
    for first, second in ((1.0, 1.0001), (0.8, 0.79), (1.05, 1.0501)):
        assert significant_figures_agreed(first, second) == significant_figures_agreed(
            second, first
        )


def test_significant_figures_reject_a_non_positive_ratio() -> None:
    """Every quantity compared here is a weight ratio, which is positive.

    A zero or negative one means the construction broke upstream, and
    reporting "0 significant figures" would bury that as a bad measurement
    rather than a broken one.
    """
    with pytest.raises(ReconciliationError, match="positive"):
        significant_figures_agreed(1.0, 0.0)
    with pytest.raises(ReconciliationError, match="positive"):
        significant_figures_agreed(-1.0, 1.0)


# --- drift quantification ---------------------------------------------------


def test_the_relative_return_that_moves_a_weight_from_one_level_to_another() -> None:
    """How far a company had to outrun the index to explain a breach.

    A company at weight ``w`` whose price outruns the rest of the index by
    ``g`` finishes at ``w g / (w g + 1 - w)``; inverting gives
    ``g = w'(1-w) / (w(1-w'))``.  A capping cap of 22.5% observed at 22.92%
    needs 2.42%, not the 1.87% the raw ratio of the two weights suggests --
    the difference is the renormalisation, and it is the whole reason this is
    a helper rather than a division.
    """
    assert relative_return_for_weight(0.225, 0.2292) == pytest.approx(
        1.024218, rel=1e-6
    )
    assert relative_return_for_weight(0.30, 0.30) == 1.0


def test_the_relative_return_inverts_an_actual_price_move() -> None:
    """The round trip, on a vector where the answer is known by construction.

    B's price is moved 8% against a flat rest-of-index and the vector is
    renormalised; the helper is handed only the before and after weights and
    has to recover the 8%.
    """
    before = {"A": 0.5, "B": 0.3, "C": 0.2}
    moved = {"A": 0.5, "B": 0.3 * 1.08, "C": 0.2}
    total = sum(moved.values())
    after = {name: value / total for name, value in moved.items()}

    assert relative_return_for_weight(before["B"], after["B"]) == pytest.approx(1.08)


def test_the_relative_return_rejects_a_weight_outside_zero_to_one() -> None:
    """A whole-index or empty holding has no rest-of-index to outrun."""
    with pytest.raises(ReconciliationError, match="strictly between"):
        relative_return_for_weight(1.0, 0.5)
    with pytest.raises(ReconciliationError, match="strictly between"):
        relative_return_for_weight(0.5, 0.0)


# --- the review calendar ----------------------------------------------------


def test_the_capping_snapshot_is_the_first_friday_of_the_review_month() -> None:
    """Appendix C: "Prices from the close of business on the first Friday in
    March, June, September and December will be used."
    """
    assert first_friday(2025, 12) == date(2025, 12, 5)
    assert first_friday(2026, 3) == date(2026, 3, 6)
    assert first_friday(2026, 6) == date(2026, 6, 5)
    # A month opening on a Friday: the first Friday is the 1st.
    assert first_friday(2026, 5) == date(2026, 5, 1)


def test_the_factors_take_effect_after_the_third_friday() -> None:
    """Appendix C: "The capping factors will be effective after the COB on the
    third Friday in March, June, September and December."
    """
    assert third_friday(2025, 12) == date(2025, 12, 19)
    assert third_friday(2026, 3) == date(2026, 3, 20)
    assert third_friday(2026, 6) == date(2026, 6, 19)
    assert third_friday(2026, 5) == date(2026, 5, 15)


def test_weekday_sessions_count_the_days_the_prices_could_move() -> None:
    """Sessions after ``start`` up to and including ``end``.

    Weekdays only, and exchange holidays are *not* netted out -- the helper
    has no calendar and does not pretend to.  The count is therefore an upper
    bound on the sessions in the window, which is the conservative direction:
    it makes the per-session drift the reconciliation quotes a lower bound.
    """
    assert weekday_sessions_between(date(2025, 12, 5), date(2025, 12, 22)) == 11
    assert weekday_sessions_between(date(2026, 3, 6), date(2026, 3, 23)) == 11
    assert weekday_sessions_between(date(2025, 12, 5), date(2025, 12, 5)) == 0
    assert weekday_sessions_between(date(2025, 12, 5), date(2025, 12, 8)) == 1


def test_weekday_sessions_reject_a_backwards_window() -> None:
    with pytest.raises(ReconciliationError, match="before"):
        weekday_sessions_between(date(2026, 1, 5), date(2026, 1, 1))


# --- hypothesis-testing helpers ---------------------------------------------


def test_duplicate_tickers_reports_the_companies_with_more_than_one_line() -> None:
    """The share-line hypothesis, made checkable.

    A company held on two lines is one company to the capping rules and two
    rows in the file, and leaving them apart would put a distorted weight on
    both.  This is how the reconciliation rules that in or out per file.
    """
    records = [holding("A", 1.0), holding("B", 1.0), holding("A", 1.0)]
    assert duplicate_tickers(records) == {"A": 2}
    assert duplicate_tickers([holding("A", 1.0)]) == {}


def test_price_disagreements_finds_names_the_two_files_price_differently() -> None:
    """The drift hypothesis, made checkable.

    Two same-date holdings files that carry the same price for a company mean
    the implied ratio contains no price at all: each side is
    ``quantity x price`` over its own total, so the price cancels name by
    name.  Where that holds, price drift between the capping snapshot and the
    holdings date cannot move the ratio, and is excluded as an explanation
    for anything the ratio shows.
    """
    left = [holding("A", 100.0, price=10.0), holding("B", 50.0, price=25.0)]
    same = [holding("A", 200.0, price=10.0), holding("B", 80.0, price=25.0)]
    other = [holding("A", 200.0, price=10.0), holding("B", 80.0, price=25.5)]

    assert price_disagreements(left, same) == []
    assert price_disagreements(left, other) == ["B"]


def test_price_disagreements_ignores_names_only_one_side_holds() -> None:
    """Only the overlap can disagree; the rest is a containment question."""
    left = [holding("A", 100.0, price=10.0)]
    right = [holding("A", 100.0, price=10.0), holding("Z", 10.0, price=3.0)]
    assert price_disagreements(left, right) == []


def test_proportionality_residual_is_zero_for_proportional_vectors() -> None:
    """The renormalisation-basis hypothesis, made checkable.

    Changing which names the proxy is renormalised over multiplies every
    implied ratio by one common constant, so it cannot move one name relative
    to the others.  This measures exactly that: the largest relative
    departure from a common multiple, which is 0 when the two vectors are
    proportional however the constant was chosen.
    """
    first = {"A": 1.0, "B": 2.0, "C": 4.0}
    assert proportionality_residual(first, {"A": 3.0, "B": 6.0, "C": 12.0}) == 0.0

    skewed = {"A": 3.0, "B": 6.0, "C": 12.6}
    assert proportionality_residual(first, skewed) == pytest.approx(0.05)


def test_proportionality_residual_requires_matching_positive_vectors() -> None:
    with pytest.raises(ReconciliationError, match="B"):
        proportionality_residual({"A": 1.0, "B": 1.0}, {"A": 1.0})
    with pytest.raises(ReconciliationError, match="positive"):
        proportionality_residual({"A": 1.0}, {"A": 0.0})


# --- constraint reporting ---------------------------------------------------


def test_individual_standings_report_every_company_over_the_cap() -> None:
    """Appendix C: "no greater than 22.5% cap in any stock".

    A published holdings file is not the vector the capping saw -- it is that
    vector plus eleven sessions of price movement -- so a breach measures
    drift, not a broken rule.  Each standing therefore carries both the
    distance from the limit and the relative outperformance that accounts for
    it.
    """
    weights = {"A": 0.2292, "B": 0.30} | tail(0.4708, 14)
    standings = individual_standings(weights, 0.225)

    assert [standing.name for standing in standings] == ["B", "A"]
    assert all(standing.breached for standing in standings)
    assert standings[1].excess == pytest.approx(0.0042)
    assert standings[1].relative_return == pytest.approx(1.024218, rel=1e-6)


def test_individual_standings_report_the_margin_when_nothing_breaches() -> None:
    """A compliant constraint still has a number, and it is the useful one.

    Reporting only "within" makes the strongest evidence in the whole
    reconciliation unpublishable: how *close* the published index sits to a
    limit it does not breach is what confirms the limit is really 22.5%.  So
    the heaviest company is reported with its margin, and the standing says it
    did not breach rather than the table saying nothing.
    """
    weights = {"A": 0.2246, "B": 0.20} | tail(0.5754, 14)
    standings = individual_standings(weights, 0.225)

    assert [standing.name for standing in standings] == ["A"]
    assert standings[0].breached is False
    assert standings[0].weight == pytest.approx(0.2246)
    assert standings[0].excess == pytest.approx(-0.0004)
    assert standings[0].relative_return is not None
    assert standings[0].relative_return < 1.0


def test_a_weight_exactly_on_the_cap_is_within_it() -> None:
    """DECISIONS.md section 2: capped names land on the cap exactly."""
    standings = individual_standings({"A": 0.225} | tail(0.775, 20), 0.225)
    assert standings[0].breached is False
    assert standings[0].excess == pytest.approx(0.0)


def test_the_aggregate_standing_reports_the_block_whether_or_not_it_breaches() -> None:
    """Appendix C: "all stocks above 5% to not exceed 45%".

    The block breaches as a block, so the block carries the relative return.
    Asserted on both sides of the limit, because the compliant side is the
    one the reconciliation's confirmation of the rule rests on.
    """
    over = {"A": 0.2310, "B": 0.0960, "C": 0.0764, "D": 0.0581} | tail(0.5385, 14)
    breach = aggregate_standing(over, 0.05, 0.45)
    assert breach.breached is True
    assert breach.name == "A, B, C, D"
    assert breach.weight == pytest.approx(0.4615)
    assert breach.excess == pytest.approx(0.0115)

    under = {"A": 0.2144, "B": 0.0960, "C": 0.0764, "D": 0.0581} | tail(0.5551, 14)
    margin = aggregate_standing(under, 0.05, 0.45)
    assert margin.breached is False
    assert margin.weight == pytest.approx(0.4449)
    assert margin.excess == pytest.approx(-0.0051)


def test_the_aggregate_standing_is_within_when_the_block_sits_on_the_limit() -> None:
    """Exactly on the limit is compliant, which rule 4.5's own fixpoint needs."""
    standing = aggregate_standing({"A": 0.45} | tail(0.55, 14), 0.05, 0.45)
    assert standing.breached is False
    assert standing.weight == pytest.approx(0.45)


def test_the_aggregate_standing_handles_an_empty_and_a_total_block() -> None:
    """Two degenerate blocks that have no relative return to report.

    With nothing over the threshold there is no block to move, and with
    everything over it there is no rest-of-index to move against.  Both are
    reported as standings with no relative return rather than crashing the
    document that contains them.
    """
    empty = aggregate_standing(tail(1.0, 40), 0.05, 0.45)
    assert empty.weight == 0.0
    assert empty.breached is False
    assert empty.relative_return is None

    total = aggregate_standing({"A": 0.6, "B": 0.4}, 0.05, 0.45)
    assert total.weight == pytest.approx(1.0)
    assert total.breached is True
    assert total.relative_return is None


# --- capped/uncapped separation ---------------------------------------------


def test_separation_measures_the_gap_between_the_two_groups() -> None:
    """Does the capped set stand apart from the uncapped block, or not?

    The engine's claim to have identified the right companies is only as good
    as the gap between the least-deviating company it capped and the
    most-deviating one it left alone.  Where the two overlap, no threshold
    separates the sets and the claim is not supported -- which is the case on
    one of the three real dates, so this is measured and reported rather than
    asserted in prose.
    """
    implied = {"W": 1.0872, "P": 0.8955, "S": 1.0001, "B": 0.9649}
    result = separation(implied, capped=["W", "P"], uncapped=["S", "B"])

    # The *least*-deviating capped company is W at 8.72%, not P at 10.45%:
    # the gap that matters is the narrowest one the capped set offers.
    assert result.least_capped == "W"
    assert result.least_capped_deviation == pytest.approx(0.0872)
    assert result.largest_uncapped == "B"
    assert result.largest_uncapped_deviation == pytest.approx(0.0351)
    assert result.separated is True


def test_separation_reports_an_overlap_rather_than_hiding_it() -> None:
    """The 2025-12-22 shape: a capped company inside the uncapped spread.

    WELL is capped at 3.78% from the block while BRT is left alone at 5.85%,
    so any threshold admitting WELL admits BRT.  The measurement says so.
    """
    implied = {"WELL": 0.962174, "REST": 1.00001, "BRT": 0.941467}
    result = separation(implied, capped=["WELL"], uncapped=["REST", "BRT"])

    assert result.least_capped == "WELL"
    assert result.largest_uncapped == "BRT"
    assert result.separated is False


def test_separation_needs_both_groups_to_be_non_empty() -> None:
    """With nothing capped, or nothing free, there is no gap to measure."""
    with pytest.raises(ReconciliationError, match="capped"):
        separation({"A": 1.0}, capped=[], uncapped=["A"])
    with pytest.raises(ReconciliationError, match="uncapped"):
        separation({"A": 0.9}, capped=["A"], uncapped=[])


# --- per-name factor rows ---------------------------------------------------


def test_factor_rows_pair_the_recovered_factor_with_the_engine_s() -> None:
    """One row per company: what the fund implies, and what the engine says.

    The implied factor is the ratio divided by the anchor, which is the
    capping factor with the shared constant taken out.  The engine's is
    whatever ``cap_nareit`` returned for the same proxy vector.  The
    significant-figure count is between those two, so a row where the engine
    disagrees reads as a disagreement rather than as a precision claim.
    """
    rows = factor_rows(
        published={"A": 0.5, "B": 0.5},
        proxy={"A": 0.6, "B": 0.4},
        factors={"A": 0.8, "B": 1.0},
        anchor=1.25,
    )

    assert [row.name for row in rows] == ["A", "B"]
    assert rows[0].ratio == pytest.approx(0.5 / 0.6)
    assert rows[0].implied == pytest.approx(0.5 / 0.6 / 1.25)
    assert rows[0].engine == 0.8
    assert rows[0].figures == significant_figures_agreed(0.5 / 0.6 / 1.25, 0.8)
    assert rows[1].implied == pytest.approx(1.0)


def test_factor_rows_are_ordered_by_proxy_weight() -> None:
    """Heaviest first, which is the order the capping stages rank in.

    So the table reads down from the companies the appendix actually acts on
    into the tail it leaves alone, and the capped block is the top of it.
    """
    rows = factor_rows(
        published={"S": 0.1, "L": 0.9},
        proxy={"S": 0.2, "L": 0.8},
        factors={"S": 1.0, "L": 1.0},
        anchor=1.0,
    )
    assert [row.name for row in rows] == ["L", "S"]


def test_significant_figures_ceiling_is_below_float_resolution() -> None:
    """The cap on the reported figure count is not a magic number.

    A double carries about 15.95 decimal digits, so two distinct doubles can
    differ by less than 1e-15 relative and the logarithm would report more
    figures than the type holds.  The ceiling is the last count that is
    meaningful for the arithmetic underneath it.
    """
    assert RATIO_CEILING_FIGURES <= math.floor(-math.log10(2**-52))


# --- the first-Friday capping input -----------------------------------------


def test_quantities_and_prices_read_the_two_columns_the_input_needs() -> None:
    """Appendix C's capping input is share counts at one date, prices at another.

    "The constituents used to calculate capping factors will be indicative
    constituents at the quarterly review.  This will incorporate stocks
    additions/deletions, shares in issue updates and free float adjustments.
    Prices from the close of business on the first Friday ... will be used."

    So the two halves come from two different files, and each is read on its
    own rather than through a market value that has already multiplied them
    together at the wrong date.
    """
    records = [holding("A", 100.0, price=10.0), cash("USD", 5.0)]
    assert quantities(records) == {"A": pytest.approx(10.0)}
    assert closing_prices(records) == {"A": pytest.approx(10.0)}


def test_shares_at_prices_builds_the_capping_input_vector() -> None:
    """Post-review share counts valued at first-Friday prices, renormalised.

    Neither published file carries this vector: the first-Friday file has the
    right prices with the *old* share counts, and the effective-date file has
    the right share counts at the *wrong* prices.  Multiplying across the two
    is the only way to reach what the appendix actually describes.
    """
    weights = shares_at_prices(
        quantities={"A": 100.0, "B": 50.0},
        prices={"A": 3.0, "B": 2.0},
        names=["A", "B"],
    )
    assert weights == {"A": pytest.approx(0.75), "B": pytest.approx(0.25)}


def test_shares_at_prices_refuses_a_name_it_cannot_value() -> None:
    """Refuse, do not drop: a silently omitted constituent moves every weight.

    The caller decides which names to ask for and publishes any it had to
    leave out; what this must not do is quietly renormalise around a gap.
    """
    with pytest.raises(ReconciliationError, match="ZZZ"):
        shares_at_prices({"A": 1.0}, {"A": 1.0, "ZZZ": 1.0}, ["A", "ZZZ"])
    with pytest.raises(ReconciliationError, match="ZZZ"):
        shares_at_prices({"A": 1.0, "ZZZ": 1.0}, {"A": 1.0}, ["A", "ZZZ"])


def test_predicted_weights_apply_factors_to_a_later_uncapped_vector() -> None:
    """A capped index is fixed factors floating on current market values.

    ``w_i = c_i m_i / sum_j c_j m_j`` -- the same formula the factors were
    defined by, run forwards.  This is what makes the comparison anchor-free:
    both sides are normalised weight vectors, so no convention about the
    factors' scale enters it.
    """
    assert predicted_weights({"A": 0.5, "B": 1.0}, {"A": 0.5, "B": 0.5}) == {
        "A": pytest.approx(1 / 3),
        "B": pytest.approx(2 / 3),
    }


def test_the_engine_anchor_needs_no_estimate_from_the_data() -> None:
    """``K = sum(proxy) / sum(factor x proxy)`` -- fixed by the prediction.

    Task 7 had to *estimate* this constant from the uncapped companies,
    because the engine only knew factors up to scale on an effective-date
    input.  With a first-Friday input the engine predicts absolute factors, so
    the constant is computed from the prediction and no degree of freedom is
    fitted to the data at all.
    """
    anchor = engine_anchor({"A": 0.5, "B": 1.0}, {"A": 0.5, "B": 0.5})
    assert anchor == pytest.approx(1.0 / 0.75)


def test_the_weight_and_factor_comparisons_are_the_same_measurement() -> None:
    """Comparing weights and comparing anchored factors agree exactly.

    ``w_pred/w_act = c_pred/c_implied`` identically, because both sides carry
    the same denominator.  Worth pinning: it is why the document can report
    the anchor-free weight comparison as the headline and still publish a
    factor table, without the two disagreeing about how many figures matched.
    """
    proxy = {"A": 0.6, "B": 0.3, "C": 0.1}
    factors = {"A": 0.7, "B": 1.0, "C": 1.0}
    actual = {"A": 0.41, "B": 0.44, "C": 0.15}

    predicted = predicted_weights(factors, proxy)
    anchor = engine_anchor(factors, proxy)
    ratios = implied_ratios(actual, proxy)

    for name in proxy:
        assert significant_figures_agreed(
            predicted[name], actual[name]
        ) == significant_figures_agreed(factors[name], ratios[name] / anchor)


# --- shared-factor agreement and scale-free comparison ----------------------


def test_group_agreement_measures_whether_a_group_shares_one_factor() -> None:
    """A proportional cap gives every member of a group the *same* factor.

    So the question "did these companies get one scaling?" is answered by the
    pairwise agreement of their published factors, and it has to be computed --
    typing a figure count read off a table is how a claim outruns its evidence.
    The worst pair says whether the group is really one group; the best pair
    says which members do share, and names them.
    """
    values = {"W": 0.9578, "P": 0.9082, "V": 0.8731260, "E": 0.8730993}
    result = group_agreement(values, ["W", "P", "V", "E"])

    assert result.minimum == significant_figures_agreed(0.9578, 0.8730993)
    assert result.best_pair == ("V", "E")
    assert result.maximum == significant_figures_agreed(0.8731260, 0.8730993)


def test_group_agreement_needs_at_least_two_members() -> None:
    """One company cannot share a factor with anything."""
    with pytest.raises(ReconciliationError, match="two"):
        group_agreement({"A": 1.0}, ["A"])


def test_normalised_by_median_makes_two_factor_vectors_comparable() -> None:
    """Implied factors are only defined up to scale, so compare on one scale.

    Dividing each vector by its own median over the shared names removes the
    scale without fitting anything to the comparison: the median is a location
    estimator for a spike with a tail (DECISIONS.md §32), and both sides get
    the same treatment.
    """
    values = {"A": 2.0, "B": 4.0, "C": 6.0}
    assert normalised_by_median(values, ["A", "B", "C"]) == {
        "A": pytest.approx(0.5),
        "B": pytest.approx(1.0),
        "C": pytest.approx(1.5),
    }


def test_normalised_by_median_rejects_a_non_positive_centre() -> None:
    with pytest.raises(ReconciliationError, match="positive"):
        normalised_by_median({"A": 0.0}, ["A"])


def test_rescaled_undoes_a_renormalisation_over_a_reduced_name_set() -> None:
    """Weights normalised over a subset overstate every member.

    A vector renormalised over the names that could be priced sums to 1 even
    though the index does not, so every weight in it is inflated by exactly
    ``1 / retained``.  Multiplying back by ``retained`` puts the vector on the
    whole index's scale, which is the scale Appendix C's limits are written
    against.
    """
    assert rescaled({"A": 0.6, "B": 0.4}, 0.99) == {
        "A": pytest.approx(0.594),
        "B": pytest.approx(0.396),
    }
    with pytest.raises(ReconciliationError, match="positive"):
        rescaled({"A": 1.0}, 0.0)


def test_conjoin_builds_an_english_list() -> None:
    """Joined lists in prose need "and", and a verb that agrees with them.

    Trivial, and tested because the ungrammatical version shipped: a
    ``", ".join`` produced "2025-12-22 do not" for a single date and dropped
    the conjunction from every list of two or more.
    """
    assert conjoin(["A"]) == "A"
    assert conjoin(["A", "B"]) == "A and B"
    assert conjoin(["A", "B", "C"]) == "A, B and C"
    assert conjoin([]) == ""


def test_conjoin_reports_whether_its_subject_is_plural() -> None:
    """So the sentence around it can agree with what it actually lists."""
    assert plural(["A"]) is False
    assert plural(["A", "B"]) is True


# --- the company that carries the factor ladder -----------------------------


def test_ladder_carrier_names_the_capped_company_above_the_shared_pair() -> None:
    """The values narrative singles out one company, so the choice is computed.

    Capped, sitting above the factor the best-agreeing pair share, and not the
    company the rebuild puts on the individual cap -- stage two already
    explains that one.  The same call feeds the intra-review table's row
    selection, so the narrative cannot quote share-drift measurements for a
    company the table leaves out.
    """
    carrier = ladder_carrier(
        capped=["W", "P", "V", "E"],
        implied={"W": 1.05, "P": 0.95, "V": 0.91, "E": 0.91},
        rebuilt={"W": 0.225, "P": 0.09, "V": 0.08, "E": 0.06},
        pair=("V", "E"),
        cap=0.225,
    )
    # W sits above the pair too, but the rebuild puts it on the cap.
    assert carrier == "P"


def test_ladder_carrier_prefers_the_company_with_the_widest_gap() -> None:
    """Two qualifiers: the one further above the shared pair carries it."""
    carrier = ladder_carrier(
        capped=["A", "B", "V", "E"],
        implied={"A": 0.94, "B": 0.97, "V": 0.91, "E": 0.91},
        rebuilt={"A": 0.08, "B": 0.07, "V": 0.06, "E": 0.05},
        pair=("V", "E"),
        cap=0.225,
    )
    assert carrier == "B"


def test_ladder_carrier_is_none_when_only_the_pinned_company_is_above() -> None:
    """A company within tolerance of the cap counts as pinned, not a carrier."""
    carrier = ladder_carrier(
        capped=["W", "V", "E"],
        implied={"W": 1.05, "V": 0.91, "E": 0.91},
        rebuilt={"W": 0.2251, "V": 0.08, "E": 0.06},
        pair=("V", "E"),
        cap=0.225,
    )
    assert carrier is None


def test_ladder_carrier_is_none_without_a_shared_pair() -> None:
    """No shared pair means no level to sit above."""
    carrier = ladder_carrier(
        capped=["W"],
        implied={"W": 1.05},
        rebuilt={"W": 0.09},
        pair=None,
        cap=0.225,
    )
    assert carrier is None


def test_ladder_carrier_requires_a_value_for_every_capped_company() -> None:
    """A missing factor is a broken comparison, not a quiet exclusion."""
    with pytest.raises(ReconciliationError, match="Q"):
        ladder_carrier(
            capped=["Q", "V", "E"],
            implied={"V": 0.91, "E": 0.91},
            rebuilt={"V": 0.08, "E": 0.06},
            pair=("V", "E"),
            cap=0.225,
        )
