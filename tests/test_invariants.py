"""Tests for the capping postcondition checks.

Every function in ``capengine.invariants`` returns a list of violation
messages, so each is tested twice: once on input that satisfies the
postcondition (expects no violations) and once on input that breaks it
(expects a violation naming the offender).  A checker that never fires
would pass the first test and fail the second.
"""

import math

from capengine.invariants import (
    aggregate_within,
    factors_positive,
    factors_reproduce_weights,
    factors_valid,
    proportions_preserved,
    respects_cap,
    sums_to_one,
)


def test_sums_to_one_accepts_weights_that_sum_to_one() -> None:
    assert sums_to_one({"A": 0.5, "B": 0.3, "C": 0.2}, tol=1e-12) == []


def test_sums_to_one_reports_weights_that_sum_short() -> None:
    violations = sums_to_one({"A": 0.5, "B": 0.3, "C": 0.1}, tol=1e-12)

    assert len(violations) == 1
    assert "0.9" in violations[0]


def test_sums_to_one_reports_weights_that_sum_over() -> None:
    assert sums_to_one({"A": 0.6, "B": 0.6}, tol=1e-12) != []


def test_sums_to_one_accepts_drift_inside_the_tolerance() -> None:
    assert sums_to_one({"A": 0.5, "B": 0.5 + 1e-13}, tol=1e-12) == []


def test_respects_cap_accepts_weights_at_or_below_the_cap() -> None:
    # B sits exactly on the cap, which is compliant: the rule caps weights
    # that are *greater* than y%, per guide v5.2 rule 4.4.1.
    assert respects_cap({"A": 0.2, "B": 0.3, "C": 0.5}, cap=0.5, tol=1e-12) == []


def test_respects_cap_reports_every_name_over_the_cap() -> None:
    violations = respects_cap({"A": 0.6, "B": 0.35, "C": 0.05}, cap=0.3, tol=1e-12)

    assert len(violations) == 2
    assert any("A" in message for message in violations)
    assert any("B" in message for message in violations)


def test_respects_cap_accepts_an_overshoot_inside_the_tolerance() -> None:
    assert respects_cap({"A": 0.5 + 1e-13, "B": 0.5}, cap=0.5, tol=1e-12) == []


def test_factors_valid_accepts_factors_in_the_half_open_unit_interval() -> None:
    assert factors_valid({"A": 1.0, "B": 0.5, "C": 1e-9}) == []


def test_factors_valid_reports_factors_outside_the_unit_interval() -> None:
    violations = factors_valid({"ZERO": 0.0, "NEG": -0.1, "OVER": 1.5, "OK": 1.0})

    assert len(violations) == 3
    assert not any("OK" in message for message in violations)


def test_factors_valid_reports_a_nan_factor() -> None:
    assert factors_valid({"A": math.nan}) != []


def test_factors_positive_accepts_a_factor_above_one() -> None:
    # MSCI's 10/40 procedure forces group entities onto its limits from
    # either side, so a factor above 1 is published behaviour there and
    # ``factors_valid`` is the wrong check (DECISIONS.md section 13).
    assert factors_positive({"UP": 1.0345, "FLAT": 1.0, "DOWN": 0.75}) == []


def test_factors_positive_reports_a_deleted_or_reversed_constituent() -> None:
    violations = factors_positive({"ZERO": 0.0, "NEG": -0.1, "OK": 2.0})

    assert len(violations) == 2
    assert not any("OK" in message for message in violations)


def test_factors_positive_reports_nan_and_infinity() -> None:
    assert len(factors_positive({"N": math.nan, "I": math.inf})) == 2


def test_factors_reproduce_weights_accepts_a_consistent_factor_set() -> None:
    # A capped at half its mass; the other two keep theirs and absorb the
    # difference through the shared denominator.
    masses = {"A": 0.5, "B": 0.3, "C": 0.2}
    factors = {"A": 0.5, "B": 1.0, "C": 1.0}
    total = 0.25 + 0.3 + 0.2
    weights = {"A": 0.25 / total, "B": 0.3 / total, "C": 0.2 / total}

    assert factors_reproduce_weights(masses, factors, weights, tol=1e-12) == []


def test_factors_reproduce_weights_accepts_msci_style_factors_over_one() -> None:
    # final/original with the weights already summing to 1: the appendix III
    # denominator is 1, so every factor rebuilds its own weight exactly.
    masses = {"A": 0.5, "B": 0.3, "C": 0.2}
    weights = {"A": 0.4, "B": 0.35, "C": 0.25}
    factors = {name: weights[name] / mass for name, mass in masses.items()}

    assert factors["B"] > 1.0
    assert factors_reproduce_weights(masses, factors, weights, tol=1e-12) == []


def test_factors_reproduce_weights_reports_a_factor_that_rebuilds_the_wrong_weight(
) -> None:
    masses = {"A": 0.5, "B": 0.3, "C": 0.2}
    factors = {"A": 0.5, "B": 1.0, "C": 1.0}

    violations = factors_reproduce_weights(
        masses, factors, {"A": 0.5, "B": 0.3, "C": 0.2}, tol=1e-12
    )

    assert len(violations) == 3


def test_factors_reproduce_weights_reports_a_missing_name() -> None:
    violations = factors_reproduce_weights(
        {"A": 0.5, "B": 0.5}, {"A": 1.0}, {"A": 0.5, "B": 0.5}, tol=1e-12
    )

    assert len(violations) == 1
    assert "B" in violations[0]


