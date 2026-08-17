"""Tests for the MSCI 10/40 rebalancing algorithm.

The centrepiece is the worked example MSCI publishes in Appendix II, which
is reproduced here as a cited table rather than a vendored document.  It
carries every intermediate the appendix prints, so it pins the whole
procedure — the fixing weight, the proportional allocation, the CCL
overweight and its two reallocation factors — and not just the answer.

Every comparison against the published numbers is made by *rounding* to
the precision MSCI printed, not by a tolerance.  A tolerance loose enough
to absorb a one-decimal-place table would be loose enough to hide a real
error in the fifth.
"""

import pytest

from capengine.errors import CappingInputError, InfeasibleCapError
from capengine.invariants import factors_positive, factors_reproduce_weights
from capengine.msci_10_40 import CCL, CT, ICL, Pivots, cap_at_pivots, cap_msci_10_40
from capengine.schemes import EPS

#: MSCI 10/40 Indexes Methodology (August 2021), Appendix II "Rebalancing
#: Algorithm: Calculations description for each iteration", Figures 2 to 5.
#: Twenty-one group entities, weights in per cent, in the appendix's own
#: rank order.  The columns are the appendix's: the original weight, the
#: weight after the pivots are fixed, the weight after the fixing weight
#: has been allocated proportionally, and the final result after the
#: combined-cap overweight has been reallocated.
#:
#: Figures 2 and 3 print the decimal separator as a comma and Figure 4 as
#: a point; they are the same numbers.
GOLDEN_TABLE = (
    # orig, fixed, allocated, final
    (12.0, 9.0, 9.0, 9.0),
    (8.7, 9.0, 9.0, 9.0),
    (8.6, 8.6, 8.9, 8.2),
    (5.5, 5.5, 5.7, 5.2),
    (4.8, 4.8, 5.0, 4.6),
    (4.7, 4.5, 4.5, 4.5),
    (4.7, 4.5, 4.5, 4.5),
    (4.5, 4.5, 4.5, 4.5),
    (4.4, 4.5, 4.5, 4.5),
    (4.3, 4.5, 4.5, 4.5),
    (4.3, 4.5, 4.5, 4.5),
    (4.2, 4.5, 4.5, 4.5),
    (4.1, 4.5, 4.5, 4.5),
    (4.0, 4.5, 4.5, 4.5),
    (3.9, 3.9, 4.0, 4.3),
    (3.0, 3.0, 3.1, 3.3),
    (3.0, 3.0, 3.1, 3.3),
    (2.9, 2.9, 3.0, 3.2),
    (2.9, 2.9, 3.0, 3.2),
    (2.9, 2.9, 3.0, 3.2),
    (2.6, 2.6, 2.7, 2.9),
)

#: The pivots the appendix's figures fix.  Entities 1 and 2 are forced to
#: the individual cap limit, so entity 2 is the cap pivot; entities 6 to 14
#: are forced to the combination threshold, so entity 6 is the high pivot
#: and entity 14 the low pivot (Figure 2's right-hand labels).
GOLDEN_PIVOTS = Pivots(cap=2, high=6, low=14)

#: Entity names, in the appendix's rank order, matching its ID column.
NAMES = tuple(f"E{index:02d}" for index in range(1, len(GOLDEN_TABLE) + 1))

#: The input, normalised out of the appendix's per-cent column.
GOLDEN_WEIGHTS = {
    name: row[0] / 100.0 for name, row in zip(NAMES, GOLDEN_TABLE, strict=True)
}


def pct(weight: float) -> float:
    """Render an index weight the way the appendix prints it: per cent, 1dp."""
    return round(weight * 100.0, 1)


def test_the_worked_example_reproduces_every_published_column() -> None:
    solution = cap_at_pivots(GOLDEN_WEIGHTS, GOLDEN_PIVOTS)

    assert solution is not None
    produced = [
        (
            pct(solution.fixed_weights[name]),
            pct(solution.allocated[name]),
            pct(solution.weights[name]),
        )
        for name in NAMES
    ]
    assert produced == [row[1:] for row in GOLDEN_TABLE]


