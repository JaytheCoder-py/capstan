"""Tests for rule 4.4 single-level company capping.

Every expected number here is computed by hand in a comment above the
assertion, so a failure tells you whether the engine or the arithmetic is
wrong.  The four worked cases are reused across the iteration-count,
capping-factor, and trace tests further down.
"""

import pytest

from capengine import single_level
from capengine.errors import (
    CappingInputError,
    ConvergenceError,
    InfeasibleCapError,
)
from capengine.single_level import cap_single_level

# Case A — one breacher, one round, three names.
#   input   A 0.50  B 0.30  C 0.20      cap 0.40
#   A breaches (0.50 > 0.40); pin it at 0.40, freeing excess 0.10.
#   Uncapped mass = 0.30 + 0.20 = 0.50, so the lift is 0.10 / 0.50 = 0.20.
#   B -> 0.30 + 0.10 * (0.30 / 0.50) = 0.30 + 0.06 = 0.36
#   C -> 0.20 + 0.10 * (0.20 / 0.50) = 0.20 + 0.04 = 0.24
#   Neither breaches 0.40, so the process stops after one round.
CASE_A_INPUT = {"A": 0.50, "B": 0.30, "C": 0.20}
CASE_A_CAP = 0.40
CASE_A_WEIGHTS = {"A": 0.40, "B": 0.36, "C": 0.24}

# Case B — two breachers capped in the same round, four names.
#   input   AAPL 0.35  MSFT 0.40  NVDA 0.15  AMZN 0.10      cap 0.30
#   MSFT (0.40) and AAPL (0.35) both breach; pin both at 0.30.
#   Excess = (0.40 - 0.30) + (0.35 - 0.30) = 0.10 + 0.05 = 0.15
#   Uncapped mass = 0.15 + 0.10 = 0.25
#   NVDA -> 0.15 + 0.15 * (0.15 / 0.25) = 0.15 + 0.09 = 0.24
#   AMZN -> 0.10 + 0.15 * (0.10 / 0.25) = 0.10 + 0.06 = 0.16
#   0.24 <= 0.30, so one round again.  Note the input order (AAPL first)
#   differs from the descending-weight order (MSFT first).
CASE_B_INPUT = {"AAPL": 0.35, "MSFT": 0.40, "NVDA": 0.15, "AMZN": 0.10}
CASE_B_CAP = 0.30
CASE_B_WEIGHTS = {"AAPL": 0.30, "MSFT": 0.30, "NVDA": 0.24, "AMZN": 0.16}

# Case C — the cascade: redistribution pushes a second name over the cap.
#   input   A 0.50  B 0.25  C 0.15  D 0.10      cap 0.30
#   Round 1: only A breaches; pin at 0.30, excess 0.20, uncapped mass 0.50.
#     B -> 0.25 + 0.20 * (0.25 / 0.50) = 0.25 + 0.10 = 0.35   <- now over cap
#     C -> 0.15 + 0.20 * (0.15 / 0.50) = 0.15 + 0.06 = 0.21
#     D -> 0.10 + 0.20 * (0.10 / 0.50) = 0.10 + 0.04 = 0.14
#   Round 2: B breaches at 0.35; pin at 0.30, excess 0.05, uncapped mass
#   0.21 + 0.14 = 0.35.
#     C -> 0.21 + 0.05 * (0.21 / 0.35) = 0.21 + 0.03 = 0.24
#     D -> 0.14 + 0.05 * (0.14 / 0.35) = 0.14 + 0.02 = 0.16
#   Nothing breaches, so the process stops after two rounds.
CASE_C_INPUT = {"A": 0.50, "B": 0.25, "C": 0.15, "D": 0.10}
CASE_C_CAP = 0.30
CASE_C_WEIGHTS = {"A": 0.30, "B": 0.30, "C": 0.24, "D": 0.16}

# Case D — case C's own output fed back in: nothing breaches 0.30, so the
# capped vector is a fixpoint of the procedure.
CASE_D_INPUT = {"A": 0.30, "B": 0.30, "C": 0.24, "D": 0.16}
CASE_D_CAP = 0.30

TOL = 1e-12


def test_single_breacher_is_capped_and_its_excess_redistributed_pro_rata() -> None:
    result = cap_single_level(CASE_A_INPUT, CASE_A_CAP)

    assert result.weights == pytest.approx(CASE_A_WEIGHTS, abs=TOL)


