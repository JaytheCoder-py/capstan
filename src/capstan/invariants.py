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

from capstan._text import summarise_names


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