def test_the_worked_example_reproduces_every_published_scalar() -> None:
    solution = cap_at_pivots(GOLDEN_WEIGHTS, GOLDEN_PIVOTS)

    assert solution is not None
    # Figure 2: the fixing weight and the sum of the variable caps it is
    # spread over; Figure 3's text: "1+(fixing weight / sum variable caps)
    # -> 1+(1.4/40.1)=1.03".
    assert pct(solution.fixing_weight) == 1.4
    assert pct(solution.variable_cap_total) == 40.1
    assert round(solution.allocation_factor, 2) == 1.03

    # Figure 4: the combined-cap load after allocation, the two variable
    # areas it is split into, and the overweight to be moved.
    assert pct(solution.area_weight) == 37.6
    assert pct(solution.high_cap_total) == 19.6
    assert pct(solution.low_cap_total) == 21.9
    assert pct(solution.area_overweight) == 1.6

    # Appendix II's text: "1-(1.6/19.6)=0.92" and "1+(1.6/21.9)=1.07".
    assert round(solution.high_caps_factor, 2) == 0.92
    assert round(solution.low_caps_factor, 2) == 1.07

    # Figure 5's marginal note: the combined-cap load is on the limit.
    load = sum(
        weight for weight in solution.weights.values() if weight > CT
    )
    assert pct(load) == 36.0
    assert pct(load) == pct(CCL)
    assert pct(max(solution.weights.values())) == pct(ICL)


@pytest.mark.parametrize(
    ("column", "total"),
    [(0, 100.0), (1, 98.6), (2, 100.0), (3, 99.9)],
)
def test_the_published_columns_each_total_their_published_sum(
    column: int, total: float
) -> None:
    """Guard the transcription above against a mistyped cell.

    Figures 2 to 5 print a total row of 100.0, 98.6, 100.0 and 100.0.  The
    first three hold cell by cell; the Final result column does not — its
    twenty-one printed cells sum to 99.9 against a printed total of 100.0.
    That is MSCI's display rounding, not an error in either the appendix's
    arithmetic or this engine's: the exact final weights sum to 1.0 (see
    ``test_the_final_weights_sum_to_the_index``), and rounding each of them
    to the one decimal place the figure prints reproduces the published
    cells exactly, 99.9 total included.
    """
    assert round(sum(row[column] for row in GOLDEN_TABLE), 1) == total


def test_the_final_weights_sum_to_the_index() -> None:
    solution = cap_at_pivots(GOLDEN_WEIGHTS, GOLDEN_PIVOTS)

    assert solution is not None
    assert sum(solution.weights.values()) == pytest.approx(1.0, abs=len(NAMES) * EPS)
    # The engine's own cells, rounded as the figure prints them, land on the
    # published column — including its 99.9 sum.
    assert round(sum(pct(solution.weights[name]) for name in NAMES), 1) == 99.9


# --------------------------------------------------------------------------
# The search over pivot combinations (section 3.2, Appendix I)
# --------------------------------------------------------------------------


def named(weights: list[float]) -> dict[str, float]:
    """Name a weight vector in rank order, as the appendix's ID column does."""
    return {f"E{index:02d}": weight for index, weight in enumerate(weights, start=1)}


#: Compliant on both constraints with nothing sitting on a limit: the four
#: names over CT total 26%, and the heaviest is 8%.
COMPLIANT = named([0.08, 0.07, 0.06, 0.05] + [(1 - 0.26) / 19] * 19)

#: Compliant, but E01 sits exactly on ICL, so the do-nothing combination is
#: abandoned and some other combination has to reproduce the input.
ON_THE_INDIVIDUAL_CAP = named(
    [0.09, 0.088, 0.087, 0.086, 0.0449] + [(1 - 0.3959) / 20] * 20
)

