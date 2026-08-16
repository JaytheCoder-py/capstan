"""Tests for the capping postcondition checks.

Every function in ``capstan.invariants`` returns a list of violation
messages, so each is tested twice: once on input that satisfies the
postcondition (expects no violations) and once on input that breaks it
(expects a violation naming the offender).  A checker that never fires
would pass the first test and fail the second.
"""

import math

from capstan.invariants import (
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
