"""Tests for rule 4.5 three-level capping.

Guide v5.2 (June 2026), rule 4.5, read back off
``corpus/capping-methodology-guide.pdf`` pages 11-12.  Stage 1:

    Any companies whose weights are greater than 10% are capped at 10%.
    The weights of all lower ranking companies are increased
    correspondingly. The weights of lower ranking companies are then
    checked and if they exceed 10% they are also capped at 10%. This
    process is repeated until no constituent weight exceeds 10%.

Stage 2 walks a ladder of rank positions -- 2a the largest at 10%, 2b the
second largest at 9%, 2c the third at 8%, 2d the fourth at 7%, 2e the
fifth at 6%, 2f the sixth and every company below it at 4% -- re-testing
the aggregate condition after each of 2b to 2e.  Stage 3 re-tests it once
more and repeats stage 2 if it still fails.

Every expected number is computed by hand in a comment above the
assertion, so a failure tells you whether the engine or the arithmetic is
wrong.  Cases are built with a tail that stays below 5% after the lifts,
because a tail crossing 5% changes which aggregate the rule is testing.
"""

import pytest

from capengine import three_level
from capengine.errors import (
    CappingInputError,
    ConvergenceError,
    InfeasibleCapError,
)
from capengine.invariants import (
    aggregate_within,
    factors_valid,
    respects_cap,
)
from capengine.three_level import (
    AGGREGATE_LIMIT,
    AGGREGATE_THRESHOLD,
    INDIVIDUAL_CAP,
    cap_three_level,
)

TOL = 1e-12

# Case A -- stage 1 does the work and stage 2 stops at its first check.
#   input   A 0.20  B 0.08  C 0.08  D 0.08  and 16 names at 0.035
#   Stage 1: A breaches 10% and is pinned there, freeing 0.10 over a free
#   mass of 0.80 -- a lift of 0.90 / 0.80 = 1.125.
#     B, C, D -> 0.08 * 1.125 = 0.09        (under 10%, so one round only)
#     tail    -> 0.035 * 1.125 = 0.039375   (and under 5%)
#   Stage 2a pins A at 10% and 2b finds B already at 9%, so neither moves
#   any weight.  The companies over 5% are A, B, C and D, totalling
#   0.10 + 3 * 0.09 = 0.37, which is not greater than 40%: capping stops.
#   Sum check: 0.10 + 0.27 + 16 * 0.039375 = 0.37 + 0.63 = 1.00
CASE_A_INPUT = {
    "A": 0.20,
    "B": 0.08,
    "C": 0.08,
    "D": 0.08,
    **{f"T{index:02d}": 0.035 for index in range(16)},
}
CASE_A_WEIGHTS = {
    "A": 0.10,
    "B": 0.09,
    "C": 0.09,
    "D": 0.09,
    **{f"T{index:02d}": 0.039375 for index in range(16)},
}

# Case B -- stage 2b caps the second largest company even though the
# aggregate condition is already satisfied.  A and B are both at 10%, so
# A takes rank 1 on input order (DECISIONS.md section 1) and keeps 10%,
# while B is capped to 9% -- "Thus only one company will have a 10% weight
# in the index".
#   input   A 0.10  B 0.10  C 0.08  D 0.07  and 16 names at 0.040625
#   Stage 1 caps nothing: 0.10 is not *greater than* 10%.
#   2b frees 0.01 over a free mass of 0.80, a lift of 0.81 / 0.80 = 1.0125.
#     C    -> 0.08      * 1.0125 = 0.081
#     D    -> 0.07      * 1.0125 = 0.070875
#     tail -> 0.040625  * 1.0125 = 0.0411328125
#   Companies over 5% now total 0.10 + 0.09 + 0.081 + 0.070875 = 0.341875,
#   inside the limit, so capping stops.
#   Sum check: 0.341875 + 16 * 0.0411328125 = 0.341875 + 0.658125 = 1.00
CASE_B_INPUT = {
    "A": 0.10,
    "B": 0.10,
    "C": 0.08,
    "D": 0.07,
    **{f"T{index:02d}": 0.040625 for index in range(16)},
}
CASE_B_WEIGHTS = {
    "A": 0.10,
    "B": 0.09,
    "C": 0.081,
    "D": 0.070875,
    **{f"T{index:02d}": 0.0411328125 for index in range(16)},
}