#: Compliant, with E04 exactly on CT.  E04 is not counted towards the
#: combined cap: "Area weight: Sum of all the group entity weights above
#: the CT" is a strict comparison.
ON_THE_THRESHOLD = named([0.08, 0.07, 0.06, 0.045] + [(1 - 0.255) / 19] * 19)


def test_the_search_beats_the_worked_example_on_its_own_input() -> None:
    """Appendix II's figures are one iteration, not the winner of the search.

    The appendix heads its worked example "Calculations description for
    each iteration" and section 3.2.4 has every candidate "compared to the
    preceding best iteration"; nothing claims the figures show the best
    one.  They do not: fixing three group entities at ICL and a shorter run
    at CT moves 7.4% of the index where the figures move 8.6%.  Pinned so
    that nobody later "corrects" the search into reproducing the fixture —
    the fixture is pinned through ``cap_at_pivots`` for exactly that reason
    (DECISIONS.md section 14).
    """
    worked = cap_at_pivots(GOLDEN_WEIGHTS, GOLDEN_PIVOTS)
    best = cap_msci_10_40(GOLDEN_WEIGHTS)

    assert worked is not None
    assert round(worked.turnover, 6) == 0.086
    assert "turnover 0.074" in best.trace[-1]
    assert "pivots: cap 3, high 5, low 11 of 21" in best.trace[1]
    assert [pct(best.weights[name]) for name in NAMES] == [
        9.0, 9.0, 9.0, 5.9, 4.5, 4.5, 4.5, 4.5, 4.5, 4.5, 4.5,
        4.5, 4.4, 4.3, 4.2, 3.2, 3.2, 3.1, 3.1, 3.1, 2.8,
    ]


@pytest.mark.parametrize(
    ("label", "weights"),
    [
        ("nothing on a limit", COMPLIANT),
        ("a name exactly on ICL", ON_THE_INDIVIDUAL_CAP),
        ("a name exactly on CT", ON_THE_THRESHOLD),
    ],
)
def test_an_already_compliant_index_comes_back_untouched(
    label: str, weights: dict[str, float]
) -> None:
    """A compliant index has a zero-turnover candidate, and it always wins.

    Some pivot combination reproduces any compliant vector exactly: put the
    names sitting on ICL in the cap block (a compliant vector has at most
    ``CCL/ICL`` of them and they are the heaviest, so they are the top of
    the ranking) and the run sitting on CT in the CT block.  The fixing
    weight is then zero, the allocation factor is 1, and nothing is moved.
    Turnover cannot go below zero, so that candidate wins.

    The last two cases are the ones that make this non-trivial: with a name
    resting on a limit the do-nothing combination is *abandoned* — see
    ``test_the_do_nothing_combination_is_abandoned_by_a_name_on_a_limit``.
    """
    result = cap_msci_10_40(weights)

    assert result.weights == pytest.approx(weights)
    assert all(factor == pytest.approx(1.0) for factor in result.factors.values())
    assert "turnover 0," in result.trace[-1]


def test_the_do_nothing_combination_is_abandoned_by_a_name_on_a_limit() -> None:
    """DECISIONS.md section 16, both halves.

    "if a factor (positive or negative) brings a group entity to the CT or
    ICL value, the result is abandoned".  Read as a test on the allocated
    weight, the do-nothing combination is unavailable for either vector
    below — yet both still come back untouched, because the combination
    that *fixes* the resting name produces the identical vector.
    """
    nothing = Pivots(cap=0, high=None, low=None)

    assert cap_at_pivots(COMPLIANT, nothing) is not None
    assert cap_at_pivots(ON_THE_INDIVIDUAL_CAP, nothing) is None
    assert cap_at_pivots(ON_THE_THRESHOLD, nothing) is None

    # The combination that fixes the resting name instead.
    on_icl = cap_at_pivots(ON_THE_INDIVIDUAL_CAP, Pivots(cap=1, high=None, low=None))
    on_ct = cap_at_pivots(ON_THE_THRESHOLD, Pivots(cap=0, high=4, low=4))

    assert on_icl is not None and on_icl.turnover == 0.0
    assert on_ct is not None and on_ct.turnover == 0.0