def test_two_breachers_are_capped_in_the_same_round() -> None:
    result = cap_single_level(CASE_B_INPUT, CASE_B_CAP)

    assert result.weights == pytest.approx(CASE_B_WEIGHTS, abs=TOL)


def test_redistribution_cascades_onto_a_second_breacher() -> None:
    result = cap_single_level(CASE_C_INPUT, CASE_C_CAP)

    assert result.weights == pytest.approx(CASE_C_WEIGHTS, abs=TOL)


def test_already_capped_weights_are_returned_unchanged() -> None:
    result = cap_single_level(CASE_D_INPUT, CASE_D_CAP)

    assert result.weights == pytest.approx(CASE_D_INPUT, abs=TOL)


def test_capping_a_capped_result_again_changes_nothing() -> None:
    once = cap_single_level(CASE_C_INPUT, CASE_C_CAP)
    twice = cap_single_level(once.weights, CASE_C_CAP)

    assert twice.weights == pytest.approx(once.weights, abs=TOL)


def test_weight_exactly_at_the_cap_is_not_a_breach() -> None:
    # DECISIONS.md §2: rule 4.4.1 caps companies whose weight is *greater
    # than* y%, so a name sitting exactly on the cap is left alone.  Under a
    # `>=` reading both names here would be capped instead.
    result = cap_single_level({"A": 0.5, "B": 0.5}, 0.5)

    assert result.weights == pytest.approx({"A": 0.5, "B": 0.5}, abs=TOL)


def test_iterations_count_the_rounds_that_actually_capped_something() -> None:
    # Cases A and B settle in one round (B caps two names at once, which is
    # still one round); case C needs a second round for the name that
    # redistribution pushed over; case D caps nothing at all.
    assert cap_single_level(CASE_A_INPUT, CASE_A_CAP).iterations == 1
    assert cap_single_level(CASE_B_INPUT, CASE_B_CAP).iterations == 1
    assert cap_single_level(CASE_C_INPUT, CASE_C_CAP).iterations == 2
    assert cap_single_level(CASE_D_INPUT, CASE_D_CAP).iterations == 0


# Capping factors follow the index-provider convention: c is applied to the
# constituent's mass and the index is then renormalised, so
# final_i = c_i * m_i / sum_j(c_j * m_j) with c = 1 for uncapped names.  That
# fixes c for the capped names: since final_j = m_j / D for every uncapped j,
# the common denominator is D = sum_J(m_j) / sum_J(final_j), and therefore
# c_i = final_i * D / m_i.
#
#   Case A: J = {B, C}.  D = (0.30 + 0.20) / (0.36 + 0.24) = 0.50 / 0.60 = 5/6
#           c_A = 0.40 * (5/6) / 0.50 = (1/3) / 0.50 = 2/3
#   Case B: J = {NVDA, AMZN}.  D = 0.25 / 0.40 = 0.625
#           c_MSFT = 0.30 * 0.625 / 0.40 = 0.1875 / 0.40 = 0.46875
#           c_AAPL = 0.1875 / 0.35 = 15/28
#   Case C: J = {C, D}.  D = 0.25 / 0.40 = 0.625
#           c_A = 0.1875 / 0.50 = 0.375
#           c_B = 0.1875 / 0.25 = 0.75
CASE_A_FACTORS = {"A": 2.0 / 3.0, "B": 1.0, "C": 1.0}
CASE_B_FACTORS = {"AAPL": 15.0 / 28.0, "MSFT": 0.46875, "NVDA": 1.0, "AMZN": 1.0}
CASE_C_FACTORS = {"A": 0.375, "B": 0.75, "C": 1.0, "D": 1.0}


def test_capping_factors_scale_input_mass_onto_the_final_weights() -> None:
    assert cap_single_level(CASE_A_INPUT, CASE_A_CAP).factors == pytest.approx(
        CASE_A_FACTORS, abs=TOL
    )
    assert cap_single_level(CASE_B_INPUT, CASE_B_CAP).factors == pytest.approx(
        CASE_B_FACTORS, abs=TOL
    )
    # Case C's B entered under the cap (0.25 < 0.30) and was only pushed over
    # by round 1's redistribution, so it still earns a factor below 1.
    assert cap_single_level(CASE_C_INPUT, CASE_C_CAP).factors == pytest.approx(
        CASE_C_FACTORS, abs=TOL
    )