# Case C -- the documented edge case.  Guide v5.2, rule 4.5 stage 2b:
#   "Please note: where the 40% threshold is breached we move to stage 2c
#    even if the second largest company has not been capped."
#   input   A 0.10  B 0.09  C 0.09  D 0.065  E 0.06  and 17 names at 0.035
#   Stage 1 caps nothing.  2a pins A at 10% and 2b finds B exactly on 9%,
#   which is not *greater than* 9%, so B is not capped.  The companies over
#   5% total 0.10 + 0.09 + 0.09 + 0.065 + 0.06 = 0.405 > 0.40, so the
#   procedure moves to 2c anyway.
#   2c caps C at 8%, freeing 0.01 over a free mass of
#   1 - 0.10 - 0.09 - 0.09 = 0.72, a lift of 0.73 / 0.72.
#     D    -> 0.065 * 73/72 = 0.0659027777...
#     E    -> 0.06  * 73/72 = 0.0608333333...
#     tail -> 0.035 * 73/72 = 0.0354861111...   (still under 5%)
#   Companies over 5% now total 0.27 + 0.0659028 + 0.0608333 = 0.3967361,
#   inside the limit, so capping stops after 2c.
#   Sum check: 0.27 + 0.72 * 73/72 = 0.27 + 0.73 = 1.00
CASE_C_INPUT = {
    "A": 0.10,
    "B": 0.09,
    "C": 0.09,
    "D": 0.065,
    "E": 0.06,
    **{f"T{index:02d}": 0.035 for index in range(17)},
}
CASE_C_WEIGHTS = {
    "A": 0.10,
    "B": 0.09,
    "C": 0.08,
    "D": 0.065 * 73.0 / 72.0,
    "E": 0.06 * 73.0 / 72.0,
    **{f"T{index:02d}": 0.035 * 73.0 / 72.0 for index in range(17)},
}

# Case D -- stage 3: one pass of stage 2 is not enough.
#   input   A 0.10  B 0.09  C 0.08  D 0.07  E 0.06
#           T01..T10 at 0.055, U1 at 0.014, U2..U5 at 0.009
#   Stage 1 caps nothing and 2a to 2e find every ladder position already at
#   its level, so nothing moves; the companies over 5% total
#   0.40 + 10 * 0.055 = 0.95, so each check sends the procedure onward.
#   2f caps the ten T names -- the sixth largest company "and any lower
#   ranking companies" over 4% -- freeing 10 * 0.015 = 0.15 over a free
#   mass of 0.014 + 4 * 0.009 = 0.05, a lift of 0.20 / 0.05 = 4.
#     U1     -> 0.014 * 4 = 0.056     <- lifted back over 5%
#     U2..U5 -> 0.009 * 4 = 0.036
#   Stage 3 finds the companies over 5% now total 0.40 + 0.056 = 0.456,
#   still over the limit, so stage 2 is repeated.
#   Pass 2 finds A..E on their levels again and 2f now catches only U1,
#   which is over 4% (the T names sit exactly on 4% and are left alone).
#   Capping U1 frees 0.016 over a free mass of 0.40 + 0.144 = 0.544, a lift
#   of 0.56 / 0.544 = 35/34.
#     T01..T10 -> 0.04  * 35/34 = 0.0411764705...
#     U2..U5   -> 0.036 * 35/34 = 0.0370588235...
#   Stage 3 now finds 0.40 exactly, which is not *greater than* 40%: done.
#   Sum check: 0.40 + 0.04 + 0.544 * 35/34 = 0.44 + 0.56 = 1.00
CASE_D_INPUT = {
    "A": 0.10,
    "B": 0.09,
    "C": 0.08,
    "D": 0.07,
    "E": 0.06,
    **{f"T{index:02d}": 0.055 for index in range(10)},
    "U1": 0.014,
    **{f"U{index}": 0.009 for index in range(2, 6)},
}
CASE_D_WEIGHTS = {
    "A": 0.10,
    "B": 0.09,
    "C": 0.08,
    "D": 0.07,
    "E": 0.06,
    **{f"T{index:02d}": 0.04 * 35.0 / 34.0 for index in range(10)},
    "U1": 0.04,
    **{f"U{index}": 0.036 * 35.0 / 34.0 for index in range(2, 6)},
}