def test_capping_is_idempotent() -> None:
    """Re-capping a capped index moves nothing.

    Unlike rule 4.5 (DECISIONS.md section 12), this procedure *is* a
    fixpoint on its own output, and for a reason rather than by luck: the
    output is compliant, every compliant vector admits a zero-turnover
    candidate, and turnover is the first quality criterion.  DECISIONS.md
    section 18.
    """
    once = cap_msci_10_40(GOLDEN_WEIGHTS)
    twice = cap_msci_10_40(once.weights)

    assert twice.weights == pytest.approx(once.weights)
    assert all(factor == pytest.approx(1.0) for factor in twice.factors.values())


# --------------------------------------------------------------------------
# Phases: fixing, allocation, and the combined-cap correction
# --------------------------------------------------------------------------


def test_the_combined_cap_step_is_skipped_when_the_area_is_inside_the_limit() -> None:
    """Appendix II corrects the combined cap only when it is breached.

    "Note also that in our example the area weight has been reduced by the
    fixing weight step, but is still above 36%, so it must be corrected
    here."  Here it is not: one oversized name is pulled down to ICL and
    the freed weight lands on names that all stay under CT, so the area
    weight is that one name and neither CCL factor leaves 1.
    """
    oversized = named([0.15] + [(1 - 0.15) / 22] * 22)

    solution = cap_at_pivots(oversized, Pivots(cap=1, high=None, low=None))

    assert solution is not None
    assert solution.fixing_weight == pytest.approx(0.06)
    assert solution.allocation_factor == pytest.approx(1 + 0.06 / 0.85)
    assert solution.area_weight == pytest.approx(ICL)
    assert solution.area_overweight == 0.0
    assert solution.high_caps_factor == 1.0
    assert solution.low_caps_factor == 1.0
    assert solution.weights == pytest.approx(solution.allocated)


def test_the_trace_records_one_line_per_phase() -> None:
    result = cap_msci_10_40(GOLDEN_WEIGHTS)

    assert [line.split(":")[0] for line in result.trace] == [
        "search",
        "pivots",
        "fixing",
        "allocation",
        "CCL",
        "result",
        "quality",
    ]
    assert result.iterations == 950
    assert "explored 950 pivot combinations" in result.trace[0]


def test_the_trace_names_the_reallocation_when_the_combined_cap_bites() -> None:
    # The golden input's *winning* candidate happens to clear the combined
    # cap on the fixing step alone, so its trace has no reallocation line.
    # This vector's winner does not: three names go to ICL, the allocation
    # lifts the area weight to 37.125%, and the overweight has to be moved.
    head = [0.15, 0.11, 0.11, 0.09, 0.07, 0.06]
    result = cap_msci_10_40(named(head + [(1 - sum(head)) / 18] * 18))
    stages = [line.split(":")[0] for line in result.trace]

    assert "reallocation" in stages
    assert stages.index("reallocation") == stages.index("CCL") + 1
    assert "overweight 0.01125" in result.trace[stages.index("CCL")]
    # The correction lands the combined-cap load exactly on the limit.
    load = sum(weight for weight in result.weights.values() if weight > CT)
    assert load == pytest.approx(CCL)


def test_the_trace_truncates_a_long_forced_name_list() -> None:
    result = cap_msci_10_40(named([1 / 19] * 19))

    assert "names in total)" in result.trace[1]


# --------------------------------------------------------------------------
# Abandonment: the conditions under which Appendix II drops an iteration
# --------------------------------------------------------------------------


