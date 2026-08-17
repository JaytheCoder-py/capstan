"""Rule 4.2 regulatory capping.

FTSE Russell Capping Methodology guide v5.2 (June 2026), rule 4.2.1:

    The following capping methodology has been created in consideration of
    the European Investment in Transferable Securities (UCITS) and
    Regulated Investment Company (RIC) requirements for diversification and
    the definition of a "Diversified Company" via SEC.5.b(1) of the
    Investment Company Act of 1940 (40 Act).

Every variant states the same pair of targets with different numbers:

    All companies that have a weight greater than 4.5% in aggregate are no
    more than z% of the index;
    No individual company in the index has a weight greater than y% of the
    index.

UCITS 30/18 is the exception and carries no aggregate bullet at all; 4.2.1
says the additional processes "limit the weight of companies using single
or two-level capping using rules 4.3 and 4.4", so that variant is rule
4.3 at 30/18 and is delegated to ``cap_two_level``.

The other eight run the guide's six steps:

    Step 1: Cap at company level.  Iteratively cap at y%, exactly as rule
        4.4 does.  "If the weights after the y% capping satisfies the
        capping target or the index has less than 19 companies for UCITS or
        40 Act, [...] they then become the final weights of the index.
        Otherwise, the capping proceeds to the next step."
    Step 2: Select the top group of companies.  "Companies are ranked in
        descending order by their capped index weight and the cumulative
        weight for each company is calculated.  The companies are selected
        for the top group of companies, G by selecting the company that
        intersects and companies within the z% percentile.  [...] The
        weights that are capped at y% in Step 1 are discarded."
    Step 3: Intermediary step.  Two branches on the company count: at 23 or
        more (4.2.2) an iterative 4.5% cap of the *uncapped* weights; below
        23 the assignment ``w' = 4.5%`` inside G and ``w/v x 4.5%`` outside
        it, "where v = max(w_i: for all i not in G)".
    Step 4: Adjust weights for the top group.  E.2.1 (u < 4.5%) or E.2.2
        (u >= 4.5%) lifts G from ``sum(w')`` to z%, where u is "the minimum
        uncapped index weight in the top group G"; then, while any member
        breaches y%, E.3.1 or E.3.2 pins the breachers at y% and re-splits.
    Step 5: Adjust the weights of the remaining companies.  E.5 to E.7 for
        the large branch, E.9 to E.11 for the small one; either way T lands
        on ``1 - z%``.
    Step 6: Calculate capping factor.  ``c_i = w_i*/w_i`` (E.12).

Two structural facts hold whatever the input, and everything the engine
promises rests on them.  Step 4 conserves G at *exactly* z% -- its shares
are normalised, so the elevation adds ``z% - sum(w')`` and no more, and each
E.3 round adds back exactly what pinning freed.  Step 5 conserves T at
exactly ``1 - z%`` -- E.6's differences sum to zero and E.10's shares sum to
one.  The index therefore re-sums to 1 by construction rather than by
renormalisation, and the aggregate target can only ever be breached from
outside the top group (DECISIONS.md section 25).

Three things this rule does that the other engines do not, worth knowing
before calling it.  All three describe the eight six-step variants; UCITS
30/18 behaves exactly as rule 4.3 behaves, because it *is* rule 4.3:

* Its capping factors are ``final / uncapped`` and routinely exceed 1.  Do
  not run ``invariants.factors_valid`` over them -- see DECISIONS.md
  section 19 and ``invariants.factors_positive``.  UCITS 30/18 carries the
  renormalised ``(0, 1]`` factors ``cap_two_level`` returns instead, and
  ``factors_valid`` is the check that applies to that one.
* It can return an index that misses the aggregate target, in two
  documented situations: below the variant's company count, where the guide
  tells it to (Step 1), and where step 5 has too few companies to carry
  ``1 - z%`` under 4.5% (DECISIONS.md section 25).
* It is a fixpoint exactly when its output is compliant, which is a
  consequence of Step 1's short-circuit rather than a property of the
  arithmetic (DECISIONS.md section 26).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from capengine._engine import (
    CapRound,
    cap_and_redistribute,
    rank_by_weight,
    validate_weight_vector,
)
from capengine._text import summarise_names
from capengine.errors import CappingInputError, ConvergenceError, InfeasibleCapError
from capengine.invariants import aggregate_within, respects_cap
from capengine.schemes import EPS, MAX_ITERATIONS, CapResult
from capengine.two_level import cap_two_level

#: The threshold every rule 4.2 target is written against: "All companies
#: that have a weight greater than 4.5% in aggregate ...".  It is also the
#: level Step 3 caps the intermediary weights at, for both branches.
COMBINATION_THRESHOLD: Final = 0.045

#: Step 3 and Step 5 both split on it: "Indices with 23 companies or
#: greater" against "Indices with less than 23 companies".
#:
#: The number is not arbitrary.  The large branch caps every company at
#: 4.5%, which can only hold the index when ``n * 4.5% >= 100%`` — that is,
#: from 23 companies up.  Below it that capping is infeasible by
#: construction, which is why the small branch replaces it with a scaled
#: assignment (DECISIONS.md section 21).
BRANCH_COMPANIES: Final = 23


@dataclass(frozen=True)
class RegulatoryVariant:
    """One row of rule 4.2.1's table of capping targets.

    ``individual_cap`` is the guide's y and ``aggregate_cap`` its z.
    ``minimum_companies`` is Step 1's short-circuit: an index with fewer
    companies than this publishes the y%-capped weights and stops.

    ``aggregate_cap`` and ``minimum_companies`` are ``None`` exactly for
    UCITS 30/18, which is a two-level scheme with no aggregate target;
    ``largest_company_cap`` is its x allowance and is ``None`` for every
    other variant.
    """

    label: str
    individual_cap: float
    aggregate_cap: float | None
    minimum_companies: int | None
    largest_company_cap: float | None = None


#: Rule 4.2.1: "All companies that have a weight greater than 4.5% in
#: aggregate are no more than 38% of the index; No individual company in
#: the index has a weight greater than 9% of the index."  The 38% is the
#: guide's; the companion overview document says 48% and is wrong
#: (DECISIONS.md section 5).  Step 1: "less than 19 companies for UCITS".
UCITS: Final = RegulatoryVariant("UCITS", 0.09, 0.38, 19)

#: Rule 4.2.1: "If the largest company in the index has a weight greater
#: than 30%, it will be capped at 30%.  Any remaining companies in the
#: index that have a weight greater than 18% will be capped at 18%."
UCITS_30_18: Final = RegulatoryVariant(
    "UCITS 30/18", 0.18, None, None, largest_company_cap=0.30
)

#: Rule 4.2.1: 48% aggregate, 20% individual.  Step 1: "15 companies for
#: RIC or RIC 22.5/45".
RIC: Final = RegulatoryVariant("RIC", 0.20, 0.48, 15)

#: Rule 4.2.1: 45% aggregate, 22.5% individual.
RIC_22_5_45: Final = RegulatoryVariant("RIC 22.5/45", 0.225, 0.45, 15)

#: Rule 4.2.1: 45% aggregate, 6% individual.  Step 1: "21 companies for
#: RIC 6/45".
RIC_6_45: Final = RegulatoryVariant("RIC 6/45", 0.06, 0.45, 21)

#: Rule 4.2.1: 45% aggregate, 10% individual.  Step 1: "18 companies for
#: RIC 10/45".
RIC_10_45: Final = RegulatoryVariant("RIC 10/45", 0.10, 0.45, 18)

#: Rule 4.2.1: 48% aggregate, 10% individual.  Step 1: "17 companies for
#: RIC 10/48".
RIC_10_48: Final = RegulatoryVariant("RIC 10/48", 0.10, 0.48, 17)

#: Rule 4.2.1: 22.5% aggregate, 22.5% individual — the 40 Act's own
#: "Diversified Company" test.  Step 1: "19 companies for UCITS or 40 Act".
ACT_40: Final = RegulatoryVariant("40 Act", 0.225, 0.225, 19)

#: Rule 4.2.1: 22.5% aggregate, 15% individual.  Step 1: "20 companies for
#: 40 Act 15/22.5".
ACT_40_15_22_5: Final = RegulatoryVariant("40 Act 15/22.5", 0.15, 0.225, 20)

#: Every variant rule 4.2.1 publishes, keyed by the guide's own label.
VARIANTS: Final[dict[str, RegulatoryVariant]] = {
    variant.label: variant
    for variant in (
        UCITS,
        UCITS_30_18,
        RIC,
        RIC_22_5_45,
        RIC_6_45,
        RIC_10_45,
        RIC_10_48,
        ACT_40,
        ACT_40_15_22_5,
    )
}


def cap_regulatory(
    weights: Mapping[str, float], variant: RegulatoryVariant
) -> CapResult:
    """Cap ``weights`` onto ``variant``'s regulatory target.

    Rule 4.2's six steps, or -- for UCITS 30/18 -- rule 4.3 at 30/18.

    ``CapResult.factors`` are E.12's ``c_i = w_i* / w_i``, which is
    *final over original* and routinely exceeds 1 for the companies the
    capping lifted.  This is the guide's own convention for this rule and
    is not the ``(0, 1]`` convention of rules 4.3, 4.4 and 4.5, so
    ``invariants.factors_valid`` does not apply to this engine's output;
    use ``factors_positive`` with ``factors_reproduce_weights``.
    DECISIONS.md section 19.  **Except for UCITS 30/18**, which is not this
    procedure at all: ``cap_two_level`` returns rule 4.3's renormalised
    ``(0, 1]`` factors, and ``factors_valid`` is what applies to those.

    **The returned weights can miss the capping target, and the caller has
    to check.**  Rule 4.2 has two exits that publish a breach on purpose.
    Step 1 stops below the variant's company count "or the index has less
    than 19 companies for UCITS or 40 Act ... they then become the final
    weights of the index" — whether or not they satisfy the target, because
    below that count nothing satisfies it.  And step 5 hands the companies
    outside the top group the remaining ``1 - z%``, which cannot be carried
    under 4.5% apiece when there are fewer than ``(1 - z%)/4.5%`` of them,
    so the aggregate half of the target is missed (DECISIONS.md section
    25).  The last line of ``CapResult.trace`` states the outcome on every
    exit, as ``target met`` or ``target NOT met``; a caller publishing a
    regulated index should assert it, or re-check the weights with
    ``invariants.respects_cap`` and ``invariants.aggregate_within``.  Both
    those exits and that trace line belong to the six-step procedure:
    UCITS 30/18 has no aggregate target to miss, and ``cap_two_level``'s
    trace is its redistribution rounds and carries no outcome line at all.
    """
    validate_weight_vector(weights)
    if variant.aggregate_cap is None or variant.largest_company_cap is not None:
        return _delegate_to_two_level(weights, variant)

    y = variant.individual_cap
    z = variant.aggregate_cap
    floor = variant.minimum_companies or 0
    if len(weights) * y < 1.0 - EPS:
        raise InfeasibleCapError(
            f"{len(weights)} companies capped at the {variant.label} "
            f"individual cap {y!r} can hold at most {len(weights) * y!r} of "
            "the index, which is short of 1.0"
        )

    capped, trace, rounds = _step_one(weights, variant)
    iterations = len(rounds)
    exit_lines = _short_circuit(weights, capped, variant.label, y, z, floor)
    if exit_lines is not None:
        trace.extend(exit_lines)
        return CapResult(
            weights=capped,
            factors=_capping_factors(weights, capped),
            iterations=iterations,
            trace=trace,
        )

    large = len(weights) >= BRANCH_COMPANIES

    # Step 2.
    group, cumulative = _select_top_group(capped, z)
    members = set(group)
    others = [name for name in weights if name not in members]
    trace.append(
        f"step 2: group G = {summarise_names(group)} ({len(group)} of "
        f"{len(weights)}); cumulative capped weight {cumulative:.6g} "
        f"against z {z:.6g}"
    )
    if not others:
        raise InfeasibleCapError(
            f"every one of the {len(weights)} companies is in the top group, "
            "so step 5 has nobody to distribute the remaining weight over"
        )

    # Step 3.
    if large:
        intermediate, step_three = _intermediate_large(weights)
        iterations += len(step_three)
        trace.extend(
            f"step 3 iter {number}: capped {summarise_names(record.breachers)} at "
            f"{COMBINATION_THRESHOLD:.6g}; redistributed {record.excess:.6g}"
            for number, record in enumerate(step_three, start=1)
        )
    else:
        intermediate, largest_outside = _intermediate_small(
            weights, members, others
        )
        trace.append(
            f"step 3: fewer than {BRANCH_COMPANIES} companies, so w' is "
            f"{COMBINATION_THRESHOLD:.6g} inside G and w/v x "
            f"{COMBINATION_THRESHOLD:.6g} outside it, with v "
            f"{largest_outside:.6g}"
        )

    # Step 4.
    elevated, e3_rounds, step_four = _elevate_top_group(
        weights, intermediate, group, y, z
    )
    iterations += e3_rounds
    trace.extend(step_four)

    # Step 5.
    if large:
        remainder, step_five = _adjust_remainder_large(
            weights, intermediate, others, z
        )
    else:
        remainder, step_five = _adjust_remainder_small(intermediate, others, z)
    trace.append(step_five)

    settled = elevated | remainder
    final = {name: settled[name] for name in weights}
    load = sum(
        weight for weight in final.values() if weight > COMBINATION_THRESHOLD + EPS
    )
    trace.append(
        f"result: {_target_outcome(final, y, z)} - heaviest "
        f"{max(final.values()):.6g} against y {y:.6g}, names over "
        f"{COMBINATION_THRESHOLD:.6g} total {load:.6g} against z {z:.6g}"
    )
    return CapResult(
        weights=final,
        factors=_capping_factors(weights, final),
        iterations=iterations,
        trace=trace,
    )


def _select_top_group(
    capped: Mapping[str, float], z: float
) -> tuple[list[str], float]:
    """Step 2: "Companies are ranked in descending order by their capped
    index weight and the cumulative weight for each company is calculated.
    The companies are selected for the top group of companies, G by
    selecting the company that intersects and companies within the z%
    percentile."

    Returns the group in rank order together with its cumulative weight.
    The company that *intersects* z% is the first whose running total
    reaches it, and it joins the companies below that total, so the loop
    stops after appending it.  Ties in the ranking fall back on input order
    (DECISIONS.md section 1).
    """
    group: list[str] = []
    cumulative = 0.0
    for name in rank_by_weight(capped):
        group.append(name)
        cumulative += capped[name]
        if cumulative >= z - EPS:
            break
    return group, cumulative


def _intermediate_large(
    weights: Mapping[str, float],
) -> tuple[dict[str, float], list[CapRound]]:
    """Step 3, rule 4.2.2: "Any company whose uncapped index weight is
    greater than 4.5% will be capped at 4.5% ... repeated until no company
    weight exceeds 4.5%."

    Run over the *uncapped* weights, not step 1's output: 4.2.2 says
    "uncapped index weight", and every later formula is written against w
    as well (DECISIONS.md section 20).
    """
    current = dict(weights)
    pinned: set[str] = set()
    rounds = cap_and_redistribute(
        current,
        dict.fromkeys(weights, COMBINATION_THRESHOLD),
        pinned,
        MAX_ITERATIONS,
        f"rule 4.2 step 3 capping at {COMBINATION_THRESHOLD:.6g}",
    )
    return current, rounds


def _intermediate_small(
    weights: Mapping[str, float], members: set[str], others: list[str]
) -> tuple[dict[str, float], float]:
    """Step 3 for "Indices with less than 23 companies":

        w_i' = 4.5%             , i in G
             = w_i / v x 4.5%   , i not in G

    "where v = max(w_i: for all i not in G) is the largest uncapped weight
    of all companies that are not in the top group G."

    The guide follows the formula with the same "repeated until no company
    weight exceeds w'" paragraph as 4.2.2, which cannot be a
    cap-and-redistribute loop here: every level is at most 4.5%, so the
    levels total at most ``n x 4.5% < 100%`` for any ``n < 23`` and no
    redistribution can converge.  The formula's assignment is what w' is
    (DECISIONS.md section 21).
    """
    largest_outside = max(weights[name] for name in others)
    intermediate = {
        name: (
            COMBINATION_THRESHOLD
            if name in members
            else weights[name] / largest_outside * COMBINATION_THRESHOLD
        )
        for name in weights
    }
    return intermediate, largest_outside


def _elevation_shares(
    weights: Mapping[str, float],
    current: Mapping[str, float],
    members: list[str],
    smallest: float,
    anchor: str,
) -> dict[str, float]:
    """The numerators E.2.1/E.2.2 — and E.3.1/E.3.2 — split the group by.

    With u < 4.5% (E.2.1, E.3.1) the share is ``|w_k' - u| + w_i - w_i'``,
    where k is the company holding the group's minimum uncapped weight u.
    The offset is what keeps that company's own share at zero rather than
    negative, and it is why the two branches exist at all: with the offset
    dropped, E.2.1 collapses into E.2.2.

    With u >= 4.5% (E.2.2, E.3.2) the share is ``|w_i' - w_i|``.

    ``current`` is w' when this drives step 4's elevation and w* when it
    drives the E.3 loop, which is the only difference between E.2.x and
    E.3.x's numerators.

    That difference is, in fact, no difference at all in the ordinary case,
    which is worth stating so nobody spends an afternoon writing a test for
    it.  The update is affine with one multiplier: ``w* = w' + f s`` with
    ``s = n/sum(n)``, so the next round's numerators are ``n - f n/sum(n) =
    n (1 - f/sum(n))`` -- proportional to the old ones, hence the same
    shares.  The two bases can only diverge when the anchor's own weight
    moves, and the anchor's share is zero, so it moves only if the E.3 loop
    pins *it* at y%.
    """
    if smallest < COMBINATION_THRESHOLD - EPS:
        offset = abs(current[anchor] - smallest)
        return {name: offset + weights[name] - current[name] for name in members}
    return {name: abs(current[name] - weights[name]) for name in members}


def _elevate_top_group(
    weights: Mapping[str, float],
    intermediate: Mapping[str, float],
    group: list[str],
    y: float,
    z: float,
) -> tuple[dict[str, float], int, list[str]]:
    """Step 4: "The top companies that belong to group G, are then elevated
    proportionally from the weights adjusted in Step 3."

    E.2.1 or E.2.2 lifts the group from ``sum(w')`` to z%, and then, "If
    all companies weights are no greater than y% ... the capping proceeds
    to Step 5.  Otherwise", E.3.1 or E.3.2 pins the breaching companies at
    y% and re-splits what that frees, "repeated until all company weights
    are no greater than y%".

    Both formulas conserve the group at exactly z%, whatever the shares
    are, which is the invariant the aggregate target rests on.
    """
    smallest = min(weights[name] for name in group)
    anchor = next(name for name in group if weights[name] == smallest)
    formula = "E.2.1" if smallest < COMBINATION_THRESHOLD - EPS else "E.2.2"

    settled = sum(intermediate[name] for name in group)
    shares = _elevation_shares(weights, intermediate, group, smallest, anchor)
    elevated = {
        name: intermediate[name] + (z - settled) * share
        for name, share in _normalise(shares).items()
    }
    trace = [
        (
            f"step 4 {formula}: u {smallest:.6g} at {anchor}; group lifted "
            f"from {settled:.6g} to {z:.6g}"
        )
    ]

    rounds = 0
    while max(elevated.values()) > y + EPS:
        if rounds == MAX_ITERATIONS:
            raise ConvergenceError(
                f"rule 4.2 step 4 left {len(group)} top-group companies with a "
                f"heaviest weight of {max(elevated.values())!r} after "
                f"{MAX_ITERATIONS} E.3 rounds, still above y {y!r}"
            )
        under = {name for name in group if elevated[name] < y - EPS}
        below = [name for name in group if name in under]
        pinned = [name for name in group if name not in under]
        if not below:
            raise InfeasibleCapError(
                f"every one of the {len(group)} top-group companies is at or "
                f"above y {y!r}, so they total {len(group) * y!r} and cannot "
                f"be brought back to z {z!r}"
            )
        freed = z - sum(elevated[name] for name in below) - y * len(pinned)
        shares = _elevation_shares(weights, elevated, below, smallest, anchor)
        settled_below = {
            name: elevated[name] + freed * share
            for name, share in _normalise(shares).items()
        }
        elevated = {name: y for name in pinned} | settled_below
        rounds += 1
        trace.append(
            f"step 4 E.3 iter {rounds}: pinned {summarise_names(pinned)} at "
            f"{y:.6g}; redistributed {freed:.6g} over {len(below)} company/companies"
        )

    return {name: elevated[name] for name in group}, rounds, trace


def _normalise(shares: Mapping[str, float]) -> dict[str, float]:
    """Divide the E.2/E.3 numerators by their sum.

    The sum vanishes, and the guide says nothing about it.  E.2.1's
    numerator is zero for the company holding u by construction, so an E.3
    round that pins everyone else at y% is left splitting the group's last
    points across a single company with a share of zero.  The shares are
    then equal by symmetry -- the only choice that does not depend on an
    ordering the formula never mentions -- and with one company left it is
    forced anyway, because the group has to come back to z%
    (DECISIONS.md section 24).
    """
    total = sum(shares.values())
    if not total > EPS:
        return dict.fromkeys(shares, 1.0 / len(shares))
    return {name: share / total for name, share in shares.items()}


def _adjust_remainder_large(
    weights: Mapping[str, float],
    intermediate: Mapping[str, float],
    others: list[str],
    z: float,
) -> tuple[dict[str, float], str]:
    """Step 5a, for indices of 23 companies or greater.

    E.5:  ``w_i* = (1-z%) (w_i'/sum_T w' + a x d_i)``
    E.6:  ``d_i = w_i/sum_T w - w_i'/sum_T w'``
    E.7:  ``a = (1/d_h)(0.045/(1-z%) - w_h'/sum_T w')``, "with h denoting
          the company with the highest uncapped weight in group T".

    The shares ``d`` sum to zero, so T lands on ``1-z%`` for any ``a``; what
    ``a`` buys is the level of h, which E.7 solves to put on exactly 4.5%.

    "If d_h is zero then the capping is complete and this step 5a is
    skipped" — a is undefined there, and dropping the ``a x d_i`` term
    leaves E.5 as the plain pro-rata scaling of w' onto ``1-z%``
    (DECISIONS.md section 22).
    """
    uncapped_mass = sum(weights[name] for name in others)
    adjusted_mass = sum(intermediate[name] for name in others)
    differences = {
        name: weights[name] / uncapped_mass - intermediate[name] / adjusted_mass
        for name in others
    }
    heaviest = max(others, key=lambda name: weights[name])

    skipped = not abs(differences[heaviest]) > EPS
    scalar = (
        0.0
        if skipped
        else (
            COMBINATION_THRESHOLD / (1.0 - z)
            - intermediate[heaviest] / adjusted_mass
        )
        / differences[heaviest]
    )
    adjusted = {
        name: (1.0 - z)
        * (intermediate[name] / adjusted_mass + scalar * differences[name])
        for name in others
    }
    detail = (
        f"d_h {differences[heaviest]:.6g} is zero, so the adjustment is "
        "step 5a skipped and w' is scaled pro-rata"
        if skipped
        else f"d_h {differences[heaviest]:.6g} and a {scalar:.6g}"
    )
    return adjusted, (
        f"step 5a: {len(others)} company/companies share {1.0 - z:.6g}; h "
        f"{heaviest} with {detail}"
    )


def _adjust_remainder_small(
    intermediate: Mapping[str, float], others: list[str], z: float
) -> tuple[dict[str, float], str]:
    """Step 5b, for indices with less than 23 companies.

    E.9:   ``w_i* = w_i' + a x d_i``
    E.10:  ``d_i = (4.5% - w_i') / sum_T (4.5% - w_j')``
    E.11:  ``a = (1 - z%) - sum_T w_i'``

    The shares sum to one, so T lands on ``1-z%`` exactly.  They are 0/0
    when every company in T is already at 4.5% — which happens only when
    they all carry the same uncapped weight, since ``w_i' = w_i/v x 4.5%``
    — and the shares are then equal by symmetry (DECISIONS.md section 23).
    """
    gaps = {name: COMBINATION_THRESHOLD - intermediate[name] for name in others}
    total = sum(gaps.values())
    scalar = (1.0 - z) - sum(intermediate[name] for name in others)
    if total > EPS:
        shares = {name: gap / total for name, gap in gaps.items()}
    else:
        shares = dict.fromkeys(others, 1.0 / len(others))
    adjusted = {
        name: intermediate[name] + scalar * shares[name] for name in others
    }
    return adjusted, (
        f"step 5b: {len(others)} company/companies share {1.0 - z:.6g}; a "
        f"{scalar:.6g} over a total gap of {total:.6g}"
    )


def _delegate_to_two_level(
    weights: Mapping[str, float], variant: RegulatoryVariant
) -> CapResult:
    """Run UCITS 30/18 as rule 4.3, which is what rule 4.2.1 states it as.

    The guard is for a hand-built ``RegulatoryVariant``: with neither an
    aggregate cap nor an x allowance there is no rule to apply, and saying
    so beats capping at y% and calling it regulatory.
    """
    if variant.largest_company_cap is None:
        raise CappingInputError(
            f"{variant.label} has no aggregate cap and no largest-company "
            "allowance, so neither rule 4.2's six steps nor rule 4.3 can "
            "run for it"
        )
    return cap_two_level(weights, variant.largest_company_cap, variant.individual_cap)


def _step_one(
    weights: Mapping[str, float], variant: RegulatoryVariant
) -> tuple[dict[str, float], list[str], list[CapRound]]:
    """Step 1: "Any company whose uncapped index weight u% is greater than
    y% will be capped at y% ... repeated until no company weight exceeds
    y%." """
    y = variant.individual_cap
    current = dict(weights)
    pinned: set[str] = set()
    rounds = cap_and_redistribute(
        current,
        dict.fromkeys(weights, y),
        pinned,
        MAX_ITERATIONS,
        f"rule 4.2 step 1 ({variant.label}) capping at {y:.6g}",
    )
    trace = [
        f"step 1 iter {number}: capped {summarise_names(record.breachers)} at "
        f"{y:.6g}; redistributed {record.excess:.6g}"
        for number, record in enumerate(rounds, start=1)
    ]
    if not rounds:
        trace.append(f"step 1: no company exceeded {y:.6g}")
    return current, trace, rounds


def _target_outcome(weights: Mapping[str, float], y: float, z: float) -> str:
    """"target met" or "target NOT met", against both halves of 4.2.1.

    "All companies that have a weight greater than 4.5% in aggregate are no
    more than z% of the index; No individual company in the index has a
    weight greater than y% of the index."  Both are tested, on every exit,
    so the phrase means the same thing wherever it appears in the trace.
    """
    missed = respects_cap(weights, y, EPS) or aggregate_within(
        weights, COMBINATION_THRESHOLD, z, EPS
    )
    return "target NOT met" if missed else "target met"


def _short_circuit(
    weights: Mapping[str, float],
    capped: Mapping[str, float],
    label: str,
    y: float,
    z: float,
    floor: int,
) -> list[str] | None:
    """Step 1's two exits, or ``None`` when the procedure continues.

    "If the weights after the y% capping satisfies the capping target or
    the index has less than 19 companies for UCITS or 40 Act, [...] they
    then become the final weights of the index.  Otherwise, the capping
    proceeds to the next step."

    Only the aggregate half of the target decides the *exit*: Step 1 has
    just driven every company to y% or below, so the individual half holds
    by construction.  The reported outcome still names both, so that the
    trace vocabulary does not change meaning between exits.

    The second exit always reports a miss — it is only reached when the
    first one did not fire — which is the guide's instruction and not a
    defect: below the count no weight vector satisfies the target at all
    (DECISIONS.md section 25).
    """
    outcome = _target_outcome(capped, y, z)
    load = sum(
        weight
        for weight in capped.values()
        if weight > COMBINATION_THRESHOLD + EPS
    )
    if not aggregate_within(capped, COMBINATION_THRESHOLD, z, EPS):
        return [
            (
                f"step 1: {outcome} - names over "
                f"{COMBINATION_THRESHOLD:.6g} total {load:.6g} against {z:.6g}"
            )
        ]
    if len(weights) < floor:
        return [
            (
                f"step 1: {len(weights)} companies is below the "
                f"{label} floor of {floor}, so "
                f"the y%-capped weights are final; {outcome} - names over "
                f"{COMBINATION_THRESHOLD:.6g} total {load:.6g} against "
                f"{z:.6g}"
            )
        ]
    return None


def _capping_factors(
    weights: Mapping[str, float], final: Mapping[str, float]
) -> dict[str, float]:
    """E.12: ``c_i = w_i* / w_i``."""
    return {name: final[name] / mass for name, mass in weights.items()}
