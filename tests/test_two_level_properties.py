"""Property tests for rule 4.3 two-level capping.

The worked cases in ``test_two_level.py`` pin specific numbers; these
assert the postconditions in ``capengine.invariants`` over random normalised
weight vectors and random feasible level pairs.

A draw is feasible when one company at ``x`` plus ``n - 1`` companies at
``y`` can hold the whole index, i.e. ``x + (n-1)y >= 1``.  Solving that
with ``y <= x`` needs ``x >= 1/n``, which is how ``x`` is drawn; ``y`` is
then interpolated between the level that just fits and ``x`` itself.
Infeasible pairs are the subject of their own unit test.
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
from capengine.two_level import cap_two_level

#: Levels are floored well above zero: a level of 1e-300 tests float
#: underflow rather than the capping rule.
SMALLEST_LEVEL = 1e-6

MASSES = st.floats(min_value=1e-3, max_value=1.0, allow_nan=False, allow_infinity=False)

#: Both levels are interpolated between the tightest feasible value and the
#: loosest, and the slack is *cubed* before use.  Drawn flat, 87% of cases
#: cap nothing at all and the properties below assert almost nothing;
#: cubing biases the draw toward the tight end, which measured 46% of names
#: capped and the largest company pinned to x in 40% of runs.
SLACK = st.floats(min_value=0.0, max_value=1.0)


@st.composite
def weights_and_levels(draw: st.DrawFn) -> tuple[dict[str, float], float, float]:
    """Draw a weight vector with a feasible ``(x, y)`` pair for it."""
    count = draw(st.integers(min_value=3, max_value=120))
    masses = draw(st.lists(MASSES, min_size=count, max_size=count))
    total = sum(masses)
    weights = {f"N{index:03d}": mass / total for index, mass in enumerate(masses)}

    floor = 1.0 / count
    x = floor + draw(SLACK) ** 3 * (1.0 - floor)
    y_floor = max((1.0 - x) / (count - 1), SMALLEST_LEVEL)
    y = y_floor + draw(SLACK) ** 3 * max(x - y_floor, 0.0)
    return weights, x, min(y, x)


CASES = weights_and_levels()


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_capped_weights_satisfy_every_postcondition(
    case: tuple[dict[str, float], float, float],
) -> None:
    weights, x, y = case
    result = cap_two_level(weights, x, y)
    # DECISIONS.md section 1, spelled out here rather than imported from the
    # engine: heaviest first, ties by input order (``min`` keeps the first
    # of equal keys and a dict iterates in insertion order).
    largest = min(weights, key=lambda name: -weights[name])
    others = {n: w for n, w in result.weights.items() if n != largest}
    uncapped = [name for name, factor in result.factors.items() if factor == 1.0]

    assert sums_to_one(result.weights, tol=len(weights) * EPS) == []
    assert respects_cap({largest: result.weights[largest]}, x, tol=EPS) == []
    assert respects_cap(others, y, tol=EPS) == []
    assert factors_valid(result.factors) == []
    assert proportions_preserved(weights, result.weights, uncapped, tol=EPS) == []


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_factors_reproduce_the_weights_under_renormalisation(
    case: tuple[dict[str, float], float, float],
) -> None:
    # The binding definition: final_i = c_i * m_i / sum_j(c_j * m_j).
    weights, x, y = case
    result = cap_two_level(weights, x, y)
    capped_mass = {name: result.factors[name] * mass for name, mass in weights.items()}
    total = sum(capped_mass.values())

    for name, mass in capped_mass.items():
        assert abs(mass / total - result.weights[name]) <= len(weights) * EPS


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_capping_is_idempotent(case: tuple[dict[str, float], float, float]) -> None:
    # Re-running has to re-elect the same largest company, or the second
    # pass would move weight around: the elected company either finishes on
    # x (above every other company's level) or was never capped and was
    # lifted alongside the rest, so it stays the heaviest either way.
    weights, x, y = case
    once = cap_two_level(weights, x, y)
    twice = cap_two_level(once.weights, x, y)

    assert twice.iterations == 0
    assert twice.trace == []
    for name, weight in once.weights.items():
        assert abs(twice.weights[name] - weight) <= EPS
    assert all(factor == 1.0 for factor in twice.factors.values())


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_capping_converges_well_inside_the_iteration_guard(
    case: tuple[dict[str, float], float, float],
) -> None:
    weights, x, y = case
    result = cap_two_level(weights, x, y)

    assert result.iterations <= MAX_ITERATIONS
    assert len(result.trace) == result.iterations
