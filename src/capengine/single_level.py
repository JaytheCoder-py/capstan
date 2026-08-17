"""Rule 4.4 single-level company capping.

FTSE Russell Capping Methodology guide v5.2 (June 2026), rule 4.4.1:

    Any company whose index weight is greater than y% is capped at y%. The
    weights of the remaining index constituent companies are increased as a
    consequence of reducing the weights of the larger companies. The weights
    of uncapped constituent companies are then checked and if they exceed y%
    they are also capped at y%. This process is repeated until no company
    weight exceeds y%.
"""

from collections.abc import Mapping

from capengine._engine import (
    cap_and_redistribute,
    capping_factors,
    validate_cap,
    validate_weight_vector,
)
from capengine._text import summarise_names
from capengine.errors import InfeasibleCapError
from capengine.schemes import EPS, MAX_ITERATIONS, CapResult


def cap_single_level(weights: Mapping[str, float], cap: float) -> CapResult:
    """Cap every company at ``cap``, redistributing the excess pro-rata."""
    validate_weight_vector(weights)
    validate_cap(cap, "cap")
    if len(weights) * cap < 1.0 - EPS:
        raise InfeasibleCapError(
            f"{len(weights)} companies capped at {cap!r} can hold at most "
            f"{len(weights) * cap!r} of the index, which is short of 1.0"
        )

    current = dict(weights)
    capped: set[str] = set()
    rounds = cap_and_redistribute(
        current,
        dict.fromkeys(weights, cap),
        capped,
        MAX_ITERATIONS,
        "single-level capping",
    )

    trace = [
        f"iter {number}: capped {summarise_names(record.breachers)} at {cap:.6g}; "
        f"redistributed {record.excess:.6g}"
        for number, record in enumerate(rounds, start=1)
    ]
    return CapResult(
        weights=current,
        factors=capping_factors(weights, current, capped),
        iterations=len(rounds),
        trace=trace,
    )
