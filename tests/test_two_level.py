"""Tests for rule 4.3 two-level capping.

Guide v5.2 (June 2026), rule 4.3, read back off
``corpus/capping-methodology-guide.pdf`` page 11:

    Step 1: Cap the largest company's weight
    If the largest company's weight exceeds x%, cap it at x%.
    Step 2: Calculate weights for the remaining companies
    Any remaining company whose index weight is greater than y% is capped
    at y%.
    The excess weight generated from Steps 1 & 2 is distributed across
    uncapped companies of the index. This process is repeated until the
    largest company does not exceed x% and all other remaining company's
    weights do not exceed y%.

Every expected number is computed by hand in a comment above the
assertion, so a failure tells you whether the engine or the arithmetic is
wrong.  The worked cases are reused by the iteration-count, factor and
trace tests further down.
"""

import pytest

from capengine import two_level
from capengine.errors import (
    CappingInputError,
    ConvergenceError,
    InfeasibleCapError,
)
from capengine.single_level import cap_single_level
from capengine.two_level import cap_two_level

# The UCITS 30/18 pair from guide rule 4.2.1, used for every worked case:
#   "If the largest company in the index has a weight greater than 30%, it
#    will be capped at 30%.  Any remaining companies in the index that have
#    a weight greater than 18% will be capped at 18%."
X = 0.30
Y = 0.18

# Case A -- both levels bite in the same round, six names.
#   input   A 0.38  B 0.22  C 0.10  D 0.10  E 0.10  F 0.10
#   A is the largest company, so its level is x = 0.30, not y: it breaches
#   by 0.08.  B is a "remaining company" at level y = 0.18 and breaches by
#   0.04.  Excess = 0.12, free mass = 0.40, so the lift is 0.52 / 0.40 = 1.3.
#     C..F -> 0.10 * 1.3 = 0.13    (0.13 <= 0.18, so nothing cascades)
#   Sum check: 0.30 + 0.18 + 4 * 0.13 = 0.48 + 0.52 = 1.00
CASE_A_INPUT = {"A": 0.38, "B": 0.22, "C": 0.10, "D": 0.10, "E": 0.10, "F": 0.10}
CASE_A_WEIGHTS = {"A": 0.30, "B": 0.18, "C": 0.13, "D": 0.13, "E": 0.13, "F": 0.13}

# Case B -- the largest company is left above y, which single-level capping
# would never allow.
#   input   A 0.28  B 0.20  C 0.13  D 0.13  E 0.13  F 0.13
#   A is the largest at 0.28, which does not exceed x = 0.30, so step 1
#   caps nothing.  B breaches y and is capped at 0.18, freeing 0.02 over a
#   free mass of 0.80: the lift is 0.82 / 0.80 = 1.025.
#     A -> 0.28  * 1.025 = 0.287     (still under x, so still no breach)
#     C..F -> 0.13 * 1.025 = 0.13325
#   Sum check: 0.18 + 0.287 + 4 * 0.13325 = 0.467 + 0.533 = 1.00
CASE_B_INPUT = {"A": 0.28, "B": 0.20, "C": 0.13, "D": 0.13, "E": 0.13, "F": 0.13}
CASE_B_WEIGHTS = {
    "A": 0.287,
    "B": 0.18,
    "C": 0.13325,
    "D": 0.13325,
    "E": 0.13325,
    "F": 0.13325,
}

# Case C -- the cascade: redistribution pushes a third company over y.
#   input   A 0.40  B 0.20  C 0.16  D 0.08  E 0.08  F 0.08
#   Round 1: A -> 0.30 (excess 0.10) and B -> 0.18 (excess 0.02); excess
#   0.12 over a free mass of 0.40, so the lift is 0.52 / 0.40 = 1.3.
#     C -> 0.16 * 1.3 = 0.208   <- now over y
#     D..F -> 0.08 * 1.3 = 0.104
#   Round 2: C is capped at 0.18, freeing 0.028 over a free mass of
#   3 * 0.104 = 0.312, so the lift is 0.34 / 0.312.
#     D..F -> 0.104 * 0.34 / 0.312 = 0.03536 / 0.312 = 17 / 150
#   Sum check: 0.30 + 0.18 + 0.18 + 3 * (17/150) = 0.66 + 0.34 = 1.00
CASE_C_INPUT = {"A": 0.40, "B": 0.20, "C": 0.16, "D": 0.08, "E": 0.08, "F": 0.08}
CASE_C_WEIGHTS = {
    "A": 0.30,
    "B": 0.18,
    "C": 0.18,
    "D": 17.0 / 150.0,
    "E": 17.0 / 150.0,
    "F": 17.0 / 150.0,
}