def test_uncapped_names_keep_a_factor_of_exactly_one() -> None:
    # Exactly 1.0, not approximately: an uncapped constituent's mass must
    # pass through the capping stage untouched, and downstream code tells
    # capped from uncapped by comparing against 1.0.
    result = cap_single_level(CASE_C_INPUT, CASE_C_CAP)

    assert result.factors["C"] == 1.0
    assert result.factors["D"] == 1.0
    assert cap_single_level(CASE_D_INPUT, CASE_D_CAP).factors == {
        "A": 1.0,
        "B": 1.0,
        "C": 1.0,
        "D": 1.0,
    }


def test_capped_names_get_a_factor_strictly_below_one() -> None:
    result = cap_single_level(CASE_C_INPUT, CASE_C_CAP)

    assert result.factors["A"] < 1.0
    assert result.factors["B"] < 1.0


def test_factors_reproduce_the_final_weights_under_renormalisation() -> None:
    # The binding definition of a capping factor: apply c to each
    # constituent's mass, renormalise, and the published weights fall out.
    for weights, cap in (
        (CASE_A_INPUT, CASE_A_CAP),
        (CASE_B_INPUT, CASE_B_CAP),
        (CASE_C_INPUT, CASE_C_CAP),
    ):
        result = cap_single_level(weights, cap)
        capped_mass = {
            name: result.factors[name] * mass for name, mass in weights.items()
        }
        total = sum(capped_mass.values())

        assert {
            name: mass / total for name, mass in capped_mass.items()
        } == pytest.approx(result.weights, abs=TOL)


def test_capping_factor_matches_the_e13_closed_form() -> None:
    # Guide v5.2 E.13:  c_i = y * sum_{j in J}(p_j s_j f_j) / (I * p_i s_i f_i)
    # where J is the uncapped subset, p*s*f is the constituent's mass (input
    # weight, up to the common scale that cancels in the ratio), and I is the
    # share of the index held by all uncapped constituents.  I is the
    # *post-capping* share — the only reading under which E.13 agrees with the
    # iterative procedure — which is 1 minus the mass parked on the cap.
    #
    # Cases A and B settle in a single round, which is the regime the brief
    # nominates for this cross-check.
    for weights, cap in ((CASE_A_INPUT, CASE_A_CAP), (CASE_B_INPUT, CASE_B_CAP)):
        result = cap_single_level(weights, cap)
        capped = [name for name in weights if result.factors[name] != 1.0]
        uncapped_mass = sum(
            mass for name, mass in weights.items() if name not in capped
        )
        index_share_uncapped = 1.0 - len(capped) * cap

        for name in capped:
            closed_form = (
                cap * uncapped_mass / (index_share_uncapped * weights[name])
            )
            assert result.factors[name] == pytest.approx(closed_form, abs=TOL)


def test_trace_records_one_line_per_capping_round() -> None:
    # One line per round, naming what was capped and how much weight moved.
    # A later task builds constituent-level explanations on these lines, so
    # the wording is pinned here rather than merely smoke-tested.
    assert cap_single_level(CASE_A_INPUT, CASE_A_CAP).trace == [
        "iter 1: capped A at 0.4; redistributed 0.1",
    ]
    assert cap_single_level(CASE_C_INPUT, CASE_C_CAP).trace == [
        "iter 1: capped A at 0.3; redistributed 0.2",
        "iter 2: capped B at 0.3; redistributed 0.05",
    ]


def test_trace_names_co_capped_companies_heaviest_first() -> None:
    # MSFT (0.40) outweighs AAPL (0.35) but is listed second in the input,
    # so this pins the ordering as descending weight rather than input
    # order — the same ranking rule as DECISIONS.md §1.
    assert cap_single_level(CASE_B_INPUT, CASE_B_CAP).trace == [
        "iter 1: capped MSFT, AAPL at 0.3; redistributed 0.15",
    ]


def test_trace_is_empty_when_nothing_is_capped() -> None:
    assert cap_single_level(CASE_D_INPUT, CASE_D_CAP).trace == []