def test_an_iteration_with_no_variable_caps_needs_a_zero_fixing_weight() -> None:
    """Appendix II: "there must be at least one of them if the fixing weight
    is not 0"."""
    twenty = named([1 / 20] * 20)

    # Four at ICL and sixteen at CT come to 108% of the index.
    assert cap_at_pivots(twenty, Pivots(cap=4, high=5, low=20)) is None

    # With the buffer removed (section 3.4), four at 10% and twelve at 5%
    # come to exactly 100%, so the fixing weight is zero and the iteration
    # stands even though nothing is left to allocate to.
    sixteen = named([1 / 16] * 16)
    solution = cap_at_pivots(
        sixteen, Pivots(cap=4, high=5, low=16), icl=0.10, ccl=0.40, ct=0.05
    )

    assert solution is not None
    assert solution.fixing_weight == 0.0
    assert sorted(solution.weights.values()) == [0.05] * 12 + [0.10] * 4


def test_the_combined_cap_step_needs_both_a_high_and_a_low_variable_area() -> None:
    """Appendix II: "if any of the two variable caps areas is equal to 0, the
    solution is abandoned and the next pivots iteration is explored"."""
    # No low caps: the CT run reaches the bottom of the index, so every
    # variable cap is above CT and there is nothing to hand the overweight
    # to.  The eight variable names carry 55% between them against a 36%
    # combined cap.
    no_low = named([0.075] * 8 + [0.04] * 10)
    assert cap_at_pivots(no_low, Pivots(cap=0, high=9, low=18)) is None

    # No high caps: five names forced to ICL come to 45%, over the combined
    # cap on their own, and every variable cap lands below CT so there is
    # nothing to take the overweight off.
    no_high = named([0.10] * 5 + [0.5 / 15] * 15)
    assert cap_at_pivots(no_high, Pivots(cap=5, high=None, low=None)) is None


def test_an_allocation_that_drives_a_weight_negative_is_abandoned() -> None:
    # Nineteen names forced onto limits total 103.5% of the index, so the
    # single variable name is asked to absorb a negative allocation.
    twenty = named([1 / 20] * 20)

    assert cap_at_pivots(twenty, Pivots(cap=4, high=5, low=19)) is None


def test_a_filled_combined_cap_leaves_no_room_for_a_variable_high_cap() -> None:
    """Four names at ICL are the whole combined cap, so nothing else may
    stay above CT.

    The high caps factor is ``(CCL - cap*ICL) / high_cap_total``, which is
    exactly zero here, so E05 would be deleted rather than reduced.  What
    rejects the candidate is the *ordering* test: E05 falls to nothing
    while the names below it are lifted past it.  That is why the engine
    needs no separate positivity test after the reallocation.
    """
    filled = named([0.09] * 4 + [0.06] + [(1 - 0.42) / 18] * 18)

    assert cap_at_pivots(filled, Pivots(cap=4, high=None, low=None)) is None


def test_a_result_that_crosses_a_rank_is_rejected() -> None:
    """Appendix II: "The result is then tested for ordering (i.e., none of
    the group entities has crossed a rank)".

    Forcing the *last* name up to CT lifts it past the name ranked above
    it, which the allocation leaves at 3.87%.  Nothing else is wrong with
    the candidate — it is inside both constraints and sums to one — so the
    ordering test is the only thing that rejects it.  Verified by seeding:
    with the ordering test removed the candidate is accepted.
    """
    assert cap_at_pivots(COMPLIANT, Pivots(cap=0, high=23, low=23)) is None


# --------------------------------------------------------------------------
# Capping factors: MSCI's convention, not FTSE's
# --------------------------------------------------------------------------


def test_factors_are_final_over_original_and_may_exceed_one() -> None:
    """Appendix III: ``Factor = AW(GE) / uw``, the assigned weight over the
    uncapped opening weight.  DECISIONS.md section 13."""
    result = cap_msci_10_40(GOLDEN_WEIGHTS)

    for name, mass in GOLDEN_WEIGHTS.items():
        assert result.factors[name] == pytest.approx(result.weights[name] / mass)
    # E02 enters at 8.7% and is forced *up* to 9%: the cap pivot lifts it.
    assert result.factors["E02"] == pytest.approx(0.09 / 0.087)
    assert result.factors["E02"] > 1.0
    assert result.factors["E01"] == pytest.approx(0.75)
    assert factors_positive(result.factors) == []


