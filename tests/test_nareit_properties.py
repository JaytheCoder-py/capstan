"""Property tests for Appendix C capping.

``test_nareit.py`` pins the appendix's arithmetic on worked cases; these
assert the postconditions over random normalised weight vectors.

Two of the properties are the answers to questions the appendix does not
settle, and they are asserted here rather than assumed:

* **The capping factors stay inside ``(0, 1]``.**  Stage three's "fall below
  4.5% ... will be capped at 4.5%" sets a company's weight *up* off the value
  the proportional cap gave it, and that is the shape that puts MSCI's
  factors above 1 (DECISIONS.md section 13).  It cannot here: stage three
  only runs when the group's lowest-ranked member is at least 5%, so every
  member meets the 4.5% floor from above.  The property is asserted with
  ``factors_valid``, the stricter of the two checks, so a stage that ever
  lifted a company would fail rather than pass quietly under
  ``factors_positive``.  DECISIONS.md section 30.

* **Idempotence holds exactly when the result meets the objective**, and then
  it is exact rather than approximate.  A compliant result has nothing over
  22.5%, so stage two caps nothing, and the accumulated weight first passes
  45% at a company under 5%, so stage three stops before touching anything.
  The one non-compliant shape -- four or more companies at 22.5%, section 28
  -- moves on the second run, because the fourth company is the largest name
  left and the re-ranking builds a different group around it.  DECISIONS.md
  section 31.

The strategy draws 23 companies and up.  That is the count at which stage
four is always feasible: past the stop test every group member is at least
5% and all but the last accumulate to no more than 45%, so the group holds at
most 10 companies, and the 13 needed to carry the remaining 55% at 4.5%
apiece bring the total to 23.  Below it the appendix can run out of room, and
``test_nareit.py::test_too_few_companies_outside_the_group_is_infeasible``
pins that side.  It stops at 60 because the engine is linear in the company
count and a wider draw buys only runtime.
"""

import re

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from capstan.invariants import (
    aggregate_within,
    factors_reproduce_weights,
    factors_valid,
    proportions_preserved,
    respects_cap,
    sums_to_one,
)
from capstan.nareit import (
    GROUP_AGGREGATE_CAP,
    GROUP_ENTRY_THRESHOLD,
    INDIVIDUAL_CAP,
    REVALUATION_TRIGGER,
    cap_nareit,
)
from capstan.schemes import EPS, MAX_ITERATIONS, CapResult

#: Bounded away from zero so a constituent does not sit at 1e-300, where the
#: lift that carries it measures float underflow rather than the capping rule.
MASSES = st.floats(min_value=1e-4, max_value=1.0, allow_nan=False, allow_infinity=False)

#: 1.0 leaves the masses flat, which makes the top capping group large and the
#: stop test fire; 10 concentrates the index into a handful of companies,
#: which is what drives stage two and the footnote * revaluation.  Both ends
#: matter, so the exponent is drawn rather than fixed.
CONCENTRATION = st.floats(min_value=1.0, max_value=10.0)

#: Below this the appendix can run out of room in stage four; see the module
#: docstring for the derivation.
FEASIBLE_COMPANIES = 23

SETTINGS = settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


@st.composite
def company_weights(draw: st.DrawFn) -> dict[str, float]:
    """Draw a positive weight vector of 23-60 companies summing to 1."""
    count = draw(st.integers(min_value=FEASIBLE_COMPANIES, max_value=60))
    shape = draw(CONCENTRATION)
    masses = [
        mass**shape for mass in draw(st.lists(MASSES, min_size=count, max_size=count))
    ]
    total = sum(masses)
    return {f"N{index:03d}": mass / total for index, mass in enumerate(masses)}


def companies_at_the_cap(result: CapResult) -> int:
    """How many companies stage two capped at 22.5%, read off the trace.

    The count is what footnote * tests and what decides whether the objective
    is reachable, and it is not recoverable from the output weights alone --
    the footnote * revaluation moves the capped companies back off 22.5%.
    The trace line's format is pinned by
    ``test_nareit.py::test_the_trace_records_the_count_capped_at_the_limit``.
    """
    line = next(line for line in result.trace if line.startswith("stage 2: "))
    match = re.search(r"^stage 2: (\d+) company/companies capped", line)
    assert match is not None, line
    return int(match.group(1))