TOL = 1e-12


def test_largest_company_takes_x_and_the_rest_take_y() -> None:
    result = cap_two_level(CASE_A_INPUT, X, Y)

    assert result.weights == pytest.approx(CASE_A_WEIGHTS, abs=TOL)


def test_largest_company_may_sit_above_y_when_it_is_under_x() -> None:
    # The whole point of the two-level rule: A finishes at 0.287, well
    # above y.  Single-level capping at y would have pinned it to 0.18.
    result = cap_two_level(CASE_B_INPUT, X, Y)

    assert result.weights == pytest.approx(CASE_B_WEIGHTS, abs=TOL)
    assert result.weights["A"] > Y


def test_redistribution_cascades_onto_a_third_company() -> None:
    result = cap_two_level(CASE_C_INPUT, X, Y)

    assert result.weights == pytest.approx(CASE_C_WEIGHTS, abs=TOL)


def test_redistribution_is_pro_rata_and_not_an_equal_split() -> None:
    # DECISIONS.md section 4.  Rule 4.3 says only that the excess "is
    # distributed across uncapped companies of the index", so the basis is
    # ours to choose; this is the case that proves which one was chosen.
    # It needs *unequal* free companies -- where they are equal, an equal
    # split and a pro-rata lift agree, and case C above cannot tell them
    # apart at all.
    #   input   A 0.40  B 0.20  C 0.14  D 0.10  E 0.09  F 0.07
    #   Round 1: A -> 0.30 (excess 0.10) and B -> 0.18 (excess 0.02).  The
    #   0.12 lands on a free mass of 0.40, a lift of 0.52 / 0.40 = 1.3:
    #     C -> 0.182   <- over y, so a second round follows
    #     D -> 0.13    E -> 0.117    F -> 0.091
    #   Round 2: C is capped at 0.18, freeing 0.002 over a free mass of
    #   0.13 + 0.117 + 0.091 = 0.338, a lift of 0.34 / 0.338 = 170/169.
    #   Every one of D, E and F is a multiple of 0.013, so the results fall
    #   out over 13:
    #     D -> 0.13  * 170/169 = 1.7  / 13
    #     E -> 0.117 * 170/169 = 1.53 / 13
    #     F -> 0.091 * 170/169 = 1.19 / 13
    #   Sum check: 0.66 + (1.7 + 1.53 + 1.19)/13 = 0.66 + 0.34 = 1.00
    #
    #   An equal split would hand each free company 0.12 / 4 = 0.03 in
    #   round 1, leaving C on 0.17 -- under y, so there is no second round
    #   at all -- and finish A 0.30, B 0.18, C 0.17, D 0.13, E 0.12,
    #   F 0.10.  The two readings differ by 0.01 of index weight and by a
    #   whole round.
    weights = {"A": 0.40, "B": 0.20, "C": 0.14, "D": 0.10, "E": 0.09, "F": 0.07}

    result = cap_two_level(weights, X, Y)

    assert result.weights == pytest.approx(
        {
            "A": 0.30,
            "B": 0.18,
            "C": 0.18,
            "D": 1.7 / 13.0,
            "E": 1.53 / 13.0,
            "F": 1.19 / 13.0,
        },
        abs=TOL,
    )
    assert result.iterations == 2


def test_capping_a_capped_result_again_changes_nothing() -> None:
    once = cap_two_level(CASE_C_INPUT, X, Y)
    twice = cap_two_level(once.weights, X, Y)

    assert twice.weights == pytest.approx(once.weights, abs=TOL)
    assert twice.iterations == 0


def test_iterations_count_the_rounds_that_actually_capped_something() -> None:
    assert cap_two_level(CASE_A_INPUT, X, Y).iterations == 1
    assert cap_two_level(CASE_B_INPUT, X, Y).iterations == 1
    assert cap_two_level(CASE_C_INPUT, X, Y).iterations == 2


