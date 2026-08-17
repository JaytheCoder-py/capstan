"""Internals shared by the capping engines.

Every published capping rule in the guide is built from the same two
moves: pin a company's weight at a level, and lift everything still free
pro-rata so the index re-sums to one.  Rule 4.4 wraps those in a loop over
one cap; rule 4.3 does the same with a different cap for the largest
company; rule 4.5 drives them from a staged ladder.  The moves live here
so all three agree on the boundary comparison, the iteration guard, and
the capping-factor convention.

Private to the package: the engines are the public surface, and nothing
here is stable enough to promise to callers.
"""

from collections.abc import Container, Mapping
from dataclasses import dataclass

from capengine._text import summarise_names
from capengine.errors import CappingInputError, ConvergenceError, InfeasibleCapError
from capengine.invariants import sums_to_one
from capengine.schemes import EPS


@dataclass(frozen=True)
class CapRound:
    """One pass of a cap-and-redistribute loop.

    ``breachers`` is ordered heaviest first (DECISIONS.md section 1) and
    ``excess`` is the weight the round moved onto the companies that were
    still free.  Engines format their own trace lines from these, because
    the wording differs — rule 4.4 caps everything at one level, while the
    rule 4.5 ladder caps by rank position.
    """

    breachers: list[str]
    excess: float


def validate_weight_vector(weights: Mapping[str, float]) -> None:
    """Raise unless ``weights`` is a normalised distribution of companies.

    Checked before any feasibility test so that an empty universe or a
    percentage-scaled vector is diagnosed as what it is, rather than
    resurfacing as "your cap is too tight" or as a division by zero deep
    in the redistribution step.
    """
    if not weights:
        raise CappingInputError("no constituents to cap")

    # ``not > 0`` rather than ``<= 0`` so that NaN is caught too.
    offenders = [name for name, weight in weights.items() if not weight > 0.0]
    if offenders:
        raise CappingInputError(
            "constituent weights must be positive; "
            f"offending name(s): {summarise_names(offenders)}"
        )

    # Room proportional to the constituent count: an upstream vector that
    # was normalised by division cannot be expected to re-sum to exactly
    # 1.0.
    violations = sums_to_one(weights, tol=len(weights) * EPS)
    if violations:
        raise CappingInputError(
            f"{violations[0]}; capping takes normalised company weights, "
            "not percentages"
        )


def validate_cap(cap: float, label: str) -> None:
    """Raise unless ``cap`` is a usable capping level in ``(0, 1]``."""
    if not 0.0 < cap <= 1.0:
        raise CappingInputError(f"{label} {cap!r} is outside (0, 1]")


def rank_by_weight(weights: Mapping[str, float]) -> list[str]:
    """Order names heaviest first, ties broken by input order.

    DECISIONS.md section 1: the guide's ranking language ("largest",
    "second largest", ...) says nothing about equal weights, so ties fall
    back on the order the names first appear in the input mapping.
    ``sorted`` is stable and a ``dict`` iterates in insertion order, so
    that is exactly what this returns.
    """
    return sorted(weights, key=lambda name: -weights[name])


def pin_and_redistribute(
    current: dict[str, float], levels: Mapping[str, float], pinned: set[str]
) -> float:
    """Pin each name in ``levels`` and lift the free names pro-rata.

    A pinned company takes no further part in redistribution: its weight
    has been settled by the rule that pinned it, and letting a later round
    lift it again would undo that decision.  ``levels`` may name a company
    at or above its current weight, in which case the pin costs nothing
    and this is a pure freeze — the ladder of rule 4.5 settles a rank
    position whether or not the cap at that position actually bit.

    Returns the weight moved onto the free companies.
    """
    excess = 0.0
    for name, level in levels.items():
        # Strict `>` plus the EPS guard (DECISIONS.md sections 2 and 3): a
        # company sitting on its level, or over it by float dust, is pinned
        # where it stands rather than nudged and re-normalised.
        if current[name] > level + EPS:
            excess += current[name] - level
            current[name] = level
        pinned.add(name)

    if excess > 0.0:
        free_mass = sum(
            weight for name, weight in current.items() if name not in pinned
        )
        if free_mass <= 0.0:
            raise InfeasibleCapError(
                f"{excess!r} of index weight was freed by capping "
                f"{summarise_names(sorted(levels))} but every remaining "
                "company is already pinned, so it has nowhere to go"
            )
        lift = (free_mass + excess) / free_mass
        for name in current:
            if name not in pinned:
                current[name] *= lift

    return excess


