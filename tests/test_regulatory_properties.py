"""Property tests for rule 4.2 regulatory capping.

``test_regulatory.py`` pins the guide's arithmetic on worked cases; these
assert the postconditions over random normalised weight vectors, once per
published variant.

Three of the properties are conditional, and the conditions are the
findings rather than the scaffolding:

* **The aggregate target is not unconditionally reachable.**  Step 5 hands
  the companies outside the top group ``1 - z%`` between them, and nothing
  in the procedure can keep them under 4.5% unless there are enough of
  them: ``|T| x 4.5% >= 1 - z%``.  Step 1's company-count short-circuit is
  the guide's own floor for this, but it is derived from the *smallest*
  top group the target admits (``ceil(z/y)`` companies at y%), so a flatter
  index picks a larger G, leaves a shorter T, and breaches.  Measured
  2026-08-17 over 32,000 vectors across the eight aggregate variants: the
  predicate ``(n - |G|) x 4.5% < 1 - z%`` matched the breach **exactly**,
  0 mismatches, and 191 vectors breached — 60% of them at exactly the
  variant's floor and none more than 3 companies above it.  DECISIONS.md
  section 25.

* **Idempotence holds exactly when the result is compliant**, and then it
  is exact rather than approximate: a compliant vector has nothing above
  y%, so step 1 caps nothing, and the aggregate half of the target passes,
  so Step 1's short-circuit publishes the input untouched with every
  factor at 1.  Measured over 24,000 vectors: worst drift 0.0 on every
  compliant result, and every non-compliant result moved.  DECISIONS.md
  section 26.

* **Factors are checked with ``factors_positive``, not ``factors_valid``.**
  E.12 is ``w_i*/w_i``, final over uncapped, and every company the capping
  lifted carries a factor above 1.  DECISIONS.md section 19.

The strategy draws from each variant's own floor upwards, because below it
the guide short-circuits and there is no procedure left to test — the unit
suite pins both sides of that boundary.  It stops at 60 companies to keep
the suite bounded; the engine is linear in the company count, so a wider
draw buys nothing but runtime.
"""

import re

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from capengine.invariants import (
    aggregate_within,
    factors_positive,
    factors_reproduce_weights,
    respects_cap,
    sums_to_one,
)
from capengine.regulatory import (
    COMBINATION_THRESHOLD,
    VARIANTS,
    RegulatoryVariant,
    cap_regulatory,
)
from capengine.schemes import EPS, MAX_ITERATIONS, CapResult

#: Bounded away from zero so a constituent does not sit at 1e-300, where
#: the lift that carries it is measuring float underflow rather than the
#: capping rule.
MASSES = st.floats(min_value=1e-4, max_value=1.0, allow_nan=False, allow_infinity=False)

#: 1.0 leaves the masses flat, which is the shape that makes the top group
#: large and the tail short; 10 concentrates the index into a handful of
#: companies, which is what drives the E.3 loop.  Both ends matter.
CONCENTRATION = st.floats(min_value=1.0, max_value=10.0)

#: Every variant, including UCITS 30/18 — it is a different rule, and the
#: properties that do not mention z hold for it too.
VARIANT_CASES = list(VARIANTS.values())

SETTINGS = settings(
    max_examples=60,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
)


@st.composite
def company_weights(draw: st.DrawFn, floor: int) -> dict[str, float]:
    """Draw a positive weight vector of ``floor``-60 companies summing to 1."""
    count = draw(st.integers(min_value=floor, max_value=60))
    shape = draw(CONCENTRATION)
    masses = [
        mass**shape
        for mass in draw(st.lists(MASSES, min_size=count, max_size=count))
    ]
    total = sum(masses)
    return {f"N{index:03d}": mass / total for index, mass in enumerate(masses)}


def universe(variant: RegulatoryVariant) -> st.SearchStrategy[dict[str, float]]:
    """The strategy for ``variant``, starting at the count it needs.

    UCITS 30/18 has no company-count short-circuit; its floor is the one
    rule 4.3 imposes, ``x + (n-1) y >= 1``, which is 5 companies at 30/18.
    """
    if variant.minimum_companies is not None:
        return company_weights(variant.minimum_companies)
    return company_weights(5)


