"""Unit tests for Appendix C of the FTSE Nareit capped ground rules.

Every case here is hand-computable, because each stage of Appendix C is one
closed-form step: stage 2 is a pin-and-lift, stage 3 is one proportional
scaling of the top capping group onto 45%, and stage 4 is a pin-and-lift at
4.5%.  The derivations are written out in the comments, so a failure names
the sentence of the appendix it disagrees with rather than a number.

The arithmetic is chosen to come out exact where it can.  ``0.30/0.28/0.26``
against sixteen equal tails, for instance, lands the revaluated group on
0.15 apiece with no rounding at all, which makes the assertion about
footnote * a statement about the rule and not about float behaviour.
"""

import pytest

from capengine.errors import CappingInputError, InfeasibleCapError
from capengine.invariants import (
    aggregate_within,
    factors_reproduce_weights,
    factors_valid,
    respects_cap,
    sums_to_one,
)
from capengine.nareit import (
    GROUP_AGGREGATE_CAP,
    GROUP_ENTRY_THRESHOLD,
    INDIVIDUAL_CAP,
    RESERVE_AGGREGATE_CAP,
    RESERVE_CAP,
    RESIDUAL_CAP,
    REVALUATION_TRIGGER,
    cap_nareit,
)
from capengine.schemes import EPS


def flat(count: int, mass: float, prefix: str = "S") -> dict[str, float]:
    """``count`` equally weighted names holding ``mass`` of the index."""
    return {f"{prefix}{index:02d}": mass / count for index in range(count)}


def check(result_weights: dict[str, float]) -> None:
    """Every run's output is a distribution, whatever the appendix decided."""
    assert not sums_to_one(result_weights, tol=len(result_weights) * EPS)


def test_the_published_levels_of_appendix_c() -> None:
    """The five numbers the appendix states, each from its own sentence.

    Stage one: "capped at 3%" and "may not exceed 30% of the index".  Stage
    two: "No individual company in the index can be greater than 22.5%".
    Stage three: "an aggregate weight of 45% in the index", the "less than
    5%" stop test, and the 4.5% floor.  Stage four caps at that same 4.5%.
    """
    assert (RESERVE_CAP, RESERVE_AGGREGATE_CAP) == (0.03, 0.30)
    assert INDIVIDUAL_CAP == 0.225
    assert (GROUP_AGGREGATE_CAP, GROUP_ENTRY_THRESHOLD) == (0.45, 0.05)
    assert RESIDUAL_CAP == 0.045
    assert REVALUATION_TRIGGER == 2


def test_no_further_capping_when_the_groups_lowest_member_is_under_five() -> None:
    """Stage three: "If the lowest-ranked company in the top capping group is
    less than 5%, no further capping is needed."

    A 0.22 / B 0.20 / twenty at 0.029.  Accumulated weight passes 45% at the
    fourth name (0.22, 0.42, 0.449, 0.478), so the top capping group is
    A, B and two of the tail, and its lowest-ranked member is 0.029.  The
    test fires and the vector is published untouched.

    That test is exactly the appendix's own objective, which is why it can
    stop the procedure: with the group's last member under 5%, every company
    over 5% sits in a strict prefix of the group, and a strict prefix
    accumulates to no more than 45% by the way the group was chosen.
    """
    weights = {"A": 0.22, "B": 0.20} | flat(20, 0.58)
    result = cap_nareit(weights)

    assert result.weights == weights
    assert set(result.factors.values()) == {1.0}
    assert result.iterations == 0
    assert "target met" in result.trace[-1]


def test_stage_two_caps_a_company_over_the_individual_limit() -> None:
    """Stage two: "A company with a weight greater than 22.5% is capped at
    22.5% capping weight."

    A 0.30 / B 0.10 / eighteen at 0.6/18.  A is pinned at 0.225, freeing
    0.075 onto the 0.70 that is still free, a lift of 0.775/0.70 = 31/28:
    B lands on 0.10 x 31/28 = 0.110714... and the tail on 1/30 x 31/28.
    Accumulated weight then passes 45% at the sixth name and the group's
    lowest member is a tail name at 0.0369, so stage three stops.

    A's capping factor is not 0.225/0.30.  Redistribution lifted the free
    names, so the shared denominator absorbs part of the cut:
    c = 0.225 x (0.70/0.775) / 0.30 = 0.677419...
    """
    weights = {"A": 0.30, "B": 0.10} | flat(18, 0.60)
    result = cap_nareit(weights)

    assert result.weights["A"] == pytest.approx(0.225)
    assert result.weights["B"] == pytest.approx(0.10 * 31 / 28)
    assert result.weights["S00"] == pytest.approx(0.60 / 18 * 31 / 28)
    assert result.factors["A"] == pytest.approx(0.225 * (0.70 / 0.775) / 0.30)
    assert result.factors["B"] == 1.0
    assert result.iterations == 1
    check(result.weights)


