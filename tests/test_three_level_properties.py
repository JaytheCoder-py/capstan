"""Property tests for rule 4.5 three-level capping.

The worked cases in ``test_three_level.py`` pin specific numbers; these
assert the postconditions in ``capengine.invariants`` over random normalised
weight vectors.

Two things shape the strategy.  The universe needs at least ten companies
or the 10% cap alone is unsatisfiable, and the vector needs to be
*concentrated* or the ladder never engages: masses drawn flat put almost
nothing over the 5% threshold, so the aggregate condition is satisfied
before stage 2b and every later stage goes untested.  Raising each mass to
a power drawn from 1 to 14 gives the range measured below.

Measured over 4,000 vectors from this strategy (2026-08-17): about 6% were
refused as infeasible, about 48% reached stage 2f, about 26% needed stage 3
to repeat stage 2 — the pass count ran to 8 against a guard of 100 — no run
failed to converge, and no result violated either published constraint.
(The percentages move a point or two with the seed; the shape does not.)

There is no idempotence property here, unlike rules 4.3 and 4.4.  Rule
4.5's output is not in general a fixpoint of rule 4.5, and that is the
guide's behaviour rather than a defect — see DECISIONS.md section 12 and
``test_re_running_preserves_both_published_constraints`` below, which
asserts what re-running does guarantee.

Infeasibility is not a failure here.  The ladder pins the top five
companies and then drives everything below them to 4%, so a universe with
too few companies to absorb that has no ladder outcome at all, however
many compliant weight vectors exist on paper.  Each property below skips
those draws; ``test_three_level.py`` pins the two ways they arise.
"""

from hypothesis import example, given, settings
from hypothesis import strategies as st

from capengine.errors import InfeasibleCapError
from capengine.invariants import (
    aggregate_within,
    factors_valid,
    proportions_preserved,
    respects_cap,
    sums_to_one,
)
from capengine.schemes import EPS, MAX_ITERATIONS, CapResult
from capengine.three_level import (
    AGGREGATE_LIMIT,
    AGGREGATE_THRESHOLD,
    INDIVIDUAL_CAP,
    cap_three_level,
)

#: Masses are bounded away from zero so the vectors stay non-degenerate: a
#: constituent at 1e-300 contributes nothing to a pro-rata redistribution
#: and would test float underflow rather than the capping rule.
MASSES = st.floats(min_value=1e-3, max_value=1.0, allow_nan=False, allow_infinity=False)

#: 1.0 leaves the masses flat; 14 concentrates almost the whole index into
#: a handful of companies.  See the module docstring for what the range
#: measures out to.
CONCENTRATION = st.floats(min_value=1.0, max_value=14.0)


@st.composite
def concentrated_weights(draw: st.DrawFn) -> dict[str, float]:
    """Draw a positive weight vector of 10-200 names summing to 1.0."""
    count = draw(st.integers(min_value=10, max_value=200))
    shape = draw(CONCENTRATION)
    drawn = draw(st.lists(MASSES, min_size=count, max_size=count))
    masses = [mass**shape for mass in drawn]
    total = sum(masses)
    return {f"N{index:03d}": mass / total for index, mass in enumerate(masses)}


CASES = concentrated_weights()

#: The worked case from DECISIONS.md section 12: capping this leaves the
#: second largest company above the 9% the ladder gave that position, so
#: the result is compliant but is not a fixpoint of the procedure.  Fed to
#: the re-run property as an ``@example`` because the strategy above only
#: wanders into that region about once in a thousand draws.
NOT_A_FIXPOINT = {
    "A": 0.10,
    "B": 0.10,
    "C": 0.10,
    "D": 0.0895,
    **{f"T{index:02d}": 0.030525 for index in range(20)},
}


def _cap(weights: dict[str, float]) -> CapResult | None:
    """Cap ``weights``, or return ``None`` for a universe the ladder cannot fit."""
    try:
        return cap_three_level(weights)
    except InfeasibleCapError:
        return None


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_capped_weights_satisfy_every_postcondition(
    weights: dict[str, float],
) -> None:
    result = _cap(weights)
    if result is None:
        return
    free = [name for name, factor in result.factors.items() if factor == 1.0]

    assert sums_to_one(result.weights, tol=len(weights) * EPS) == []
    assert respects_cap(result.weights, INDIVIDUAL_CAP, tol=EPS) == []
    assert (
        aggregate_within(
            result.weights, AGGREGATE_THRESHOLD, AGGREGATE_LIMIT, tol=EPS
        )
        == []
    )
    assert factors_valid(result.factors) == []
    assert proportions_preserved(weights, result.weights, free, tol=EPS) == []


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_factors_reproduce_the_weights_under_renormalisation(
    weights: dict[str, float],
) -> None:
    # The binding definition: final_i = c_i * m_i / sum_j(c_j * m_j).
    result = _cap(weights)
    if result is None:
        return
    capped_mass = {name: result.factors[name] * mass for name, mass in weights.items()}
    total = sum(capped_mass.values())

    for name, mass in capped_mass.items():
        assert abs(mass / total - result.weights[name]) <= len(weights) * EPS


@settings(max_examples=200, deadline=None)
@given(CASES)
@example(NOT_A_FIXPOINT)
def test_re_running_preserves_both_published_constraints(
    weights: dict[str, float],
) -> None:
    """Capping an already-capped index leaves it compliant.

    This is deliberately *not* an idempotence property.  Rule 4.5's output
    need not be a fixpoint of rule 4.5 — ranks are read once per pass, so a
    sub-stage's redistribution can lift a company above the level the
    ladder applied to the position above it, and the pass still exits
    because both published constraints hold.  DECISIONS.md section 12 has
    the worked case, which is pinned as a unit test and supplied to this
    property as ``@example`` so the region is always covered.

    Measured (2026-08-17): re-running moved weight on 3 of 3,803 vectors
    from the strategy above — which is why an idempotence assertion here
    survived review — and on 168 of 3,299 drawn from the shape that
    provokes it, with a worst drift of 3.8e-3 of index weight.  Those spins
    do settle: a median of 10 further re-runs reaches a bit-for-bit
    fixpoint, and none of the 168 needed more than 11.  What holds after
    every one of them is compliance, which is what the rule promises and
    what this asserts.
    """
    once = _cap(weights)
    if once is None:
        return
    twice = cap_three_level(once.weights)

    assert sums_to_one(twice.weights, tol=len(weights) * EPS) == []
    assert respects_cap(twice.weights, INDIVIDUAL_CAP, tol=EPS) == []
    assert (
        aggregate_within(twice.weights, AGGREGATE_THRESHOLD, AGGREGATE_LIMIT, tol=EPS)
        == []
    )
    assert factors_valid(twice.factors) == []


@settings(max_examples=200, deadline=None)
@given(CASES)
def test_capping_converges_well_inside_the_iteration_guard(
    weights: dict[str, float],
) -> None:
    result = _cap(weights)
    if result is None:
        return
    passes = [
        int(line.split()[1]) for line in result.trace if line.startswith("pass ")
    ]

    assert max(passes) <= MAX_ITERATIONS
    assert result.iterations <= MAX_ITERATIONS
    # Stage 2 always runs, so a finished run always traced at least 2a.
    assert passes != []