def largest_possible_group(z: float) -> int:
    """``ceil(z / 4.5%)`` — the most companies step 2 can ever select.

    Derived from the input alone, which is the point: the headline
    aggregate property gates on this rather than on the |G| the engine
    reports, so a step 2 that over-selected could not both cause a breach
    and excuse itself from the check.

    Why the bound holds.  The procedure only reaches step 2 when the
    companies over 4.5% outweigh z% between them, and those companies are a
    *prefix* of the ranking, so G — the shortest prefix whose cumulative
    reaches z% — lies inside it and every member is over 4.5%.  All but the
    last member together weigh less than z%, or the loop would have stopped
    sooner, so ``(|G| - 1) x 4.5% < z%``.

    Computed in basis points: ``ceil(0.45/0.045)`` is 11 in floating point
    and 10 in fact.
    """
    return -(-round(z * 10_000) // round(COMBINATION_THRESHOLD * 10_000))


def guaranteed_tail_capacity(count: int, z: float) -> float:
    """The least the companies outside G can hold at 4.5% each."""
    return (count - largest_possible_group(z)) * COMBINATION_THRESHOLD


def top_group_size(result: CapResult) -> int | None:
    """The size of G, read back off the trace, or ``None`` if step 1 ended it.

    Only ``test_the_section_twenty_five_predicate_matches_the_breach_exactly``
    uses this, and there the engine's own group *is* the subject: the
    property is about the relationship between |G| and the breach.  The
    headline invariant deliberately does not depend on it.  The trace format
    is pinned by
    ``test_regulatory.py::test_the_trace_records_one_line_per_step``.
    """
    line = next(
        (entry for entry in result.trace if entry.startswith("step 2: group G")), None
    )
    if line is None:
        return None
    match = re.search(r"\((\d+) of \d+\)", line)
    assert match is not None, line
    return int(match.group(1))


def is_compliant(weights: dict[str, float], variant: RegulatoryVariant) -> bool:
    """Whether ``weights`` meets both halves of rule 4.2.1's capping target."""
    ceiling = variant.largest_company_cap or variant.individual_cap
    if respects_cap(weights, ceiling, tol=1e-9):
        return False
    if variant.aggregate_cap is None:
        return True
    return not aggregate_within(
        weights, COMBINATION_THRESHOLD, variant.aggregate_cap, tol=1e-9
    )


@pytest.mark.parametrize("variant", VARIANT_CASES, ids=lambda v: v.label)
@SETTINGS
@given(weights=st.data())
def test_capped_weights_are_a_distribution_inside_the_individual_cap(
    variant: RegulatoryVariant, weights: st.DataObject
) -> None:
    """The two postconditions that hold for every variant and every input.

    The individual cap is unconditional: step 1 drives every company to y%
    or below, the E.3 loop holds the top group there, and step 5's split of
    ``1 - z%`` cannot lift a company outside the group past y% without
    breaching 4.5% first, which the aggregate property covers.
    """
    vector = weights.draw(universe(variant))
    ceiling = variant.largest_company_cap or variant.individual_cap
    result = cap_regulatory(vector, variant)

    assert sums_to_one(result.weights, tol=len(vector) * EPS) == []
    assert respects_cap(result.weights, ceiling, tol=1e-9) == []
    assert min(result.weights.values()) > 0.0
    assert set(result.weights) == set(vector)


@pytest.mark.parametrize("variant", VARIANT_CASES, ids=lambda v: v.label)
@SETTINGS
@given(weights=st.data())
def test_the_factors_are_positive_and_rebuild_the_capped_weights(
    variant: RegulatoryVariant, weights: st.DataObject
) -> None:
    """E.12 and Appendix B.

    ``factors_positive`` rather than ``factors_valid``: this engine's
    factors are the guide's own final-over-uncapped ratio and exceed 1 for
    every company the capping lifted (DECISIONS.md section 19).  What still
    has to hold is Appendix B's index algorithm, ``sum(p e s f c)/d`` —
    asserted against masses on a different scale from the weights, so a
    factor set that only works on an already-normalised vector fails.
    """
    vector = weights.draw(universe(variant))
    masses = {name: weight * 4_137.0 for name, weight in vector.items()}
    result = cap_regulatory(vector, variant)

    assert factors_positive(result.factors) == []
    assert (
        factors_reproduce_weights(
            masses, result.factors, result.weights, tol=len(vector) * EPS
        )
        == []
    )


@pytest.mark.parametrize(
    "variant",
    [variant for variant in VARIANT_CASES if variant.aggregate_cap is not None],
    ids=lambda v: v.label,
)
@SETTINGS
@given(weights=st.data())
def test_the_aggregate_target_holds_whenever_the_tail_can_carry_it(
    variant: RegulatoryVariant, weights: st.DataObject
) -> None:
    """"All companies that have a weight greater than 4.5% in aggregate are
    no more than z% of the index" — conditional on there being room.

    Step 4 conserves the top group at exactly z%, so the aggregate can only
    breach through the companies outside it, and they breach exactly when
    ``1 - z%`` will not fit under 4.5% across the ``|T|`` of them.  For step
    5b this is algebra: ``w_i* <= 4.5%`` reduces to ``a <= sum(4.5% - w')``,
    which is ``1 - z% <= |T| x 4.5%``.  DECISIONS.md section 25.

    The room is measured against the *largest group step 2 could possibly
    select*, ``ceil(z/4.5%)``, and not against the |G| the engine reports.
    That matters: gating on the engine's own group size would let a step 2
    that over-selected cause a breach and suppress the check that catches
    it.  The bound costs nothing in practice — it makes the assertion
    unconditional from 23 companies up, because
    ``n x 4.5% >= (1 - z%) + ceil(z/4.5%) x 4.5%`` reduces to
    ``n x 4.5% >= 100%``, the same threshold step 3 branches on.
    """
    vector = weights.draw(universe(variant))
    assert variant.aggregate_cap is not None
    z = variant.aggregate_cap
    result = cap_regulatory(vector, variant)
    violations = aggregate_within(
        result.weights, COMBINATION_THRESHOLD, z, tol=1e-9
    )

    if guaranteed_tail_capacity(len(vector), z) >= 1.0 - z - 1e-9:
        assert violations == []


@pytest.mark.parametrize(
    "variant",
    [variant for variant in VARIANT_CASES if variant.aggregate_cap is not None],
    ids=lambda v: v.label,
)
@SETTINGS
@given(weights=st.data())
def test_the_section_twenty_five_predicate_matches_the_breach_exactly(
    variant: RegulatoryVariant, weights: st.DataObject
) -> None:
    """DECISIONS.md section 25's characterisation, asserted rather than
    described: the aggregate is missed **if and only if**
    ``(n - |G|) x 4.5% < 1 - z%``.

    This is the one property whose subject is step 2's own output, so it
    reads |G| off the trace deliberately.  It also pins the bound the
    headline property gates on — ``|G| <= ceil(z/4.5%)`` — which turns that
    gate's soundness argument into an assertion: an over-selecting step 2
    fails here directly.

    The other half of the section — that the top group still totals exactly
    z% however short the tail is — is pinned by
    ``test_regulatory.py::test_the_aggregate_target_is_missed_when_the_tail_is_too_short``
    rather than here, because the trace truncates a name list past eight
    entries and |G| reaches eleven.
    """
    vector = weights.draw(universe(variant))
    assert variant.aggregate_cap is not None
    z = variant.aggregate_cap
    result = cap_regulatory(vector, variant)

    size = top_group_size(result)
    if size is None:
        return

    assert size <= largest_possible_group(z)
    room = (len(vector) - size) * COMBINATION_THRESHOLD
    breached = bool(
        aggregate_within(result.weights, COMBINATION_THRESHOLD, z, tol=1e-9)
    )
    assert breached == (room < 1.0 - z - 1e-9)


@pytest.mark.parametrize("variant", VARIANT_CASES, ids=lambda v: v.label)
@SETTINGS
@given(weights=st.data())
def test_a_compliant_result_is_an_exact_fixpoint(
    variant: RegulatoryVariant, weights: st.DataObject
) -> None:
    """Capping a compliant index returns it untouched, factors and all.

    Not luck, and not asserted unconditionally the way rule 4.4's
    idempotence is.  A compliant vector has nothing above y%, so step 1's
    loop does no rounds and leaves the weights alone, and the aggregate
    half of the target then passes — which is Step 1's own short-circuit,
    "they then become the final weights of the index".  Nothing downstream
    runs at all, so the equality is exact rather than approximate.

    A *non*-compliant result is not a fixpoint and must not be asserted to
    be one; DECISIONS.md sections 25 and 26 record why the engine is left
    that way rather than looped to stability.
    """
    vector = weights.draw(universe(variant))
    result = cap_regulatory(vector, variant)
    if not is_compliant(result.weights, variant):
        return

    again = cap_regulatory(result.weights, variant)

    for name, weight in result.weights.items():
        assert again.weights[name] == weight
        assert again.factors[name] == 1.0


@pytest.mark.parametrize("variant", VARIANT_CASES, ids=lambda v: v.label)
@SETTINGS
@given(weights=st.data())
def test_capping_converges_well_inside_the_iteration_guard(
    variant: RegulatoryVariant, weights: st.DataObject
) -> None:
    """``iterations`` counts step 1's rounds, step 3's and the E.3 loop's.

    Measured 2026-08-17 over 32,000 vectors of 15-45 companies: the worst
    total was **22**, against a guard of 100 per loop.  The headroom is
    real but is not a proof — DECISIONS.md section 3 records that the bound
    is ours and that a Russell-scale universe has not been measured.
    """
    vector = weights.draw(universe(variant))
    result = cap_regulatory(vector, variant)

    assert 0 <= result.iterations < MAX_ITERATIONS
    # Deterministic: the same input produces the same trace, so nothing in
    # the procedure depends on set or dict iteration order beyond the
    # documented input-order tie-break.
    assert cap_regulatory(vector, variant).trace == result.trace