def test_trace_line_stays_readable_when_a_whole_index_is_capped() -> None:
    # A review round can cap hundreds of companies at once, and naming every
    # one produces a trace line thousands of characters long -- unreadable in
    # a log and useless as the basis of a constituent-level explanation.
    #   30 names at 0.03 all breach a 0.026 cap, freeing 0.12 onto the ten
    #   names at 0.01, which is a lift of 0.22 / 0.10 = 2.2 to 0.022 each.
    weights = {f"BIG{index:02d}": 0.03 for index in range(30)}
    weights.update({f"SML{index:02d}": 0.01 for index in range(10)})

    trace = cap_single_level(weights, 0.026).trace

    assert len(trace) == 1
    assert len(trace[0]) < 300
    assert "30" in trace[0]


def test_overshoot_smaller_than_eps_is_not_a_breach() -> None:
    # DECISIONS.md §3: the rule's "greater than y%" needs a numeric
    # tolerance, or float noise a thousand times smaller than a basis point
    # triggers a capping round.  A overshoots by 5e-13 < EPS, so the engine
    # must return the input untouched — exactly, having done no arithmetic.
    original = {"A": 0.5 + 5e-13, "B": 0.5 - 5e-13}

    result = cap_single_level(original, 0.5)

    assert result.weights == original


def test_refusing_to_iterate_past_the_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    # DECISIONS.md §3: the rule's "repeated until no company weight exceeds
    # y%" states no bound, so the engine carries MAX_ITERATIONS.  Case C
    # needs two rounds; with the guard lowered to one, the engine must fail
    # loudly rather than hand back a vector that still breaches the cap.
    monkeypatch.setattr(single_level, "MAX_ITERATIONS", 1)

    with pytest.raises(ConvergenceError):
        cap_single_level(CASE_C_INPUT, CASE_C_CAP)


def test_cap_too_small_for_the_constituent_count_is_infeasible() -> None:
    # Three names can never all sit at or below 30%: 3 * 0.30 = 0.90 < 1.
    with pytest.raises(InfeasibleCapError):
        cap_single_level({"A": 0.5, "B": 0.3, "C": 0.2}, 0.30)


def test_empty_weights_are_rejected_as_input_not_as_an_infeasible_cap() -> None:
    # Diagnosing "no constituents" as "your cap is too tight" would send the
    # caller looking at the scheme instead of at the universe.
    with pytest.raises(CappingInputError):
        cap_single_level({}, 0.10)


def test_non_positive_weights_are_rejected() -> None:
    # Pro-rata redistribution divides by the uncapped mass and shares it out
    # by weight; a zero or negative constituent makes both meaningless.
    with pytest.raises(CappingInputError, match="ZERO"):
        cap_single_level({"A": 0.6, "ZERO": 0.0, "C": 0.4}, 0.60)
    with pytest.raises(CappingInputError, match="NEG"):
        cap_single_level({"A": 1.1, "NEG": -0.1}, 0.60)


def test_rejection_message_stays_readable_when_most_names_are_bad() -> None:
    # A malformed upstream vector can have thousands of bad rows.  Naming
    # every one produces a multi-kilobyte exception that buries the
    # diagnosis, so the listing is truncated and the total reported.
    weights = {f"N{index:04d}": 0.0 for index in range(2000)}
    weights["GOOD"] = 1.0

    with pytest.raises(CappingInputError) as caught:
        cap_single_level(weights, 0.5)

    message = str(caught.value)
    assert len(message) < 300
    assert "2000" in message


def test_cap_outside_the_unit_interval_is_rejected() -> None:
    with pytest.raises(CappingInputError):
        cap_single_level(CASE_A_INPUT, 0.0)
    with pytest.raises(CappingInputError):
        cap_single_level(CASE_A_INPUT, -0.1)
    with pytest.raises(CappingInputError):
        cap_single_level(CASE_A_INPUT, 1.5)


def test_weights_that_do_not_sum_to_one_are_rejected() -> None:
    # Percentages are the obvious mistake, and silently capping them would
    # produce a plausible-looking vector off by a factor of 100.
    with pytest.raises(CappingInputError, match="100"):
        cap_single_level({"A": 50.0, "B": 30.0, "C": 20.0}, 0.40)


def test_weights_summing_to_one_within_float_noise_are_accepted() -> None:
    # Normalising an upstream vector cannot land on exactly 1.0 every time,
    # so the check leaves room proportional to the constituent count.
    weights = {"A": 0.5, "B": 0.3, "C": 0.2 + 1e-13}

    assert cap_single_level(weights, 0.40).iterations == 1