def test_stage_three_caps_the_top_group_proportionately() -> None:
    """Stage three: "proportionately cap the uncapped companies in the top
    capping group such that top capping group has an aggregate weight of 45%
    in the index."

    A 0.20 / B 0.15 / C 0.12 / thirteen at 0.53/13.  Accumulated weight is
    0.20, 0.35, 0.47, so the group is A, B, C and its lowest member is 0.12,
    which is not under 5%.  Nothing was capped at 22.5%, so all three are
    scaled by 0.45/0.47 and the 0.53 outside is lifted to 0.55.

    "Proportionately" is the whole assertion: all three share one capping
    factor, 0.45/0.47 x 0.53/0.55, because a proportional cap multiplies
    them by a common number.  A rule that pinned them at levels instead
    would give three different factors, and that is what separates this
    from stages 2 and 4.
    """
    weights = {"A": 0.20, "B": 0.15, "C": 0.12} | flat(13, 0.53)
    result = cap_nareit(weights)

    assert result.weights["A"] == pytest.approx(0.20 * 0.45 / 0.47)
    assert result.weights["B"] == pytest.approx(0.15 * 0.45 / 0.47)
    assert result.weights["C"] == pytest.approx(0.12 * 0.45 / 0.47)
    assert result.weights["S00"] == pytest.approx(0.55 / 13)

    shared = (0.45 / 0.47) * (0.53 / 0.55)
    for name in ("A", "B", "C"):
        assert result.factors[name] == pytest.approx(shared)
    assert result.factors["S00"] == 1.0
    check(result.weights)


def test_stage_four_caps_a_company_below_the_group() -> None:
    """Stage four: "If the individual weights of the remaining lower ranking
    uncapped companies are greater than 4.5%, they will be capped at 4.5%."

    A 0.20 / B 0.15 / C 0.12 / D 0.06 / twelve at 0.47/12.  The group is
    still A, B, C (accumulated 0.47), so D stays outside it and is lifted
    with the rest by 0.55/0.53, to 0.0623.  That breaches 4.5%, so stage
    four pins D at 0.045 and re-lifts the twelve onto 0.505.

    D is pinned at a level, not scaled, so its factor is
    0.045 x (0.47/0.505) / 0.06 -- unrelated to the group's shared factor.
    """
    weights = {"A": 0.20, "B": 0.15, "C": 0.12, "D": 0.06} | flat(12, 0.47)
    result = cap_nareit(weights)

    assert result.weights["A"] == pytest.approx(0.20 * 0.45 / 0.47)
    assert result.weights["D"] == pytest.approx(0.045)
    assert result.weights["S00"] == pytest.approx(0.505 / 12)
    assert result.factors["D"] == pytest.approx(0.045 * (0.47 / 0.505) / 0.06)
    assert result.factors["S00"] == 1.0
    check(result.weights)


def test_a_company_capped_at_twenty_two_five_is_not_capped_further() -> None:
    """Footnote **: "Companies capped at 22.5% will not be capped further."

    A 0.30 / B 0.15 / C 0.12 / thirteen at 0.43/13.  Stage two pins A at
    0.225 and lifts everything else by 31/28, putting B on 0.166071 and C on
    0.132857.  Accumulated weight is 0.225, 0.391071, 0.523929, so the group
    is A, B, C.

    A holds its 0.225, so B and C alone carry the group down to 45%: they
    share 0.45 - 0.225 = 0.225 against their own 0.27 x 31/28, a scale of
    6.3/8.37 = 0.833333..., which lands them exactly on 0.125 and 0.10.

    The signature of footnote ** is in the factors: B and C share one
    (they were scaled together) and A's is lower (it was pinned earlier and
    then sat still while everything else was lifted).
    """
    weights = {"A": 0.30, "B": 0.15, "C": 0.12} | flat(13, 0.43)
    result = cap_nareit(weights)

    assert result.weights["A"] == pytest.approx(0.225)
    assert result.weights["B"] == pytest.approx(0.125)
    assert result.weights["C"] == pytest.approx(0.10)
    assert result.weights["S00"] == pytest.approx(0.55 / 13)

    assert result.factors["A"] == pytest.approx(0.225 * (0.43 / 0.55) / 0.30)
    assert result.factors["B"] == pytest.approx(result.factors["C"])
    assert result.factors["A"] < result.factors["B"]
    check(result.weights)