def test_the_largest_company_is_chosen_by_input_order_when_weights_tie() -> None:
    # DECISIONS.md section 1: "largest" is ranked by weight descending with
    # ties broken by input order.  A and B are both at 0.20, so whichever
    # comes first in the mapping gets the x allowance and keeps its weight,
    # while the other is capped at y = 0.18.
    #   B capped at 0.18 frees 0.02 over a free mass of 0.80, a lift of
    #   0.82 / 0.80 = 1.025:  A -> 0.205, C..F -> 0.15375.
    tail = {"C": 0.15, "D": 0.15, "E": 0.15, "F": 0.15}
    weights = {"A": 0.20, "B": 0.20, **tail}
    reversed_weights = {"B": 0.20, "A": 0.20, **tail}

    first = cap_two_level(weights, X, Y)
    second = cap_two_level(reversed_weights, X, Y)

    assert first.weights["A"] == pytest.approx(0.205, abs=TOL)
    assert first.weights["B"] == pytest.approx(0.18, abs=TOL)
    assert second.weights["B"] == pytest.approx(0.205, abs=TOL)
    assert second.weights["A"] == pytest.approx(0.18, abs=TOL)


def test_the_x_allowance_stays_with_the_company_that_was_largest_on_input() -> None:
    # DECISIONS.md section 7.  Redistribution can lift a company past the
    # one pinned at x, so "the largest company" has to mean the largest on
    # input, not whoever leads at the top of each round.
    #   input   A 0.40  B 0.40  C 0.16  D 0.02  E 0.01  F 0.01
    #   Round 1: A takes rank 1 on input order and is capped at 0.30
    #   (excess 0.10); B is a remaining company and is capped at 0.18
    #   (excess 0.22).  The 0.32 lands on a free mass of 0.20, a lift of
    #   0.52 / 0.20 = 2.6:
    #     C -> 0.416   D -> 0.052   E, F -> 0.026
    #   C is now heavier than the company sitting on x.
    #   Round 2: C is still a remaining company, so it is capped at 0.18,
    #   freeing 0.236 over 0.104 -- a lift of 0.34 / 0.104:
    #     D -> 0.17    E, F -> 0.085
    #   Re-electing the largest company each round would instead hand C the
    #   x allowance in round 2 and finish A 0.30, B 0.18, C 0.30, D 0.11,
    #   E 0.055, F 0.055 -- two companies above y, which the rule's own
    #   termination condition ("all other remaining company's weights do
    #   not exceed y%") never accepts.
    weights = {"A": 0.40, "B": 0.40, "C": 0.16, "D": 0.02, "E": 0.01, "F": 0.01}

    result = cap_two_level(weights, X, Y)

    assert result.weights == pytest.approx(
        {"A": 0.30, "B": 0.18, "C": 0.18, "D": 0.17, "E": 0.085, "F": 0.085}, abs=TOL
    )
    above = [name for name, weight in result.weights.items() if weight > Y + TOL]
    assert above == ["A"]


def test_weight_exactly_at_either_level_is_not_a_breach() -> None:
    # DECISIONS.md section 2: both of rule 4.3's comparisons are strict.  A
    # sits exactly on x and B exactly on y, so neither is touched.
    weights = {"A": 0.30, "B": 0.18, "C": 0.18, "D": 0.18, "E": 0.16}

    result = cap_two_level(weights, X, Y)

    assert result.weights == pytest.approx(weights, abs=TOL)
    assert result.iterations == 0


def test_equal_levels_reduce_to_single_level_capping() -> None:
    # With x = y the largest company's allowance disappears and rule 4.3
    # degenerates into rule 4.4, which is a useful cross-check on both.
    expected = cap_single_level(CASE_C_INPUT, Y)

    result = cap_two_level(CASE_C_INPUT, Y, Y)

    assert result.weights == pytest.approx(expected.weights, abs=TOL)
    assert result.factors == pytest.approx(expected.factors, abs=TOL)


# Capping factors follow the index-provider convention:
# final_i = c_i * m_i / sum_j(c_j * m_j) with c = 1 for uncapped names, so
# c_i = final_i * D / m_i with D = sum_J(m_j) / sum_J(final_j) over the
# uncapped subset J.
#   Case A: J = {C, D, E, F}.  D = 0.40 / 0.52 = 10/13
#           c_A = 0.30 * (10/13) / 0.38 = 3.0 / 4.94
#           c_B = 0.18 * (10/13) / 0.22 = 1.8 / 2.86
CASE_A_FACTORS = {
    "A": 3.0 / 4.94,
    "B": 1.8 / 2.86,
    "C": 1.0,
    "D": 1.0,
    "E": 1.0,
    "F": 1.0,
}


def test_capping_factors_scale_input_mass_onto_the_final_weights() -> None:
    assert cap_two_level(CASE_A_INPUT, X, Y).factors == pytest.approx(
        CASE_A_FACTORS, abs=TOL
    )