def test_stage_one_caps_at_ten_percent_and_stage_two_stops_at_its_check() -> None:
    result = cap_three_level(CASE_A_INPUT)

    assert result.weights == pytest.approx(CASE_A_WEIGHTS, abs=TOL)


def test_only_one_company_keeps_a_ten_percent_weight() -> None:
    result = cap_three_level(CASE_B_INPUT)

    assert result.weights == pytest.approx(CASE_B_WEIGHTS, abs=TOL)
    at_the_cap = [w for w in result.weights.values() if abs(w - 0.10) <= TOL]
    assert len(at_the_cap) == 1


def test_the_ladder_advances_even_when_a_rank_was_not_capped() -> None:
    # Guide v5.2 rule 4.5 stage 2b: "Please note: where the 40% threshold is
    # breached we move to stage 2c even if the second largest company has
    # not been capped."  B sits exactly on 9% and is not capped, and 2c
    # still runs because the aggregate condition is breached.
    result = cap_three_level(CASE_C_INPUT)

    assert result.weights == pytest.approx(CASE_C_WEIGHTS, abs=TOL)
    assert result.weights["B"] == pytest.approx(0.09, abs=TOL)
    assert result.weights["C"] == pytest.approx(0.08, abs=TOL)


def test_stage_three_repeats_stage_two_when_the_aggregate_still_breaches() -> None:
    result = cap_three_level(CASE_D_INPUT)

    assert result.weights == pytest.approx(CASE_D_WEIGHTS, abs=TOL)


def test_a_second_pass_is_visible_in_the_trace() -> None:
    trace = cap_three_level(CASE_D_INPUT).trace

    assert any(line.startswith("pass 2 ") for line in trace)
    assert not any(line.startswith("pass 3 ") for line in trace)
    assert any(line.startswith("pass 1 ") for line in trace)
    # Case C settles inside its first pass, so it must never reach a second.
    assert not any(
        line.startswith("pass 2 ") for line in cap_three_level(CASE_C_INPUT).trace
    )


def test_ranking_ties_are_broken_by_input_order() -> None:
    # DECISIONS.md section 1.  A and B are both at 10%; whichever comes
    # first in the mapping is the largest company and keeps 10%, while the
    # other becomes the second largest and is capped to 9%.
    reversed_input = {
        "B": 0.10,
        "A": 0.10,
        "C": 0.08,
        "D": 0.07,
        **{f"T{index:02d}": 0.040625 for index in range(16)},
    }

    first = cap_three_level(CASE_B_INPUT)
    second = cap_three_level(reversed_input)

    assert first.weights["A"] == pytest.approx(0.10, abs=TOL)
    assert first.weights["B"] == pytest.approx(0.09, abs=TOL)
    assert second.weights["B"] == pytest.approx(0.10, abs=TOL)
    assert second.weights["A"] == pytest.approx(0.09, abs=TOL)


def test_a_compliant_index_is_returned_untouched() -> None:
    # Twenty companies at exactly 5%: nothing is *greater than* 10%, and
    # nothing is *greater than* 5% either, so the aggregate being tested is
    # empty and the first check ends the procedure.
    weights = {f"N{index:02d}": 0.05 for index in range(20)}

    result = cap_three_level(weights)

    assert result.weights == weights
    assert result.iterations == 0


def test_capping_a_capped_result_again_changes_nothing() -> None:
    for case in (CASE_A_INPUT, CASE_B_INPUT, CASE_C_INPUT, CASE_D_INPUT):
        once = cap_three_level(case)
        twice = cap_three_level(once.weights)

        assert twice.weights == pytest.approx(once.weights, abs=TOL)
        assert twice.iterations == 0