def test_the_four_and_a_half_floor_lifts_a_member_off_the_proportional_cap() -> None:
    """Stage three: "If the result of this round of capping causes any issues
    in the top capping group to fall below 4.5%, the weights of those
    companies will be capped at 4.5%."

    A 0.30 / B 0.28 / C 0.06 / fifteen at 0.36/15.  Stage two pins A and B at
    0.225 apiece, freeing 0.13 onto the 0.42 still free -- a lift of
    0.55/0.42 -- which puts C on 0.0785714.  Accumulated weight is 0.225,
    0.45, 0.528571: 0.45 is not *greater than* 45%, so C joins the group.

    A and B are not capped further, and they already hold the whole 45%, so
    C's proportional share of what is left is 0.  The floor catches it and
    sets it to 4.5%, which is the one place in the appendix where a
    company's weight comes off a computed level and onto a fixed one.

    The group therefore closes at 49.5%, over the 45% it was aimed at, and
    the appendix accepts that: the floor sentence has no re-proportioning
    step after it.  The published objective still holds, because the floor
    puts C at 4.5% -- under the 5% threshold the objective is written
    against -- so the companies over 5% are A and B, and they total exactly
    45%.
    """
    weights = {"A": 0.30, "B": 0.28, "C": 0.06} | flat(15, 0.36)
    result = cap_nareit(weights)

    assert result.weights["A"] == pytest.approx(0.225)
    assert result.weights["B"] == pytest.approx(0.225)
    assert result.weights["C"] == pytest.approx(0.045)
    assert result.weights["S00"] == pytest.approx(0.505 / 15)

    group = result.weights["A"] + result.weights["B"] + result.weights["C"]
    assert group == pytest.approx(0.495)
    assert not aggregate_within(
        result.weights, GROUP_ENTRY_THRESHOLD, GROUP_AGGREGATE_CAP, EPS
    )
    assert "target met" in result.trace[-1]
    check(result.weights)


def test_the_floor_does_not_put_a_capping_factor_above_one() -> None:
    """The floor lifts a company off its proportional weight, not off its own.

    Worth its own test because the direction is not obvious: setting a
    company's weight *up* to 4.5% looks like the move that invents weight and
    breaks the ``(0, 1]`` factor convention, the way MSCI's assignment to a
    limit does (DECISIONS.md section 13).  It cannot, and the stop test is
    why -- stage three only runs when the group's lowest-ranked member is at
    least 5%, so every member enters the floor above it, and 4.5% is a cut
    for all of them.  See DECISIONS.md section 30.
    """
    weights = {"A": 0.30, "B": 0.28, "C": 0.06} | flat(15, 0.36)
    result = cap_nareit(weights)

    assert not factors_valid(result.factors)
    assert result.factors["C"] < 1.0
    assert not factors_reproduce_weights(
        weights, result.factors, result.weights, tol=1e-12
    )


def test_more_than_two_companies_at_the_cap_revaluates_the_capping_weight() -> None:
    """Footnote *: "In the case more than two companies require 22.5%
    capping, then the top capping weight will be revaluated."

    A 0.30 / B 0.28 / C 0.26 / sixteen at 0.01.  Stage two pins all three at
    0.225, so they hold 67.5% between them.  The top capping group is exactly
    those three -- two of them accumulate to 45.0%, which is not *greater
    than* 45% -- and under footnote ** alone none of them could be capped
    further, leaving the group stuck at 67.5% against a 45% target.

    Footnote * is the way out, and DECISIONS.md section 28 reads it as the
    22.5% capping weight itself being revaluated for the group: the three are
    scaled proportionately like any other group members, onto 0.15 apiece.
    The appendix's objective is met in full, which is the reason for reading
    the footnote this way rather than as a licence to publish 67.5%.
    """
    weights = {"A": 0.30, "B": 0.28, "C": 0.26} | flat(16, 0.16)
    result = cap_nareit(weights)

    assert result.weights["A"] == pytest.approx(0.15)
    assert result.weights["B"] == pytest.approx(0.15)
    assert result.weights["C"] == pytest.approx(0.15)
    assert result.weights["S00"] == pytest.approx(0.55 / 16)
    assert any("revaluat" in line for line in result.trace)
    assert "target met" in result.trace[-1]
    check(result.weights)


