"""Property tests for rule 4.4 single-level capping.

The worked cases in ``test_single_level.py`` pin specific numbers; these
assert the postconditions in ``capengine.invariants`` over random normalised
weight vectors, so a rounding or redistribution bug that misses the hand
cases still has to survive a few thousand generated ones.

Generated vectors are normalised and non-degenerate (every weight strictly
positive), and the cap is drawn at or above ``1 / n`` so that it is always
feasible — infeasible caps are the subject of their own unit test.
"""

from hypothesis import given, settings
from hypothesis import strategies as st

from capengine.invariants import (
    factors_valid,
    proportions_preserved,
    respects_cap,
    sums_to_one,
)
from capengine.schemes import EPS, MAX_ITERATIONS
from capengine.single_level import cap_single_level

# Masses are bounded away from zero so the vectors stay non-degenerate: a
# constituent at 1e-300 contributes nothing to a pro-rata redistribution and
# would test float underflow rather than the capping rule.
MASSES = st.floats(
    min_value=1e-3, max_value=1.0, allow_nan=False, allow_infinity=False
)


@st.composite
def normalised_weights(draw: st.DrawFn) -> dict[str, float]:
    """Draw a positive weight vector of 3-200 names summing to 1.0."""
    count = draw(st.integers(min_value=3, max_value=200))
    masses = draw(st.lists(MASSES, min_size=count, max_size=count))
    total = sum(masses)
    return {f"N{index:03d}": mass / total for index, mass in enumerate(masses)}


@st.composite
def weights_and_cap(draw: st.DrawFn) -> tuple[dict[str, float], float]:
    """Draw a weight vector together with a feasible cap for it.

    The cap is interpolated between ``1 / n`` (the tightest cap the vector
    can satisfy, forcing equal weights) and 1.0 (which caps nothing), so
    every draw is feasible by construction.
    """
    weights = draw(normalised_weights())
    floor = 1.0 / len(weights)
    slack = draw(st.floats(min_value=0.0, max_value=1.0))
    return weights, floor + slack * (1.0 - floor)


CASES = weights_and_cap()


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_capped_weights_satisfy_every_postcondition(
    case: tuple[dict[str, float], float],
) -> None:
    weights, cap = case
    result = cap_single_level(weights, cap)
    uncapped = [name for name, factor in result.factors.items() if factor == 1.0]

    assert sums_to_one(result.weights, tol=len(weights) * EPS) == []
    assert respects_cap(result.weights, cap, tol=EPS) == []
    assert factors_valid(result.factors) == []
    assert proportions_preserved(weights, result.weights, uncapped, tol=EPS) == []


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_capped_names_sit_on_the_cap_and_uncapped_names_keep_factor_one(
    case: tuple[dict[str, float], float],
) -> None:
    weights, cap = case
    result = cap_single_level(weights, cap)

    for name, factor in result.factors.items():
        if factor == 1.0:
            # An uncapped name may have been lifted, never reduced.
            assert result.weights[name] >= weights[name] - EPS
        else:
            assert factor < 1.0
            assert abs(result.weights[name] - cap) <= EPS


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_factors_reproduce_the_weights_under_renormalisation(
    case: tuple[dict[str, float], float],
) -> None:
    # The binding definition: final_i = c_i * m_i / sum_j(c_j * m_j).
    weights, cap = case
    result = cap_single_level(weights, cap)
    capped_mass = {name: result.factors[name] * mass for name, mass in weights.items()}
    total = sum(capped_mass.values())

    for name, mass in capped_mass.items():
        assert abs(mass / total - result.weights[name]) <= len(weights) * EPS


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_capping_is_idempotent(case: tuple[dict[str, float], float]) -> None:
    weights, cap = case
    once = cap_single_level(weights, cap)
    twice = cap_single_level(once.weights, cap)

    assert twice.iterations == 0
    assert twice.trace == []
    for name, weight in once.weights.items():
        assert abs(twice.weights[name] - weight) <= EPS
    assert all(factor == 1.0 for factor in twice.factors.values())


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_capping_converges_well_inside_the_iteration_guard(
    case: tuple[dict[str, float], float],
) -> None:
    weights, cap = case
    result = cap_single_level(weights, cap)

    assert result.iterations <= MAX_ITERATIONS
    assert len(result.trace) == result.iterations