def test_the_result_need_not_be_a_fixpoint_of_the_procedure() -> None:
    # DECISIONS.md section 12.  This is documented behaviour, not a defect:
    # the guide's procedure is not a fixpoint operator, and matching the
    # guide beats being able to re-run without effect.
    #
    # Ranks are read once per pass (section 8), so a sub-stage's
    # redistribution can lift a company sitting *below* the ladder position
    # it would have been measured against, and the pass then exits because
    # both published constraints hold (section 10).
    #   input   A 0.10  B 0.10  C 0.10  D 0.0895  and 20 names at 0.030525
    #   2a pins A at 10%.  2b caps B to 9%, freeing 0.01 over a free mass
    #   of 0.80 -- a lift of 0.81 / 0.80 = 1.0125 that takes C to 0.10125
    #   and D to 0.0895 * 1.0125 = 0.09061875.  C is over the 10% cap, so
    #   the ladder advances.  2c caps C to 8%, freeing 0.02125 over a free
    #   mass of 0.81 - 0.10125 = 0.70875, a lift of 0.73 / 0.70875:
    #     D -> 0.09061875 * 0.73 / 0.70875 = 0.09333571...
    #   Nothing is over 10% and the companies over 5% total 0.363336, so
    #   the pass exits -- with D, now the second largest company, sitting
    #   above the 9% the ladder gave that position.  Re-running caps it.
    weights = {
        "A": 0.10,
        "B": 0.10,
        "C": 0.10,
        "D": 0.0895,
        **{f"T{index:02d}": 0.030525 for index in range(20)},
    }

    once = cap_three_level(weights)
    twice = cap_three_level(once.weights)

    assert once.weights["D"] == pytest.approx(
        0.0895 * 1.0125 * 0.73 / 0.70875, abs=TOL
    )
    assert once.weights["D"] > once.weights["B"]
    # The second run is not a no-op: it caps D at 9% and moves weight.
    assert twice.iterations == 1
    assert twice.weights != once.weights
    assert twice.weights["D"] == pytest.approx(0.09, abs=TOL)
    # Both runs are compliant, which is what the rule actually promises.
    for result in (once, twice):
        assert respects_cap(result.weights, INDIVIDUAL_CAP, tol=TOL) == []
        assert (
            aggregate_within(
                result.weights, AGGREGATE_THRESHOLD, AGGREGATE_LIMIT, tol=TOL
            )
            == []
        )


def test_iterations_count_the_stages_that_moved_weight() -> None:
    # Case A moves weight once (stage 1's single round); B once (2b); C once
    # (2c); D twice (2f in each of its two passes).
    assert cap_three_level(CASE_A_INPUT).iterations == 1
    assert cap_three_level(CASE_B_INPUT).iterations == 1
    assert cap_three_level(CASE_C_INPUT).iterations == 1
    assert cap_three_level(CASE_D_INPUT).iterations == 2


def test_the_ladder_advances_when_a_company_is_lifted_over_the_cap() -> None:
    # The guide's checks test the aggregate condition alone, but that is not
    # the only constraint the capped index has to meet: these indices are
    # published as "No company is greater than 10%, and all companies that
    # have a weight greater than 5% in aggregate are no more than 40% of the
    # index" (guide rule 4.7.4).  Redistribution can satisfy the first
    # condition while breaking the second, and stopping there would publish
    # a breach (DECISIONS.md section 10).
    #   input   A 0.10  B 0.10  C 0.10  and 20 names at 0.035
    #   2b caps B to 9%, freeing 0.01 over a free mass of 0.80: a lift of
    #   0.81 / 0.80 = 1.0125 that takes the unsettled C to 0.10125 and the
    #   tail to 0.0354375.  The companies over 5% then total
    #   0.10 + 0.09 + 0.10125 = 0.29125, inside the 40% limit -- so on the
    #   aggregate condition alone the procedure would stop here and publish
    #   C at 10.125%.
    #   Carrying on, 2c caps C at 8%, freeing 0.02125 over a free mass of
    #   20 * 0.0354375 = 0.70875, so the tail lands on 0.73 / 20 = 0.0365.
    #   Sum check: 0.10 + 0.09 + 0.08 + 20 * 0.0365 = 0.27 + 0.73 = 1.00
    weights = {
        "A": 0.10,
        "B": 0.10,
        "C": 0.10,
        **{f"T{index:02d}": 0.035 for index in range(20)},
    }

    result = cap_three_level(weights)

    assert result.weights == pytest.approx(
        {
            "A": 0.10,
            "B": 0.09,
            "C": 0.08,
            **{f"T{index:02d}": 0.0365 for index in range(20)},
        },
        abs=TOL,
    )
    assert max(result.weights.values()) <= INDIVIDUAL_CAP + TOL
    assert (
        "pass 1 stage 2b check: names over 0.05 total 0.29125, limit 0.4; "
        "C over 0.1; continuing to stage 2c" in result.trace
    )