def test_exactly_two_companies_at_the_cap_do_not_revaluate() -> None:
    """The footnote says "more than two", and two is not more than two.

    The boundary is not arbitrary.  Two companies at 22.5% accumulate to
    exactly 45%, which the group's aggregate target can still accommodate;
    three accumulate to 67.5%, which it cannot under any capping of the
    others.  The trigger is therefore exactly the point where footnote **
    makes stage three unreachable.
    """
    result = cap_nareit({"A": 0.30, "B": 0.28, "C": 0.06} | flat(15, 0.36))

    assert result.weights["A"] == pytest.approx(0.225)
    assert result.weights["B"] == pytest.approx(0.225)
    assert not any("revaluat" in line for line in result.trace)


def test_a_company_left_at_the_cap_outside_the_group_misses_the_objective() -> None:
    """Four companies at 22.5% is the one shape that publishes a breach.

    The top capping group is always the top three when the cap bites that
    often, so a fourth company capped at 22.5% sits *outside* the group.
    Stage four caps "the remaining lower ranking uncapped companies", and
    footnote ** says a company capped at 22.5% is not capped further, so the
    fourth keeps its 22.5% and the companies over 5% total 67.5%.

    The appendix has no sentence that resolves this, so the engine publishes
    it and says so rather than inventing a further stage (DECISIONS.md
    section 28).  The last trace line is the caller's warning.

    A 0.24 / B 0.235 / C 0.23 / D 0.228 / ten at 0.0067.  All four cap to
    22.5%, the revaluation takes the top three to 0.15 apiece, and D keeps
    22.5% outside the group: the companies over 5% total 67.5%.
    """
    weights = {"A": 0.24, "B": 0.235, "C": 0.23, "D": 0.228} | flat(10, 0.067)
    result = cap_nareit(weights)

    assert result.weights["A"] == pytest.approx(0.15)
    assert result.weights["D"] == pytest.approx(0.225)
    assert result.weights["S00"] == pytest.approx(0.325 / 10)
    assert "target NOT met" in result.trace[-1]
    check(result.weights)


def test_reserve_list_additions_are_capped_at_three_percent_and_pinned() -> None:
    """Stage one: "If stocks from reserve lists are to be added, the weight of
    these stocks will be capped at 3% and its weight is retained."

    R1 0.10 / A 0.20 / B 0.15 / C 0.12 / thirteen at 0.43/13, with R1 drawn
    from the reserve list.  R1 is cut to 0.03 and the freed 0.07 lifts the
    other 0.90 by 0.97/0.90.

    "Its weight is retained" is read as pinning (DECISIONS.md section 27):
    R1 holds 0.03 through stages 2 to 4 and takes no part in any later
    redistribution.  Stage three still lands its group on exactly 45% --
    proportional capping is scale-free, so A, B and C finish where they
    would have without the reserve stock -- and the tail carries 0.52 rather
    than 0.55 because R1's 0.03 is held out of it.
    """
    weights = {"R1": 0.10, "A": 0.20, "B": 0.15, "C": 0.12} | flat(13, 0.43)
    result = cap_nareit(weights, reserve_list={"R1"})

    assert result.weights["R1"] == pytest.approx(0.03)
    assert result.weights["A"] == pytest.approx(0.20 * 0.45 / 0.47)
    assert result.weights["S00"] == pytest.approx(0.52 / 13)
    assert result.factors["R1"] == pytest.approx(0.03 * (0.43 / 0.52) / 0.10)
    assert result.factors["S00"] == 1.0
    check(result.weights)


def test_the_reserve_block_is_scaled_back_to_thirty_percent() -> None:
    """Stage one: "The combined weight of the stocks drawn from the reserve
    lists may not exceed 30% of the index."

    Eleven reserve stocks at 0.05 each and thirty others at 0.015.  Each
    reserve stock caps to 3%, but eleven of them total 33%, over the 30%
    ceiling, so the block is scaled proportionately onto 30% and each lands
    on 30/11 = 2.7273% (DECISIONS.md section 27).  The 0.25 that frees lifts
    the others from 0.45 to 0.70.

    Stage three then stops -- no company is anywhere near 5% -- so this is
    stage one's arithmetic on its own.
    """
    reserve = flat(11, 0.55, prefix="R")
    weights = reserve | flat(30, 0.45)
    result = cap_nareit(weights, reserve_list=set(reserve))

    assert result.weights["R00"] == pytest.approx(0.30 / 11)
    assert sum(result.weights[name] for name in reserve) == pytest.approx(0.30)
    assert result.weights["S00"] == pytest.approx(0.70 / 30)
    assert result.factors["S00"] == 1.0
    check(result.weights)