def cap_and_redistribute(
    current: dict[str, float],
    caps: Mapping[str, float],
    pinned: set[str],
    max_iterations: int,
    label: str,
) -> list[CapRound]:
    """Run the guide's "repeat until nothing breaches" loop over ``caps``.

    ``caps`` gives each company its own level, which is what lets rule
    4.3 hand the largest company a looser cap than everyone else; rule
    4.4 simply passes the same level for every name.  Companies already
    in ``pinned`` are left alone.

    Mutates ``current`` and ``pinned`` and returns one record per round.
    """
    rounds: list[CapRound] = []

    while True:
        breachers = [
            name
            for name, weight in current.items()
            if name not in pinned and weight > caps[name] + EPS
        ]
        if not breachers:
            return rounds
        if len(rounds) == max_iterations:
            raise ConvergenceError(
                f"{label} left {len(breachers)} company/companies above "
                f"their cap after {max_iterations} rounds"
            )
        # Heaviest first, before the weights are pinned to their caps,
        # which would flatten the sort key (DECISIONS.md section 1).
        breachers.sort(key=lambda name: -current[name])

        excess = pin_and_redistribute(
            current, {name: caps[name] for name in breachers}, pinned
        )
        rounds.append(CapRound(breachers, excess))


def capping_factors(
    inputs: Mapping[str, float],
    finals: Mapping[str, float],
    pinned: Container[str],
) -> dict[str, float]:
    """Derive capping factors from the input and final weight vectors.

    A capping factor scales the constituent's mass before the index is
    renormalised, so ``final_i = c_i * m_i / sum_j(c_j * m_j)``.  Companies
    that were never pinned carry ``c = 1`` exactly, which pins the shared
    denominator: ``final_j = m_j / D`` for every free ``j``, hence
    ``D = sum_J(m_j) / sum_J(final_j)`` and ``c_i = final_i * D / m_i``.

    Note this is *not* ``final_i / m_i``.  Redistribution lifts the free
    names, so the denominator absorbs part of the reduction; taking the
    raw ratio would leave the factors inconsistent with the renormalised
    weights and with the guide's own closed form (E.13).

    Every free name shares one ratio because every redistribution
    multiplies them all by the same lift, so any of them fixes ``D``.  A
    pinned name's ratio can only be lower: up to the moment it was pinned
    it was lifted alongside the free names, and after it was pinned they
    carried on without it.  Its factor is therefore at most 1, and is
    exactly 1 when nothing lifted the free names afterwards.

    The free subset *can* be empty, and the rule 4.5 ladder gets there: a
    company pinned in one pass can be pinned again in the next at a
    different rank, and over enough passes every company in the index has
    been pinned at least once.  The factors are still determined — the
    convention only needs *some* company at ``c = 1``, and the free subset
    is just the usual way to find it — so the fallback anchors directly on
    the company held back least.  Dividing every ratio by the largest one
    puts that company on exactly 1.0 and everything else below it.
    """
    free_input_mass = sum(mass for name, mass in inputs.items() if name not in pinned)
    free_final_mass = sum(
        weight for name, weight in finals.items() if name not in pinned
    )
    if free_final_mass <= 0.0:
        ratios = {name: finals[name] / mass for name, mass in inputs.items()}
        largest = max(ratios.values())
        return {name: ratio / largest for name, ratio in ratios.items()}

    denominator = free_input_mass / free_final_mass
    factors = dict.fromkeys(inputs, 1.0)
    for name in inputs:
        if name in pinned:
            factor = finals[name] * denominator / inputs[name]
            # A pinned company can only ever have been held back relative
            # to the free ones, so a factor above 1 is rounding dust from
            # the three operations above — and a company pinned where it
            # already stood, which the rule 4.5 ladder does constantly,
            # lands exactly on 1 in exact arithmetic.  Snapping keeps it on
            # the right side of the ``factor == 1.0`` test callers use.
            # Anything more than EPS over 1 is a real defect, and is left
            # alone for ``factors_valid`` to report.
            factors[name] = 1.0 if 1.0 < factor <= 1.0 + EPS else factor
    return factors