def test_stage_two_is_repeated_when_only_the_individual_cap_is_breached() -> None:
    # The same inference at the other decision point: stage 3.  Here the
    # aggregate condition is satisfied by the end of the pass and only the
    # 10% cap is not, so the guide's own wording would stop.
    #   input   L0..L4 at 0.055, T00..T11 at 0.055, R1 at 0.03,
    #           R2..R5 at 0.00875   (22 companies, summing to 1.00)
    #   Stage 1 caps nothing and 2a to 2e pin L0..L4 where they stand --
    #   0.055 is under every ladder level.  The companies over 5% are all
    #   seventeen names at 0.055, totalling 0.935, so every check sends the
    #   procedure onward.
    #   2f caps T00..T11 at 4%, freeing 12 * 0.015 = 0.18 over a free mass
    #   of 0.03 + 4 * 0.00875 = 0.065: a lift of 0.245 / 0.065 = 49/13.
    #     R1     -> 0.03    * 49/13 = 0.1130769...   <- over the 10% cap
    #     R2..R5 -> 0.00875 * 49/13 = 0.0329807...
    #   The companies over 5% now total 5 * 0.055 + 0.1130769 = 0.3880769,
    #   inside the 40% limit -- so on the aggregate condition alone stage 3
    #   would stop and publish R1 at 11.3%.
    weights = {
        **{f"L{index}": 0.055 for index in range(5)},
        **{f"T{index:02d}": 0.055 for index in range(12)},
        "R1": 0.03,
        **{f"R{index}": 0.00875 for index in range(2, 6)},
    }

    result = cap_three_level(weights)

    assert (
        "pass 1 stage 3: names over 0.05 total 0.388077, limit 0.4; "
        "R1 over 0.1; repeating stage 2" in result.trace
    )
    assert any(line.startswith("pass 2 ") for line in result.trace)
    assert max(result.weights.values()) <= INDIVIDUAL_CAP + TOL
    assert result.weights["R1"] == pytest.approx(INDIVIDUAL_CAP, abs=TOL)
    assert sum(result.weights.values()) == pytest.approx(1.0, abs=TOL)


def test_trace_names_every_stage_and_its_check() -> None:
    # Case C: stage 1 caps nothing, so the trace opens at stage 2a.  The
    # 2b line has to show that B was pinned without being capped
    # (redistributed 0) and the check line has to show why the ladder
    # advanced anyway.
    assert cap_three_level(CASE_C_INPUT).trace == [
        "pass 1 stage 2a: pinned A at 0.1; redistributed 0",
        "pass 1 stage 2b: pinned B at 0.09; redistributed 0",
        (
            "pass 1 stage 2b check: names over 0.05 total 0.405, limit 0.4; "
            "continuing to stage 2c"
        ),
        "pass 1 stage 2c: pinned C at 0.08; redistributed 0.01",
        (
            "pass 1 stage 2c check: names over 0.05 total 0.396736, limit 0.4; "
            "capping complete"
        ),
    ]


def test_trace_records_stage_one_and_the_stage_three_decision() -> None:
    trace = cap_three_level(CASE_D_INPUT).trace

    assert (
        "pass 1 stage 2f: pinned T00, T01, T02, T03, T04, T05, T06, T07, "
        "... (10 names in total) at 0.04; redistributed 0.15" in trace
    )
    assert (
        "pass 1 stage 3: names over 0.05 total 0.456, limit 0.4; repeating stage 2"
        in trace
    )
    assert "pass 2 stage 2f: pinned U1 at 0.04; redistributed 0.016" in trace
    assert (
        "pass 2 stage 3: names over 0.05 total 0.4, limit 0.4; capping complete"
        in trace
    )
    assert cap_three_level(CASE_A_INPUT).trace[0] == (
        "stage 1 round 1: capped A at 0.1; redistributed 0.1"
    )