def test_a_reserve_stock_already_under_three_percent_is_pinned_not_cut() -> None:
    """"Capped at 3%" cuts a stock above 3% and leaves one below it alone.

    The pinning still happens -- that is what "its weight is retained" buys
    -- so the stock does not float up when stage 3 or 4 redistributes.  Here
    the group's cap frees weight onto the tail, and the reserve stock is not
    part of the tail.
    """
    weights = {"R1": 0.02, "A": 0.20, "B": 0.15, "C": 0.12} | flat(13, 0.51)
    result = cap_nareit(weights, reserve_list={"R1"})

    assert result.weights["R1"] == pytest.approx(0.02)
    assert result.factors["R1"] < 1.0


def test_a_reserve_name_absent_from_the_index_is_rejected() -> None:
    """The argument is the stocks *drawn* from the reserve list, not the list.

    A name in the argument that is not in the index means the caller and the
    engine disagree about what was added, and the quiet reading -- ignore it
    -- is the one that publishes an index whose reserve block was never
    capped.
    """
    with pytest.raises(CappingInputError, match="ZZZ"):
        cap_nareit({"A": 0.6, "B": 0.4}, reserve_list={"ZZZ"})


def test_too_few_companies_outside_the_group_is_infeasible() -> None:
    """Stage four cannot carry ``1 - 45%`` at 4.5% a company.

    A 0.20 / B 0.15 / C 0.12 with only twelve names outside the group: they
    have to hold 0.55 between them at no more than 0.045 each, which tops out
    at 0.54.  Thirteen is the smallest tail that works, and the message says
    so rather than leaving the redistribution loop to spin.
    """
    weights = {"A": 0.20, "B": 0.15, "C": 0.12} | flat(12, 0.53)
    with pytest.raises(InfeasibleCapError, match="0.045"):
        cap_nareit(weights)


def test_the_weight_vector_is_validated_before_anything_else() -> None:
    """Delegated to ``_engine.validate_weight_vector``, same as every engine."""
    with pytest.raises(CappingInputError, match="no constituents"):
        cap_nareit({})
    with pytest.raises(CappingInputError, match="positive"):
        cap_nareit({"A": 0.5, "B": -0.5, "C": 1.0})
    with pytest.raises(CappingInputError, match="percentages"):
        cap_nareit({"A": 60.0, "B": 40.0})


def test_the_trace_records_one_line_per_stage() -> None:
    """Four stages in, four stages named, plus the outcome.

    The stage-2 line's *count* is pinned here because
    ``test_nareit_properties.py`` reads it back off the trace: footnote *
    tests that count, and the revaluation then moves the capped companies off
    22.5%, so the output weights no longer carry it.
    """
    weights = {"A": 0.20, "B": 0.15, "C": 0.12, "D": 0.06} | flat(12, 0.47)
    trace = cap_nareit(weights).trace

    assert trace[0].startswith("stage 1: no reserve-list additions")
    assert "stage 2: 0 company/companies capped at 0.225" in trace
    assert any(line.startswith("stage 3: top capping group") for line in trace)
    assert any(line.startswith("stage 4 iter 1: capped D") for line in trace)
    assert trace[-1].startswith("result: target met")


def test_the_result_satisfies_the_published_objective() -> None:
    """Appendix C: "The objective of capping ... is to achieve no greater than
    22.5% cap in any stock and all stocks above 5% to not exceed 45%."

    Asserted here on a full run through all four stages, with both halves
    checked by the shared invariants rather than by hand, so the engine and
    the audit agree on what the objective means.
    """
    weights = {"A": 0.20, "B": 0.15, "C": 0.12, "D": 0.06} | flat(12, 0.47)
    result = cap_nareit(weights)

    assert not respects_cap(result.weights, INDIVIDUAL_CAP, EPS)
    assert not aggregate_within(
        result.weights, GROUP_ENTRY_THRESHOLD, GROUP_AGGREGATE_CAP, EPS
    )
    assert not factors_valid(result.factors)
    assert not factors_reproduce_weights(
        weights, result.factors, result.weights, tol=1e-12
    )