def meets_objective(weights: dict[str, float]) -> bool:
    """Both halves of Appendix C's objective, at a tolerance for accumulation."""
    if respects_cap(weights, INDIVIDUAL_CAP, tol=1e-9):
        return False
    return not aggregate_within(
        weights, GROUP_ENTRY_THRESHOLD, GROUP_AGGREGATE_CAP, tol=1e-9
    )


@given(company_weights())
@SETTINGS
def test_the_result_is_a_distribution_with_usable_factors(
    weights: dict[str, float],
) -> None:
    """The output is a weight vector and the factors rebuild it.

    ``factors_reproduce_weights`` is the check that makes the factors usable
    at all: it is the factor, not the weight, that a rebalancing carries
    forward, so a factor set that does not rebuild its own weights is wrong
    however plausible each number looks.
    """
    result = cap_nareit(weights)

    assert not sums_to_one(result.weights, tol=len(weights) * EPS)
    assert set(result.weights) == set(weights)
    assert not factors_reproduce_weights(
        weights, result.factors, result.weights, tol=1e-9
    )
    assert 0 <= result.iterations <= 2 * MAX_ITERATIONS


@given(company_weights())
@SETTINGS
def test_every_capping_factor_stays_inside_zero_to_one(
    weights: dict[str, float],
) -> None:
    """No stage of Appendix C ever lifts a named company.

    The strict check, deliberately: ``factors_positive`` would pass a stage
    that pushed a company above its uncapped share, and stage three's 4.5%
    floor is close enough to that shape to be worth the stricter assertion.
    DECISIONS.md section 30.
    """
    assert not factors_valid(cap_nareit(weights).factors)


@given(company_weights())
@SETTINGS
def test_the_uncapped_companies_are_lifted_pro_rata(
    weights: dict[str, float],
) -> None:
    """Companies at a factor of 1 keep their weights relative to each other.

    Every redistribution in the appendix multiplies the free companies by one
    common lift, so their proportions survive the whole procedure.  This is
    the property the reconciliation leans on: it is what makes the published
    index's uncapped names a single ratio against an uncapped proxy, and so
    what lets the capping factors be recovered from published weights at all.
    """
    result = cap_nareit(weights)
    free = [name for name, factor in result.factors.items() if factor == 1.0]

    assert not proportions_preserved(weights, result.weights, free, tol=1e-9)


@given(company_weights())
@SETTINGS
def test_the_individual_cap_always_holds(weights: dict[str, float]) -> None:
    """No company is over 22.5% on any exit.

    Unconditional, unlike the aggregate half.  Stage two drives every company
    to 22.5% or under and pins the ones it touched; the only companies that
    move afterwards are lifted by stage three's redistribution, and stage four
    brings those back under 4.5%.  Where stage three stops early, nothing was
    lifted at all.
    """
    assert not respects_cap(cap_nareit(weights).weights, INDIVIDUAL_CAP, tol=1e-9)


@given(company_weights())
@SETTINGS
def test_the_objective_is_missed_exactly_when_four_companies_reach_the_cap(
    weights: dict[str, float],
) -> None:
    """The one shape that publishes a breach, stated as an exact predicate.

    With three companies at 22.5% the top capping group is exactly those
    three -- two accumulate to 45.0%, which is not *greater than* 45% -- so
    footnote *'s revaluation catches all of them and the objective is met.  A
    fourth has nowhere to go: it ranks below the group, so stage three does
    not see it, and footnote ** stops stage four capping it.

    Asserted in both directions, so neither a missed breach nor a spurious
    one passes.  DECISIONS.md section 28.
    """
    result = cap_nareit(weights)
    assert meets_objective(result.weights) == (
        companies_at_the_cap(result) <= REVALUATION_TRIGGER + 1
    )


@given(company_weights())
@SETTINGS
def test_a_result_that_meets_the_objective_is_an_exact_fixpoint(
    weights: dict[str, float],
) -> None:
    """Cap once and publish; a second run is a no-op or it is a warning.

    Exact equality rather than ``approx``, because the second run does no
    arithmetic: stage two finds nothing over 22.5%, stage three's stop test
    fires, and the input dictionary is handed back.  Gated on the objective
    for the reason DECISIONS.md section 31 gives -- the four-at-the-cap shape
    genuinely moves on a second pass, and asserting otherwise would be the
    mistake section 12 had to withdraw for rule 4.5.
    """
    result = cap_nareit(weights)
    if not meets_objective(result.weights):
        return

    again = cap_nareit(result.weights)
    assert again.weights == result.weights
    assert set(again.factors.values()) == {1.0}
    assert again.iterations == 0