def test_trace_line_stays_readable_when_many_companies_are_capped() -> None:
    # Stage 1 caps all nine companies over 10% in a single round, and stage
    # 2f caps every company from the sixth down -- in a real index, hundreds
    # of names on one line.
    weights = {f"BIG{index}": 0.11 for index in range(9)}
    weights.update({f"SML{index}": 0.001 for index in range(10)})

    trace = cap_three_level(weights).trace

    assert trace[0].startswith("stage 1 round 1: capped BIG0, BIG1")
    assert "9 names in total" in trace[0]
    assert all(len(line) < 300 for line in trace)


# Capping factors follow the index-provider convention:
# final_i = c_i * m_i / sum_j(c_j * m_j) with c = 1 for the companies the
# procedure never pinned, so c_i = final_i * D / m_i with
# D = sum_J(m_j) / sum_J(final_j) over that free subset J.
#   Case A: the procedure pinned A (stage 1 and 2a) and B (2b); C, D and the
#   tail were never pinned, so J = {C, D, T00..T15} and
#   D = 0.72 / 0.81 = 8/9.
#     c_A = 0.10 * (8/9) / 0.20 = 4/9
#     c_B = 0.09 * (8/9) / 0.08 = 1  -- pinned, but nothing lifted the free
#           companies afterwards, so B was not actually held back.
CASE_A_FACTORS = {
    "A": 4.0 / 9.0,
    "B": 1.0,
    "C": 1.0,
    "D": 1.0,
    **{f"T{index:02d}": 1.0 for index in range(16)},
}


def test_capping_factors_scale_input_mass_onto_the_final_weights() -> None:
    assert cap_three_level(CASE_A_INPUT).factors == pytest.approx(
        CASE_A_FACTORS, abs=TOL
    )


def test_a_company_pinned_without_being_held_back_keeps_a_factor_of_one() -> None:
    # Exactly 1.0, not approximately: downstream code tells capped from
    # uncapped by comparing against 1.0, and B's weight was never reduced.
    result = cap_three_level(CASE_A_INPUT)

    assert result.factors["B"] == 1.0
    assert result.factors["C"] == 1.0
    assert result.factors["A"] < 1.0


def test_factors_reproduce_the_final_weights_under_renormalisation() -> None:
    for weights in (CASE_A_INPUT, CASE_B_INPUT, CASE_C_INPUT, CASE_D_INPUT):
        result = cap_three_level(weights)
        capped_mass = {
            name: result.factors[name] * mass for name, mass in weights.items()
        }
        total = sum(capped_mass.values())

        assert {
            name: mass / total for name, mass in capped_mass.items()
        } == pytest.approx(result.weights, abs=TOL)


def test_a_company_held_at_its_weight_while_others_rose_is_scaled_down() -> None:
    # Case D never reduces A..E, but the free companies U2..U5 were lifted
    # four-fold and then again, so relative to the renormalised index the
    # untouched ladder companies were scaled down hard.  D = 0.036 / (0.144
    # * 35/34) = 17/70, and A's weight is unchanged, so c_A = 17/70.
    result = cap_three_level(CASE_D_INPUT)

    assert result.factors["A"] == pytest.approx(17.0 / 70.0, abs=TOL)
    assert result.factors["U2"] == 1.0


def test_factors_are_anchored_when_every_company_was_pinned() -> None:
    # Found by the property suite.  Nineteen companies at 2/39 and one at
    # 1/39: pass 1 pins all nineteen (five on the ladder, fourteen at 4% in
    # 2f) and lifts the twentieth to 18.4%, so stage 3 repeats; pass 2 pins
    # that one at 10% and the next at 9%.  Every company has now been
    # pinned at some point, so there is no untouched subset left to fix the
    # scale of the capping factors -- the usual denominator is 0/0.
    #
    # The factors are still determined: the convention is that the company
    # held back least carries c = 1, which the untouched subset satisfies
    # when there is one.  With none, anchor on that company directly.
    weights = {f"N{index:03d}": 2.0 / 39.0 for index in range(19)}
    weights["N019"] = 1.0 / 39.0

    result = cap_three_level(weights)

    assert factors_valid(result.factors) == []
    assert max(result.factors.values()) == 1.0
    capped_mass = {name: result.factors[name] * mass for name, mass in weights.items()}
    total = sum(capped_mass.values())
    assert {name: mass / total for name, mass in capped_mass.items()} == pytest.approx(
        result.weights, abs=TOL
    )