def test_uncapped_names_keep_a_factor_of_exactly_one() -> None:
    # Exactly 1.0, not approximately: downstream code tells capped from
    # uncapped by comparing against 1.0.
    result = cap_two_level(CASE_B_INPUT, X, Y)

    assert result.factors["A"] == 1.0
    assert result.factors["C"] == 1.0
    assert result.factors["B"] < 1.0


def test_factors_reproduce_the_final_weights_under_renormalisation() -> None:
    for weights in (CASE_A_INPUT, CASE_B_INPUT, CASE_C_INPUT):
        result = cap_two_level(weights, X, Y)
        capped_mass = {
            name: result.factors[name] * mass for name, mass in weights.items()
        }
        total = sum(capped_mass.values())

        assert {
            name: mass / total for name, mass in capped_mass.items()
        } == pytest.approx(result.weights, abs=TOL)


def test_trace_records_one_line_per_round_naming_each_level_applied() -> None:
    # A round can apply both levels at once, so the line has to say which
    # level each company was pinned at -- "capped A, B at 0.18" would be a
    # lie about A.  Heaviest first, as in rule 4.4's trace.
    assert cap_two_level(CASE_A_INPUT, X, Y).trace == [
        "iter 1: capped A at 0.3, B at 0.18; redistributed 0.12",
    ]
    assert cap_two_level(CASE_C_INPUT, X, Y).trace == [
        "iter 1: capped A at 0.3, B at 0.18; redistributed 0.12",
        "iter 2: capped C at 0.18; redistributed 0.028",
    ]


def test_trace_is_empty_when_nothing_is_capped() -> None:
    weights = {"A": 0.30, "B": 0.18, "C": 0.18, "D": 0.18, "E": 0.16}

    assert cap_two_level(weights, X, Y).trace == []


def test_trace_line_stays_readable_when_a_whole_index_is_capped() -> None:
    # Naming every company in a round produces a trace line thousands of
    # characters long, which is unreadable in a log and useless in a
    # constituent-level explanation.
    # Forty equal names at 0.025.  The first takes the x allowance and the
    # other 39 all breach y = 0.024 in one round.
    weights = {f"N{index:04d}": 1.0 / 40 for index in range(40)}

    trace = cap_two_level(weights, 0.30, 0.024).trace

    assert len(trace) == 1
    assert len(trace[0]) < 300
    assert "39" in trace[0]


def test_levels_too_small_for_the_constituent_count_are_infeasible() -> None:
    # Four companies can hold at most x + 3y = 0.30 + 0.54 = 0.84 < 1.
    with pytest.raises(InfeasibleCapError):
        cap_two_level({"A": 0.4, "B": 0.3, "C": 0.2, "D": 0.1}, X, Y)


def test_a_lower_level_above_the_upper_one_is_rejected() -> None:
    # Rule 4.3 gives the largest company the looser level; x below y would
    # cap the largest company harder than everyone else, which is not the
    # rule being implemented and is far more likely to be swapped arguments.
    with pytest.raises(CappingInputError, match="0.18"):
        cap_two_level(CASE_A_INPUT, Y, X)


def test_levels_outside_the_unit_interval_are_rejected() -> None:
    with pytest.raises(CappingInputError):
        cap_two_level(CASE_A_INPUT, 1.5, Y)
    with pytest.raises(CappingInputError):
        cap_two_level(CASE_A_INPUT, X, 0.0)
    with pytest.raises(CappingInputError):
        cap_two_level(CASE_A_INPUT, X, -0.1)


def test_malformed_weight_vectors_are_rejected_as_input() -> None:
    with pytest.raises(CappingInputError):
        cap_two_level({}, X, Y)
    with pytest.raises(CappingInputError, match="ZERO"):
        cap_two_level({"A": 0.6, "ZERO": 0.0, "C": 0.4}, X, Y)
    with pytest.raises(CappingInputError, match="100"):
        cap_two_level({"A": 50.0, "B": 30.0, "C": 20.0}, X, Y)


def test_refusing_to_iterate_past_the_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    # DECISIONS.md section 3: case C needs two rounds, so with the guard
    # lowered to one the engine must fail loudly rather than hand back a
    # vector that still breaches y.
    monkeypatch.setattr(two_level, "MAX_ITERATIONS", 1)

    with pytest.raises(ConvergenceError):
        cap_two_level(CASE_C_INPUT, X, Y)
