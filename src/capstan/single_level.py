"""Rule 4.4 single-level company capping.

FTSE Russell Capping Methodology guide v5.2 (June 2026), rule 4.4.1:

    Any company whose index weight is greater than y% is capped at y%. The
    weights of the remaining index constituent companies are increased as a
    consequence of reducing the weights of the larger companies. The weights
    of uncapped constituent companies are then checked and if they exceed y%
    they are also capped at y%. This process is repeated until no company
    weight exceeds y%.
"""

from collections.abc import Container, Mapping, Sequence
from typing import Final

from capstan.errors import CappingInputError, ConvergenceError, InfeasibleCapError
from capstan.invariants import sums_to_one
from capstan.schemes import EPS, MAX_ITERATIONS, CapResult

#: How many offending names an input-rejection message lists before it
#: switches to a count.  A malformed upstream vector can have thousands of
#: bad rows, and a multi-kilobyte exception buries its own diagnosis.
_NAMES_IN_MESSAGE: Final = 8


def cap_single_level(weights: Mapping[str, float], cap: float) -> CapResult:
    """Cap every company at ``cap``, redistributing the excess pro-rata."""
    _validate(weights, cap)
    if len(weights) * cap < 1.0 - EPS:
        raise InfeasibleCapError(
            f"{len(weights)} companies capped at {cap!r} can hold at most "
            f"{len(weights) * cap!r} of the index, which is short of 1.0"
        )

    current = dict(weights)
    capped: set[str] = set()
    trace: list[str] = []
    iterations = 0

    while True:
        breachers = [
            name
            for name, weight in current.items()
            if name not in capped and weight > cap + EPS
        ]
        if not breachers:
            break
        if iterations == MAX_ITERATIONS:
            raise ConvergenceError(
                f"single-level capping left {len(breachers)} company/companies "
                f"above {cap!r} after {MAX_ITERATIONS} rounds"
            )
        # Heaviest first; ``current`` iterates in input order, so the sort is
        # stable on equal weights (DECISIONS.md §1).  Sorted before the
        # weights are pinned to the cap, which would flatten the key.
        breachers.sort(key=lambda name: -current[name])
        iterations += 1

        excess = sum(current[name] - cap for name in breachers)
        for name in breachers:
            current[name] = cap
            capped.add(name)

        uncapped_mass = sum(
            weight for name, weight in current.items() if name not in capped
        )
        lift = (uncapped_mass + excess) / uncapped_mass
        for name in current:
            if name not in capped:
                current[name] *= lift

        trace.append(
            f"iter {iterations}: capped {', '.join(breachers)} at {cap:.6g}; "
            f"redistributed {excess:.6g}"
        )

    return CapResult(
        weights=current,
        factors=_capping_factors(weights, current, capped),
        iterations=iterations,
        trace=trace,
    )


def _summarise_names(names: Sequence[str]) -> str:
    """Render a name list for an error message, truncating a long one."""
    if len(names) <= _NAMES_IN_MESSAGE:
        return ", ".join(names)
    listed = ", ".join(names[:_NAMES_IN_MESSAGE])
    return f"{listed}, ... ({len(names)} names in total)"


def _validate(weights: Mapping[str, float], cap: float) -> None:
    """Raise unless ``weights`` is a normalised distribution and ``cap`` sane.

    Checked before the feasibility test so that an empty universe or a
    percentage-scaled vector is diagnosed as what it is, rather than
    resurfacing as "your cap is too tight" or as a division by zero deep in
    the redistribution step.
    """
    if not weights:
        raise CappingInputError("no constituents to cap")
    if not 0.0 < cap <= 1.0:
        raise CappingInputError(f"cap {cap!r} is outside (0, 1]")

    # ``not > 0`` rather than ``<= 0`` so that NaN is caught too.
    offenders = [name for name, weight in weights.items() if not weight > 0.0]
    if offenders:
        raise CappingInputError(
            "constituent weights must be positive; "
            f"offending name(s): {_summarise_names(offenders)}"
        )

    # Room proportional to the constituent count: an upstream vector that was
    # normalised by division cannot be expected to re-sum to exactly 1.0.
    violations = sums_to_one(weights, tol=len(weights) * EPS)
    if violations:
        raise CappingInputError(
            f"{violations[0]}; capping takes normalised company weights, "
            "not percentages"
        )


def _capping_factors(
    inputs: Mapping[str, float],
    finals: Mapping[str, float],
    capped: Container[str],
) -> dict[str, float]:
    """Derive capping factors from the input and final weight vectors.

    A capping factor scales the constituent's mass before the index is
    renormalised, so ``final_i = c_i * m_i / sum_j(c_j * m_j)``.  Uncapped
    names carry ``c = 1`` exactly, which pins the shared denominator:
    ``final_j = m_j / D`` for every uncapped ``j``, hence
    ``D = sum_J(m_j) / sum_J(final_j)`` and ``c_i = final_i * D / m_i``.

    Note this is *not* ``final_i / m_i``.  Redistribution lifts the uncapped
    names, so the denominator absorbs part of the reduction; taking the raw
    ratio would leave the factors inconsistent with the renormalised weights
    and with the guide's own closed form (E.13).

    The uncapped subset is never empty when the cap is feasible: capping
    ``k`` names leaves ``1 - k * cap`` to spread over the rest, whose total
    overshoot above the cap is ``1 - n * cap <= EPS``, so no survivor can
    breach by more than the tolerance.  Hence no division by zero here.
    """
    uncapped_input_mass = sum(
        mass for name, mass in inputs.items() if name not in capped
    )
    uncapped_final_mass = sum(
        weight for name, weight in finals.items() if name not in capped
    )
    denominator = uncapped_input_mass / uncapped_final_mass

    factors = dict.fromkeys(inputs, 1.0)
    for name in inputs:
        if name in capped:
            factors[name] = finals[name] * denominator / inputs[name]
    return factors