def test_a_pinned_company_never_held_back_keeps_a_factor_of_exactly_one() -> None:
    # Found by a stress probe over 30,000 vectors.  Stage 1 caps N000 from
    # 0.282 to 0.10 and lifts the other 24 to about 0.0416 each; stage 2b
    # then pins N001 at 9%, which is far above where it sits, so it is not
    # held back at all and its factor is exactly 1 in exact arithmetic.
    # The three roundings in ``final * D / m`` put it at 1.0000000000000002
    # instead -- outside the (0, 1] the convention promises, and on the
    # wrong side of the ``factor == 1.0`` test callers use to tell a capped
    # company from an untouched one.
    weights = {"N000": 0.2819889299271259}
    weights.update({f"N{index:03d}": 0.02991712791970309 for index in range(1, 25)})

    result = cap_three_level(weights)

    assert factors_valid(result.factors) == []
    assert result.factors["N001"] == 1.0
    assert result.factors["N000"] < 1.0


def test_the_constants_are_the_ladder_the_guide_publishes() -> None:
    assert three_level.INDIVIDUAL_CAP == 0.10
    assert three_level.LADDER_LEVELS == (0.10, 0.09, 0.08, 0.07, 0.06)
    assert three_level.TAIL_LEVEL == 0.04
    assert AGGREGATE_THRESHOLD == 0.05
    assert AGGREGATE_LIMIT == 0.40


def test_too_few_companies_for_the_ten_percent_cap_is_infeasible() -> None:
    # Eight companies capped at 10% can hold at most 80% of the index.
    with pytest.raises(InfeasibleCapError):
        cap_three_level({f"N{index}": 0.125 for index in range(8)})


def test_an_index_too_concentrated_for_the_ladder_is_infeasible() -> None:
    # Twelve equal companies at 8.33% each.  Every one is over 5%, so the
    # aggregate condition is breached and the ladder runs to 2f -- where the
    # seven companies from rank six down are all capped at 4%, leaving no
    # company free to receive the weight.  The ladder can hold at most
    # 0.10 + 0.09 + 0.08 + 0.07 + 0.06 + 7 * 0.04 = 0.68 of the index.
    with pytest.raises(InfeasibleCapError):
        cap_three_level({f"N{index:02d}": 1.0 / 12 for index in range(12)})


def test_a_universe_the_ladder_cannot_fit_is_infeasible_not_unconvergent() -> None:
    # Found by the property suite.  Twelve companies at 4/51 and six at
    # 1/102: eighteen companies, so the ladder can hold at most
    # 0.10 + 0.09 + 0.08 + 0.07 + 0.06 + 13 * 0.04 = 0.92 of the index and
    # the aggregate condition can never be met.  Unlike the twelve-company
    # case above, 2f always leaves a company under 4% to receive the
    # redistribution, so no single sub-stage can tell that the request is
    # impossible -- the procedure just oscillates between two states, and
    # the pass guard eventually stops it.
    #
    # "Ran 100 passes without settling" sends the caller looking for a
    # numerical problem.  The real answer is the one the twelve-company
    # case gets: this universe cannot satisfy this rule.
    weights = {f"N{index:03d}": 4.0 / 51.0 for index in range(12)}
    weights.update({f"N{index:03d}": 1.0 / 102.0 for index in range(12, 18)})

    with pytest.raises(InfeasibleCapError, match="0.92"):
        cap_three_level(weights)


def test_malformed_weight_vectors_are_rejected_as_input() -> None:
    with pytest.raises(CappingInputError):
        cap_three_level({})
    with pytest.raises(CappingInputError, match="ZERO"):
        cap_three_level({"ZERO": 0.0, **{f"N{i}": 0.1 for i in range(10)}})
    with pytest.raises(CappingInputError, match="100"):
        cap_three_level({f"N{index}": 10.0 for index in range(10)})


def test_refusing_to_iterate_past_the_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    # DECISIONS.md section 3.  Case D needs two passes of stage 2, so with
    # the guard lowered to one the engine must fail loudly rather than hand
    # back a vector that still breaches the aggregate condition.
    monkeypatch.setattr(three_level, "MAX_ITERATIONS", 1)

    with pytest.raises(ConvergenceError):
        cap_three_level(CASE_D_INPUT)
