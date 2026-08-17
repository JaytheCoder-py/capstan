"""Rule 4.3 two-level capping.

FTSE Russell Capping Methodology guide v5.2 (June 2026), rule 4.3:

    Step 1: Cap the largest company's weight
    If the largest company's weight exceeds x%, cap it at x%.
    Step 2: Calculate weights for the remaining companies
    Any remaining company whose index weight is greater than y% is capped
    at y%.
    The excess weight generated from Steps 1 & 2 is distributed across
    uncapped companies of the index. This process is repeated until the
    largest company does not exceed x% and all other remaining company's
    weights do not exceed y%.

    The constituent capping factor c_i (see Appendix B) is outlined in
    equation E.13.

Rule 4.2.1 gives the parameters the rule is used with — "UCITS 30/18" is
x = 30%, y = 18% — and rule 4.6 applies the same shape at 33/18.

Two readings of "the largest company" are possible, and they differ: the
company that is largest in the input, or whichever company is largest at
the top of each round.  This engine fixes the identity once, from the
input weights (DECISIONS.md section 7).  Nothing else terminates: the
rule hands the largest company a *looser* level, so re-electing it every
round would let the allowance chase whichever company the previous round
happened to lift.
"""

from collections.abc import Mapping

from capengine._engine import (
    cap_and_redistribute,
    capping_factors,
    rank_by_weight,
    validate_cap,
    validate_weight_vector,
)
from capengine._text import summarise_names
from capengine.errors import CappingInputError, InfeasibleCapError
from capengine.schemes import EPS, MAX_ITERATIONS, CapResult


def cap_two_level(weights: Mapping[str, float], x: float, y: float) -> CapResult:
    """Cap the largest company at ``x`` and every other company at ``y``."""
    validate_weight_vector(weights)
    validate_cap(x, "the largest company's level x")
    validate_cap(y, "the remaining companies' level y")
    if x < y:
        raise CappingInputError(
            f"the largest company's level x {x!r} is below the level y {y!r} "
            "applied to every other company; rule 4.3 gives the largest "
            "company the looser level, so the two are probably swapped"
        )

    capacity = x + (len(weights) - 1) * y
    if capacity < 1.0 - EPS:
        raise InfeasibleCapError(
            f"one company at {x!r} and {len(weights) - 1} at {y!r} can hold at "
            f"most {capacity!r} of the index, which is short of 1.0"
        )

    largest = rank_by_weight(weights)[0]
    caps = {name: (x if name == largest else y) for name in weights}

    current = dict(weights)
    pinned: set[str] = set()
    rounds = cap_and_redistribute(
        current, caps, pinned, MAX_ITERATIONS, "two-level capping"
    )

    trace = [
        "iter {number}: capped {capped}; redistributed {excess:.6g}".format(
            number=number,
            capped=summarise_names(
                [f"{name} at {caps[name]:.6g}" for name in record.breachers]
            ),
            excess=record.excess,
        )
        for number, record in enumerate(rounds, start=1)
    ]
    return CapResult(
        weights=current,
        factors=capping_factors(weights, current, pinned),
        iterations=len(rounds),
        trace=trace,
    )
