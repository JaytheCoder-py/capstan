"""Postconditions that every capping engine's output must satisfy.

Each check is a small pure function returning a list of human-readable
violation messages — empty when the postcondition holds.  Returning
messages rather than a bool keeps the checks usable in three places at
once: as assertions in unit tests, as the body of Hypothesis property
tests, and (later) as a runtime audit of a live capping run, where the
message has to say *which* constituent broke the rule.

Tolerances are always explicit parameters.  ``schemes.EPS`` is the right
default for a caller that has no better information, but the checks
themselves take no view: a caller comparing accumulated floating-point
sums over hundreds of constituents may legitimately need more room than
one comparing a single division.
"""

import math
from collections.abc import Iterable, Mapping

from capengine._text import summarise_names


def sums_to_one(weights: Mapping[str, float], tol: float) -> list[str]:
    """Return violations if ``weights`` does not sum to 1.0 within ``tol``."""
    total = sum(weights.values())
    if abs(total - 1.0) > tol:
        return [f"weights sum to {total!r}, expected 1.0 within {tol!r}"]
    return []


def respects_cap(weights: Mapping[str, float], cap: float, tol: float) -> list[str]:
    """Return violations for every name weighted above ``cap``.

    A weight sitting exactly on the cap is compliant: rule 4.4.1 caps
    companies whose weight is *greater than* y%, and the capped names an
    engine produces land on the cap exactly (see DECISIONS.md §2).
    """
    return [
        f"{name} weight {weight!r} exceeds cap {cap!r} by more than {tol!r}"
        for name, weight in weights.items()
        if weight > cap + tol
    ]


def aggregate_within(
    weights: Mapping[str, float], threshold: float, limit: float, tol: float
) -> list[str]:
    """Return violations if the names above ``threshold`` outweigh ``limit``.

    The shape of every aggregate constraint in the capping guide: rule
    4.5's "the total index weight of those companies whose individual
    weights exceed 5% is greater than 40%", rule 4.2's UCITS "all companies
    that have a weight greater than 4.5% in aggregate are no more than 38%
    of the index", and the same sentence with other numbers for each RIC
    and 40 Act variant.

    Both comparisons are strict (DECISIONS.md section 2): a name sitting
    exactly on ``threshold`` is outside the group, and a group totalling
    exactly ``limit`` is compliant.  The second half matters — the ladder
    of rule 4.5 drives the top five companies to 10+9+8+7+6 = 40% exactly,
    so a ``>=`` reading would condemn the rule's own fixpoint.
    """
    group = [name for name, weight in weights.items() if weight > threshold + tol]
    total = sum(weights[name] for name in group)
    if total > limit + tol:
        return [
            (
                f"the {len(group)} name(s) over {threshold!r} total {total!r}, "
                f"which exceeds {limit!r} by more than {tol!r}: "
                f"{summarise_names(group)}"
            )
        ]
    return []


def factors_valid(factors: Mapping[str, float]) -> list[str]:
    """Return violations for every capping factor outside ``(0, 1]``.

    The index-provider convention is that a capping factor scales a
    constituent's mass *down*: uncapped names carry exactly 1.0 and capped
    names carry a smaller positive number.  A factor of 0 would delete the
    constituent, and anything above 1 would invent weight the capping
    process never had.  ``NaN`` fails both comparisons and so is reported.
    """
    return [
        f"{name} capping factor {factor!r} is outside (0, 1]"
        for name, factor in factors.items()
        if not 0.0 < factor <= 1.0
    ]


def factors_positive(factors: Mapping[str, float]) -> list[str]:
    """Return violations for every capping factor that is not positive and finite.

    The weaker sibling of ``factors_valid``, for schemes whose factors are
    not bounded above by 1.  MSCI's 10/40 procedure forces chosen group
    entities *onto* its limits rather than capping them down, so a factor
    above 1 is the published outcome and not an invention of weight — the
    worked example lifts its second group entity from 8.7% to 9.0%.  Its
    factor is ``AW / uw``, "the assigned weight (fixed) to the Group Entity
    ... over the uncapped opening weight" (MSCI 10/40 Indexes Methodology,
    August 2021, Appendix III), and the renormalisation that would pull it
    back under 1 is absent because that appendix's denominator is the sum
    of the constrained weights, which is 1.

    What still holds is that no constituent is deleted or reversed in sign,
    which is what this checks.  ``NaN`` fails the comparison and so is
    reported.  See DECISIONS.md section 13.
    """
    return [
        f"{name} capping factor {factor!r} is not a positive finite number"
        for name, factor in factors.items()
        if not factor > 0.0 or math.isinf(factor)
    ]


def factors_reproduce_weights(
    masses: Mapping[str, float],
    factors: Mapping[str, float],
    weights: Mapping[str, float],
    tol: float,
) -> list[str]:
    """Return violations if the factors do not rebuild the capped weights.

    The definition every published capping factor shares, whichever
    convention fixes its scale: ``final_i = c_i * m_i / sum_j(c_j * m_j)``.
    FTSE Russell states it in Appendix B of the Capping Methodology guide
    (E.13) and MSCI in Appendix III of the 10/40 methodology, as
    ``cw = uw * Factor / sum(uw * Factor)``.

    This is the check that makes a factor vector *usable*: it is the factor,
    not the weight, that a rebalancing carries forward, so a factor set that
    does not reproduce the weights it came from is wrong however plausible
    each number looks on its own.
    """
    missing = [name for name in masses if name not in factors or name not in weights]
    if missing:
        return [f"no factor or capped weight for {summarise_names(sorted(missing))}"]

    capped = {name: factors[name] * mass for name, mass in masses.items()}
    total = sum(capped.values())
    if total <= 0.0:
        return [f"the capped masses total {total!r}, which cannot be renormalised"]

    return [
        (
            f"{name} rebuilds to {mass / total!r} from its factor, but its "
            f"capped weight is {weights[name]!r}, a gap of more than {tol!r}"
        )
        for name, mass in capped.items()
        if abs(mass / total - weights[name]) > tol
    ]


def proportions_preserved(
    before: Mapping[str, float],
    after: Mapping[str, float],
    uncapped_names: Iterable[str],
    tol: float,
) -> list[str]:
    """Return violations if uncapped names were not lifted pro-rata.

    Redistributing excess weight pro-rata leaves the uncapped names'
    weights *relative to each other* untouched — every one of them is
    multiplied by the same lift factor.  This check compares each uncapped
    name's after/before ratio against the first one's, so a redistribution
    that favoured some names over others is reported by name.
    """
    violations: list[str] = []
    reference: tuple[str, float] | None = None

    for name in uncapped_names:
        if name not in before or name not in after:
            violations.append(f"{name} is missing from the before or after weights")
            continue
        if before[name] <= 0.0:
            violations.append(
                f"{name} has non-positive input weight {before[name]!r}, "
                "which has no proportion to preserve"
            )
            continue

        ratio = after[name] / before[name]
        if reference is None:
            reference = (name, ratio)
            continue

        reference_name, reference_ratio = reference
        if not math.isclose(ratio, reference_ratio, rel_tol=tol, abs_tol=tol):
            violations.append(
                f"{name} was lifted {ratio!r}x but {reference_name} was lifted "
                f"{reference_ratio!r}x; redistribution was not pro-rata"
            )

    return violations