def test_aggregate_within_accepts_a_group_that_stays_under_the_limit() -> None:
    # Rule 4.5's aggregate condition: the names weighing more than 5% are
    # A (0.10), B (0.09) and C (0.08), totalling 0.27 -- inside the 40%
    # limit.  The 0.05 name is not "greater than" 5%, so it is not in the
    # group at all (DECISIONS.md section 2, strict `>` at the boundary).
    weights = {
        "A": 0.10,
        "B": 0.09,
        "C": 0.08,
        "D": 0.05,
        **{f"T{index:02d}": 0.04 for index in range(17)},
    }

    assert aggregate_within(weights, threshold=0.05, limit=0.40, tol=1e-12) == []


def test_aggregate_within_reports_a_group_over_the_limit() -> None:
    # The five names over 5% total 0.10+0.09+0.09+0.08+0.07 = 0.43 > 0.40.
    weights = {
        "A": 0.10,
        "B": 0.09,
        "C": 0.09,
        "D": 0.08,
        "E": 0.07,
        **{f"T{index:02d}": 0.03 for index in range(19)},
    }

    violations = aggregate_within(weights, threshold=0.05, limit=0.40, tol=1e-12)

    assert len(violations) == 1
    assert "0.43" in violations[0]
    assert "0.4" in violations[0]


def test_aggregate_within_accepts_a_group_exactly_on_the_limit() -> None:
    # The three-level ladder's own fixpoint: 10+9+8+7+6 = 40 exactly.  The
    # rule asks whether the total is *greater than* 40%, so landing on it is
    # compliant -- and a `>=` reading would make the ladder's own output
    # non-terminating.
    weights = {
        "A": 0.10,
        "B": 0.09,
        "C": 0.08,
        "D": 0.07,
        "E": 0.06,
        **{f"T{index:02d}": 0.04 for index in range(15)},
    }

    assert aggregate_within(weights, threshold=0.05, limit=0.40, tol=1e-12) == []


def test_aggregate_within_accepts_an_overshoot_inside_the_tolerance() -> None:
    # A and B are the group and total 0.40 + 1e-13, a hair over the limit
    # but well inside the tolerance.
    weights = {
        "A": 0.30,
        "B": 0.10 + 1e-13,
        **{f"T{index:02d}": 0.03 for index in range(20)},
    }

    assert aggregate_within(weights, threshold=0.05, limit=0.40, tol=1e-12) == []


def test_aggregate_within_accepts_an_empty_group() -> None:
    # Nothing over the threshold is an aggregate of zero, not a violation.
    assert aggregate_within({"A": 0.5, "B": 0.5}, 0.6, 0.4, tol=1e-12) == []


def test_aggregate_within_names_the_group_members_it_counted() -> None:
    # The message has to say which names were counted, or a caller reading
    # "0.43 exceeds 0.40" cannot tell a capping bug from a threshold bug.
    weights = {
        "A": 0.25,
        "B": 0.24,
        "C": 0.02,
        **{f"T{index:02d}": 0.0196 for index in range(25)},
    }

    violations = aggregate_within(weights, threshold=0.05, limit=0.40, tol=1e-12)

    assert "A" in violations[0]
    assert "B" in violations[0]
    assert "C" not in violations[0]


def test_aggregate_within_truncates_a_long_group_listing() -> None:
    # A whole index can sit above the threshold; naming every constituent
    # produces a multi-kilobyte message that buries its own diagnosis.
    weights = {f"N{index:04d}": 1.0 / 2000 for index in range(2000)}

    violations = aggregate_within(weights, threshold=1e-6, limit=0.40, tol=1e-12)

    assert len(violations) == 1
    assert len(violations[0]) < 300
    assert "2000" in violations[0]


def test_proportions_preserved_accepts_a_common_lift_factor() -> None:
    # Capping A moved 0.1 of weight onto B and C, lifting both by 1.25x, so
    # their weights relative to each other are unchanged.
    before = {"A": 0.5, "B": 0.3, "C": 0.2}
    after = {"A": 0.4, "B": 0.375, "C": 0.25}

    assert proportions_preserved(before, after, ["B", "C"], tol=1e-12) == []


def test_proportions_preserved_reports_an_uncapped_name_lifted_differently() -> None:
    # B is lifted 1.25x but C only 1.10x, so the redistribution was not
    # pro-rata and the two names' relative weights have shifted.
    before = {"A": 0.5, "B": 0.3, "C": 0.2}
    after = {"A": 0.405, "B": 0.375, "C": 0.22}

    violations = proportions_preserved(before, after, ["B", "C"], tol=1e-12)

    assert len(violations) == 1
    assert "C" in violations[0]


def test_proportions_preserved_accepts_fewer_than_two_uncapped_names() -> None:
    # With nothing to compare against, any lift is trivially pro-rata.
    assert proportions_preserved({"A": 0.5}, {"A": 1.0}, ["A"], tol=1e-12) == []
    assert proportions_preserved({"A": 0.5}, {"A": 1.0}, [], tol=1e-12) == []


def test_proportions_preserved_reports_a_name_missing_from_either_side() -> None:
    before = {"A": 0.5, "B": 0.5}
    after = {"A": 0.5, "B": 0.5}

    violations = proportions_preserved(before, after, ["A", "GHOST"], tol=1e-12)

    assert len(violations) == 1
    assert "GHOST" in violations[0]


def test_proportions_preserved_reports_a_non_positive_input_weight() -> None:
    # A zero input weight has no ratio to preserve; reporting it beats
    # dividing by zero or silently skipping the name.
    violations = proportions_preserved(
        {"A": 0.0, "B": 0.5}, {"A": 0.0, "B": 1.0}, ["A", "B"], tol=1e-12
    )

    assert len(violations) == 1
    assert "A" in violations[0]
