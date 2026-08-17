"""Property tests for the MSCI 10/40 rebalancing algorithm.

``test_msci_10_40.py`` pins the appendix's published numbers; these assert
the postconditions over random normalised weight vectors.

The strategy draws at least nineteen group entities because that is
section 3.4's own floor and the engine refuses anything below it — the
unit suite pins both sides of that boundary, so there is nothing for a
property to add there.  It stops at thirty-two because the search is an
enumeration over pivot combinations rather than a convergence loop: cost
grows with the entity count, and a wider strategy would buy coverage of
the same branches at several seconds an example.

Measured over 2,000 vectors from this strategy (2026-08-17): **none** was
refused as infeasible, none produced a postcondition violation or a rank
crossing, and no re-run moved weight (worst drift 6.9e-17).  About 65% of
the winning candidates needed the combined-cap correction, so that branch
is well covered; the search explored at most 1,940 pivot combinations and
found between 3 and 223 compliant candidates per vector, median 32.

Two consequences for what is asserted below.  Infeasibility is *not*
tolerated here, unlike the rule 4.5 properties: at nineteen group entities
or more a solution always exists, so a refusal is a defect and the
properties call the engine directly rather than skipping the draw.  And
idempotence *is* asserted, which rule 4.5 could not support (DECISIONS.md
sections 12 and 18); here it follows from the quality criteria, because a
compliant vector always has a zero-turnover candidate and turnover is the
first criterion.
"""

from itertools import pairwise

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from capengine.invariants import (
    aggregate_within,
    factors_positive,
    factors_reproduce_weights,
    respects_cap,
    sums_to_one,
)
from capengine.msci_10_40 import CCL, CT, ICL, cap_msci_10_40
from capengine.schemes import EPS

#: Bounded away from zero so a constituent does not sit at 1e-300, where
#: the low caps factor that lifts it is measuring float underflow rather
#: than the capping rule.
MASSES = st.floats(min_value=1e-3, max_value=1.0, allow_nan=False, allow_infinity=False)

#: 1.0 leaves the masses flat; 8 concentrates most of the index into the
#: first few group entities, which is what forces the combined cap to bite.
CONCENTRATION = st.floats(min_value=1.0, max_value=8.0)


@st.composite
def group_entity_weights(draw: st.DrawFn) -> dict[str, float]:
    """Draw a positive weight vector of 19-32 group entities summing to 1.0."""
    count = draw(st.integers(min_value=19, max_value=32))
    shape = draw(CONCENTRATION)
    masses = [mass ** shape for mass in draw(st.lists(MASSES, min_size=count, max_size=count))]
    total = sum(masses)
    return {f"G{index:03d}": mass / total for index, mass in enumerate(masses)}


CASES = group_entity_weights()

SETTINGS = settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


def appendix_one_bound(count: int) -> int:
    """The most pivot combinations Appendix I's iteration rules admit.

    Derived here from the rules rather than from the engine, so that a
    change to the enumeration has to be defended against the document.
    Rule 4: the cap pivot "goes from position 0 to 4 (0=none, 4 is the max.
    allowed by the 10/40 constraints)", which is ``CCL/ICL`` positions plus
    none.  Rule 6: "The sum of weights between low and high pivots cannot
    exceed (group entity's sum)-(cap pivot position * ICL)", so the run
    forced to CT is at most ``1/CT`` entities long, for each of the
    ``count`` positions the high pivot can take, plus the combination with
    no high pivot at all.
    """
    return (int(CCL / ICL) + 1) * (1 + count * int(1.0 / CT))


@SETTINGS
@given(CASES)
def test_capped_weights_satisfy_every_postcondition(
    weights: dict[str, float],
) -> None:
    """Both published constraints, and factors that rebuild the weights.

    Section 3.2.1: "the weight of any single group entity cannot exceed 9%
    of the index weight and all group entities representing more than 4.5%
    cannot exceed 36% of the index weight."

    Note ``factors_positive`` rather than ``factors_valid``: this engine's
    factors are MSCI's own ``final / original`` and routinely exceed 1
    (DECISIONS.md section 13).
    """
    result = cap_msci_10_40(weights)

    assert sums_to_one(result.weights, tol=len(weights) * EPS) == []
    assert respects_cap(result.weights, ICL, tol=EPS) == []
    assert aggregate_within(result.weights, CT, CCL, tol=EPS) == []
    assert factors_positive(result.factors) == []
    assert (
        factors_reproduce_weights(
            weights, result.factors, result.weights, tol=len(weights) * EPS
        )
        == []
    )


@SETTINGS
@given(CASES)
def test_no_group_entity_crosses_a_rank(weights: dict[str, float]) -> None:
    """Appendix II: "tested for ordering (i.e., none of the group entities
    has crossed a rank)"."""
    result = cap_msci_10_40(weights)
    ranked = sorted(weights, key=lambda name: -weights[name])

    for heavier, lighter in pairwise(ranked):
        assert result.weights[heavier] >= result.weights[lighter] - EPS


@SETTINGS
@given(CASES)
def test_capping_is_idempotent(weights: dict[str, float]) -> None:
    """Re-capping a capped index moves nothing.

    The zero-turnover argument in ``test_msci_10_40.py``: the output is
    compliant, a compliant vector always admits a candidate that
    reproduces it exactly, and turnover is the first quality criterion.
    DECISIONS.md section 18.
    """
    once = cap_msci_10_40(weights)
    twice = cap_msci_10_40(once.weights)

    for name, weight in once.weights.items():
        assert abs(twice.weights[name] - weight) <= len(weights) * EPS
        assert abs(twice.factors[name] - 1.0) <= len(weights) * EPS


@settings(max_examples=50, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(CASES)
def test_the_search_terminates_inside_the_published_enumeration(
    weights: dict[str, float],
) -> None:
    """The engine's guard is structural: there is no convergence loop.

    ``CapResult.iterations`` counts pivot combinations, and Appendix I's
    own iteration rules bound how many there can be.  Nothing here can run
    away the way a cap-and-redistribute loop can, which is why this engine
    imports no ``MAX_ITERATIONS``.
    """
    result = cap_msci_10_40(weights)

    assert 0 < result.iterations <= appendix_one_bound(len(weights))
    # Deterministic: the same input explores the same combinations and
    # picks the same winner, so ties in the quality criteria cannot make
    # the published index depend on dictionary ordering.
    assert cap_msci_10_40(weights).trace == result.trace