def test_factors_reproduce_the_capped_weights() -> None:
    # Appendix III: cw = uw * Factor / sum(uw * Factor).
    result = cap_msci_10_40(GOLDEN_WEIGHTS)

    assert (
        factors_reproduce_weights(
            GOLDEN_WEIGHTS, result.factors, result.weights, tol=len(NAMES) * EPS
        )
        == []
    )


# --------------------------------------------------------------------------
# Feasibility and validation
# --------------------------------------------------------------------------


def test_fewer_than_nineteen_group_entities_is_refused() -> None:
    """Section 3.4: "A minimum of 19 group entities in the Parent Index is
    required at any point in time for an MSCI 10/40 Index to be rebalanced
    as described in sub-section 3.2"."""
    with pytest.raises(InfeasibleCapError, match="minimum of 19"):
        cap_msci_10_40(named([1 / 18] * 18))

    assert cap_msci_10_40(named([1 / 19] * 19)).weights != {}


def test_removing_the_buffer_lowers_the_entity_floor_to_sixteen() -> None:
    """Section 3.4 again: the index "will need to be discontinued if the
    number of group entities drops below 16 as mathematically no solution
    can satisfy the 10% and 40% constraints" — which is the unbuffered
    limit set, the one section 3.4 falls back to at 16 group entities."""
    unbuffered = {"icl": 0.10, "ccl": 0.40, "ct": 0.05}

    with pytest.raises(InfeasibleCapError):
        cap_msci_10_40(named([1 / 15] * 15), **unbuffered)
    assert cap_msci_10_40(named([1 / 16] * 16), **unbuffered).weights != {}

    # The same 16 entities are refused at the buffered limits this engine
    # defaults to, which is why section 3.4 cuts the buffer at all.
    with pytest.raises(InfeasibleCapError):
        cap_msci_10_40(named([1 / 16] * 16))


@pytest.mark.parametrize(
    ("pivots", "message"),
    [
        (Pivots(cap=-1, high=None, low=None), "outside 0 to"),
        (Pivots(cap=99, high=None, low=None), "outside 0 to"),
        (Pivots(cap=0, high=3, low=None), "must be given together"),
        (Pivots(cap=0, high=None, low=3), "must be given together"),
        (Pivots(cap=3, high=3, low=5), "not below the cap pivot"),
        (Pivots(cap=0, high=5, low=4), "outranks the high pivot"),
        (Pivots(cap=0, high=5, low=99), "past the last of"),
    ],
)
def test_pivot_combinations_outside_appendix_one_are_refused(
    pivots: Pivots, message: str
) -> None:
    with pytest.raises(CappingInputError, match=message):
        cap_at_pivots(COMPLIANT, pivots)


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        ({"icl": 0.0}, "individual cap limit ICL"),
        ({"ccl": 1.5}, "combined cap limit CCL"),
        ({"ct": -0.1}, "combination threshold CT"),
        ({"ct": 0.09}, "high caps"),
        ({"icl": 0.4, "ccl": 0.3}, "breach the combined cap"),
    ],
)
def test_limits_that_cannot_describe_the_scheme_are_refused(
    limits: dict[str, float], message: str
) -> None:
    with pytest.raises(CappingInputError, match=message):
        cap_msci_10_40(COMPLIANT, **limits)


def test_the_weight_vector_is_validated_like_every_other_engine() -> None:
    with pytest.raises(CappingInputError, match="no constituents"):
        cap_msci_10_40({})
    with pytest.raises(CappingInputError, match="not percentages"):
        cap_msci_10_40({name: weight * 100 for name, weight in COMPLIANT.items()})
    with pytest.raises(CappingInputError, match="must be positive"):
        cap_msci_10_40({**COMPLIANT, "E01": -0.08})
