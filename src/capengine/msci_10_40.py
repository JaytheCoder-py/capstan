"""MSCI 10/40 rebalancing.

MSCI 10/40 Indexes Methodology (August 2021).  The UCITS III limits are
10% on any single group entity and 40% on the sum of the group entities
over 5%; MSCI caps below both, "a 'buffer' ... set equal to 10% of the
value of each constraint" (section 3.2.1), giving the three parameters
Appendix I names:

    ICL:   Individual cap limit (9%)
    CCL:   Combined cap limit (36%)
    CT:    Combination Threshold (4.5%)
    Cap pivot:  The lowest weighted group entity at ICL
    High pivot: The highest weighted group entity at CT
    Low pivot:  The lowest weighted group entity at CT
    Fixing Weight: Under/overweight obtained after all pivots have been
                  fixed
    High caps:  Group Entities above CT and below ICL
    Low caps:   Group Entities below CT
    Variable caps: High and low caps not fixed (not forced to ICL or CT)
    Area weight: Sum of all the group entity weights above the CT

This is not a cap-and-redistribute rule, and it is the reason nothing in
``capengine._engine`` is reused here.  The FTSE rules pin a company at a
level and lift the rest; MSCI *forces* a chosen set of entities onto ICL
and CT — upward as readily as downward, which is why entity 2 of the
worked example rises from 8.7% to 9.0% — and then solves for the rest.
There is no convergence loop at all: section 3.2 describes "an iterative
process ... analyzing all possible capping combinations in order to
determine the optimal weight distribution", so the "iteration" of the
appendices is one *candidate solution*, and the engine is a search.

One candidate, from Appendix II:

* Fix the pivots.  Ranks 1 to the cap pivot go to ICL, and the ranks from
  the high pivot down to the low pivot go to CT.  The shortfall is the
  fixing weight: "By fixing the pivots, some weights must be forced at the
  ICL ... and/or CT.  Consequently, we obtain a positive or negative
  weight called 'fixing weight'."
* Allocate it.  "the fixing weight is allocated to the high and low caps
  proportionally to their respective weights ... the factor will be
  1+(fixing weight / sum variable caps)".  If it moves a variable cap onto
  CT or ICL the candidate is abandoned, because "Bringing a group entity
  to the same value as a pivot (CT or ICL) will be equivalent to exploring
  another pivot combination" (DECISIONS.md section 16).
* Correct the combined cap.  "if the allocation succeeds and the sum of
  the group entities' weights above 4.5% exceeds 36%, the algorithm will
  allocate the overweight to the group entities with weights below 4.5%"
  (section 3.2.3), by the two factors of Appendix II: high caps scale by
  ``1-(area over weight / sum high caps)`` and low caps by
  ``1+(area over weight / sum low caps)``.
* Check it.  "The result is then tested for ordering (i.e., none of the
  group entities has crossed a rank) and for constraint breaches."

The pivots are then iterated over the ranges Appendix I gives, and the
surviving candidates are ranked by its three quality criteria — turnover,
maximum relative increase and distance from the parent index.  How to
combine three criteria into one ordering is not stated; DECISIONS.md
section 15 records the choice.

Two consequences worth knowing before calling this:

* Capping factors here are ``final / original`` and can exceed 1, which is
  MSCI's own convention (Appendix III) and not the FTSE one.  Do not run
  ``invariants.factors_valid`` over them — see DECISIONS.md section 13 and
  ``invariants.factors_positive``.
* Appendix II's worked example is an illustrative iteration, not the
  winner of the search over its own input.  ``cap_at_pivots`` reproduces
  it; ``cap_msci_10_40`` finds a lower-turnover solution.  DECISIONS.md
  section 14.
"""

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from itertools import pairwise
from typing import Final

from capengine._engine import rank_by_weight, validate_cap, validate_weight_vector
from capengine._text import summarise_names
from capengine.errors import CappingInputError, InfeasibleCapError
from capengine.schemes import EPS, CapResult

#: Appendix I: "ICL: Individual cap limit (9%)".  Section 3.2.1 derives it
#: as the UCITS 10% less a buffer of "10% of the value of each constraint".
ICL: Final = 0.09

#: Appendix I: "CCL: Combined cap limit (36%)" — the UCITS 40% less the
#: same buffer.
CCL: Final = 0.36

#: Appendix I: "CT: Combination Threshold (4.5%)" — the UCITS 5% less the
#: same buffer.  Only entities *above* CT count towards the combined cap.
CT: Final = 0.045


@dataclass(frozen=True)
class Pivots:
    """One capping combination: the three pivot positions of Appendix I.

    Positions are 1-based ranks into the weight ordering, so they read
    straight against the ID column of the appendix's figures.

    ``cap`` is the cap pivot's position — "The lowest weighted group entity
    at ICL" — so ranks 1 to ``cap`` are forced to ICL and ``cap = 0`` means
    no cap pivot.  ``high`` and ``low`` bracket the entities forced to CT:
    "High pivot: The highest weighted group entity at CT", "Low pivot: The
    lowest weighted group entity at CT".  Both are ``None`` when no entity
    is forced to CT; Appendix I allows a low pivot of none only when there
    is no high pivot, so the two are ``None`` together.
    """

    cap: int
    high: int | None
    low: int | None

    def __str__(self) -> str:
        return f"cap {self.cap}, high {self.high}, low {self.low}"


@dataclass(frozen=True)
class PivotSolution:
    """One candidate solution, carrying every intermediate Appendix II prints.

    The three weight vectors are the appendix's three columns: ``fixed_
    weights`` is "Fixed" (forced entities at their pivot level, variable
    caps still at their original weight), ``allocated`` is "Allocated", and
    ``weights`` is "Final result".

    ``area_overweight`` is zero and the two CCL factors are 1.0 when the
    combined cap needed no correction; the appendix's "CCL over weight set
    and allocation" step only runs when the area weight exceeds CCL.
    """

    pivots: Pivots
    fixed_weights: dict[str, float]
    fixing_weight: float
    variable_cap_total: float
    allocation_factor: float
    allocated: dict[str, float]
    area_weight: float
    high_cap_total: float
    low_cap_total: float
    area_overweight: float
    high_caps_factor: float
    low_caps_factor: float
    weights: dict[str, float]
    turnover: float
    max_relative_increase: float
    distance: float

    @property
    def quality(self) -> tuple[float, float, float]:
        """Appendix I's three quality criteria, lowest-is-best, in its order.

        "The best discrete solution will be based on three quality
        criteria: lowest turnover, lowest maximum increase factor and
        minimum distance from the Parent Index."  Comparing the tuples
        orders them lexicographically (DECISIONS.md section 15).
        """
        return (self.turnover, self.max_relative_increase, self.distance)


def cap_at_pivots(
    weights: Mapping[str, float],
    pivots: Pivots,
    *,
    icl: float = ICL,
    ccl: float = CCL,
    ct: float = CT,
) -> PivotSolution | None:
    """Run Appendix II's calculation for one capping combination.

    Returns ``None`` when the appendix abandons the iteration: a fixing
    weight with no variable cap to take it, an allocation that lands a
    variable cap on a pivot value, a combined-cap correction with no high
    or no low variable area, or a result that crosses a rank or breaches a
    constraint.

    Appendix I's position ranges bound the *search*, not the validity of a
    combination, so ``pivots`` is only checked for internal consistency
    here: a cap pivot past ``CCL/ICL`` is evaluated and then rejected on
    the constraints, as it should be.

    Exposed because Appendix II's worked example is a single iteration and
    is the fixture this engine is pinned against; ``cap_msci_10_40`` is
    what production callers want.
    """
    validate_weight_vector(weights)
    _validate_limits(icl, ccl, ct)
    ranks = rank_by_weight(weights)
    _validate_pivots(pivots, len(ranks))
    return _evaluate(weights, ranks, pivots, icl, ccl, ct)


def cap_msci_10_40(
    weights: Mapping[str, float],
    *,
    icl: float = ICL,
    ccl: float = CCL,
    ct: float = CT,
) -> CapResult:
    """Rebalance ``weights`` onto the MSCI 10/40 constraints.

    Section 3.2: "The process consists in analyzing all possible capping
    combinations in order to determine the optimal weight distribution
    which complies with the 10/40 investment restrictions."  Every pivot
    combination Appendix I admits is evaluated, non-compliant ones are
    discarded, and the survivors are ordered by Appendix I's quality
    criteria.

    The limits are keyword arguments because section 3.4 moves them: the
    10% buffer that makes them 9/36/4.5 is cut to 9%, 4% and 0% as the
    group entity count falls to 18, 17 and 16, so an index with 16 group
    entities is capped at the unbuffered 10/40/5.

    ``CapResult.iterations`` counts the pivot combinations explored — the
    appendices' sense of "iteration".  There is no convergence loop to
    guard: the enumeration is finite by Appendix I's own pivot ranges.
    """
    validate_weight_vector(weights)
    _validate_limits(icl, ccl, ct)
    ranks = rank_by_weight(weights)

    capacity = _capacity(len(ranks), icl, ccl, ct)
    if capacity < 1.0 - EPS:
        raise InfeasibleCapError(
            f"{len(ranks)} group entities under a {icl!r} individual cap and a "
            f"{ccl!r} combined cap on the weights over {ct!r} can hold at most "
            f"{capacity!r} of the index, which is short of 1.0; MSCI 10/40 "
            "section 3.4 requires a minimum of 19 group entities at the "
            "published limits"
        )

    best: PivotSolution | None = None
    explored = 0
    compliant = 0
    for pivots in _combinations(len(ranks), icl, ccl, ct):
        explored += 1
        solution = _evaluate(weights, ranks, pivots, icl, ccl, ct)
        if solution is None:
            continue
        compliant += 1
        if best is None or solution.quality < best.quality:
            best = solution

    if best is None:
        raise InfeasibleCapError(
            f"none of the {explored} pivot combinations for {len(ranks)} group "
            f"entities produced a compliant weight distribution at "
            f"{icl!r}/{ccl!r}/{ct!r}"
        )

    return CapResult(
        weights=best.weights,
        factors={
            name: best.weights[name] / mass for name, mass in weights.items()
        },
        iterations=explored,
        trace=_trace(best, ranks, explored, compliant, icl, ccl, ct),
    )


def _validate_limits(icl: float, ccl: float, ct: float) -> None:
    """Raise unless the three limits can describe an MSCI 10/40 scheme."""
    validate_cap(icl, "the individual cap limit ICL")
    validate_cap(ccl, "the combined cap limit CCL")
    validate_cap(ct, "the combination threshold CT")
    if ct >= icl:
        raise CappingInputError(
            f"the combination threshold CT {ct!r} is not below the individual "
            f"cap limit ICL {icl!r}, so Appendix I's high caps — 'Group "
            "Entities above CT and below ICL' — cannot exist"
        )
    if icl > ccl:
        raise CappingInputError(
            f"the individual cap limit ICL {icl!r} exceeds the combined cap "
            f"limit CCL {ccl!r}, so a single group entity at ICL would breach "
            "the combined cap on its own"
        )


def _validate_pivots(pivots: Pivots, count: int) -> None:
    """Raise unless ``pivots`` is a combination Appendix I admits."""
    if not 0 <= pivots.cap <= count:
        raise CappingInputError(
            f"cap pivot position {pivots.cap!r} is outside 0 to {count}"
        )
    if (pivots.high is None) != (pivots.low is None):
        raise CappingInputError(
            f"the high pivot {pivots.high!r} and the low pivot {pivots.low!r} "
            "must be given together; Appendix I allows a low pivot of none "
            "only when there is no high pivot"
        )
    if pivots.high is None or pivots.low is None:
        return
    # Appendix I: "High pivot position can not go below cap pivot position
    # +1" and "Low pivot position can't go below high pivot position".
    if pivots.high <= pivots.cap:
        raise CappingInputError(
            f"high pivot position {pivots.high!r} is not below the cap pivot "
            f"position {pivots.cap!r}; the two would force one group entity "
            "onto both limits"
        )
    if pivots.low < pivots.high:
        raise CappingInputError(
            f"low pivot position {pivots.low!r} outranks the high pivot "
            f"position {pivots.high!r}"
        )
    if pivots.low > count:
        raise CappingInputError(
            f"low pivot position {pivots.low!r} is past the last of {count} "
            "group entities"
        )


def _capacity(count: int, icl: float, ccl: float, ct: float) -> float:
    """Return the most of the index ``count`` group entities can hold.

    With ``k`` entities above the combination threshold, those ``k`` hold at
    most ``min(CCL, k * ICL)`` between them and the rest hold at most CT
    each.  The best ``k`` is the argument of the maximum below.

    At the published limits this is short of 1.0 until there are 19 group
    entities, which is section 3.4's own floor: "A minimum of 19 group
    entities in the Parent Index is required at any point in time for an
    MSCI 10/40 Index to be rebalanced".  With the buffer removed it falls
    to 16, which is section 3.4's other number: the index "will need to be
    discontinued if the number of group entities drops below 16 as
    mathematically no solution can satisfy the 10% and 40% constraints".
    """
    return max(
        min(ccl, above * icl) + (count - above) * ct for above in range(count + 1)
    )


def _combinations(count: int, icl: float, ccl: float, ct: float) -> Iterator[Pivots]:
    """Enumerate the pivot combinations, in Appendix I's stated order.

    "The pivots are searched in the following order: cap pivot, high pivot,
    and low pivot", each "including none".  Two of the appendix's iteration
    rules bound the enumeration and are applied here rather than left to
    the compliance check: the cap pivot "goes from position 0 to 4 (0=none,
    4 is the max. allowed by the 10/40 constraints)", which is ``CCL/ICL``
    entities at ICL, and "The sum of weights between low and high pivots
    cannot exceed (group entity's sum)-(cap pivot position * ICL)", which
    caps the length of the run forced to CT (DECISIONS.md section 17).
    """
    for cap in range(min(int(ccl / icl + EPS), count) + 1):
        yield Pivots(cap, None, None)
        room = 1.0 - cap * icl
        for high in range(cap + 1, count + 1):
            for low in range(high, count + 1):
                if (low - high + 1) * ct > room + EPS:
                    break
                yield Pivots(cap, high, low)


def _evaluate(
    weights: Mapping[str, float],
    ranks: list[str],
    pivots: Pivots,
    icl: float,
    ccl: float,
    ct: float,
) -> PivotSolution | None:
    """Run Appendix II over one pivot combination, or abandon it."""
    forced = {name: icl for name in ranks[: pivots.cap]}
    if pivots.high is not None and pivots.low is not None:
        forced.update({name: ct for name in ranks[pivots.high - 1 : pivots.low]})
    variable = [name for name in ranks if name not in forced]

    # "By fixing the pivots, some weights must be forced at the ICL ...
    # and/or CT.  Consequently, we obtain a positive or negative weight
    # called 'fixing weight'."  Figure 2 shows it as the shortfall of the
    # Fixed column against the index total.
    fixed_weights = {name: forced.get(name, weights[name]) for name in ranks}
    variable_cap_total = sum(weights[name] for name in variable)
    total = sum(weights.values())
    fixing_weight = total - sum(forced.values()) - variable_cap_total

    if not variable:
        # "there must be at least one of them if the fixing weight is not 0".
        if abs(fixing_weight) > EPS:
            return None
        allocation_factor = 1.0
    else:
        allocation_factor = 1.0 + fixing_weight / variable_cap_total
    allocated = {
        name: forced.get(name, weights[name] * allocation_factor) for name in ranks
    }

    # "if a factor (positive or negative) brings a group entity to the CT or
    # ICL value, the result is abandoned and the next pivots iteration is
    # explored" (DECISIONS.md section 16).
    for name in variable:
        weight = allocated[name]
        if weight <= 0.0:
            return None
        if abs(weight - ct) <= EPS or abs(weight - icl) <= EPS:
            return None

    # "Area weight: Sum of all the group entity weights above the CT" — the
    # comparison is strict, which is what leaves the nine entities sitting
    # exactly on CT out of Figure 4's 37.6.
    area_weight = sum(weight for weight in allocated.values() if weight > ct + EPS)

    # "High caps: Group Entities above CT and below ICL", "Low caps: Group
    # Entities below CT", of which Appendix II's two sums take the
    # *variable* ones — the pivots do not move in this step.  The check
    # above has already put every variable cap more than EPS clear of CT,
    # so these two lists partition ``variable`` and their totals add up to
    # the whole variable mass, which is what lets the reallocation below
    # conserve the index.
    high_caps = [name for name in variable if allocated[name] > ct + EPS]
    low_caps = [name for name in variable if allocated[name] < ct - EPS]
    high_cap_total = sum(allocated[name] for name in high_caps)
    low_cap_total = sum(allocated[name] for name in low_caps)

    final = dict(allocated)
    area_overweight = 0.0
    high_caps_factor = 1.0
    low_caps_factor = 1.0
    if area_weight > ccl + EPS:
        # "if any of the two variable caps areas is equal to 0, the solution
        # is abandoned and the next pivots iteration is explored".
        if not high_caps or not low_caps:
            return None
        area_overweight = area_weight - ccl
        high_caps_factor = 1.0 - area_overweight / high_cap_total
        low_caps_factor = 1.0 + area_overweight / low_cap_total
        for name in high_caps:
            final[name] = allocated[name] * high_caps_factor
        for name in low_caps:
            final[name] = allocated[name] * low_caps_factor

    # "The result is then tested for ordering (i.e., none of the group
    # entities has crossed a rank) and for constraint breaches."
    #
    # The ordering test also does the work of a positivity test, so there
    # is no separate one.  The allocation multiplies every variable cap by
    # one factor, so it cannot reorder them, which puts every high cap
    # above every low cap; the reallocation then scales the high caps by
    # ``(CCL - cap*ICL) / high_cap_total``, and the only way that reaches
    # zero or below is a cap block already at or past CCL, which drives the
    # high caps to or below zero while the low caps rise.  That is a rank
    # crossing, and this line catches it.  A candidate that passes here has
    # no non-positive weight: every fixed entity carries ICL or CT, and
    # every variable cap was checked above.
    if any(first < second - EPS for first, second in _consecutive(ranks, final)):
        return None
    if max(final.values()) > icl + EPS:
        return None
    if sum(weight for weight in final.values() if weight > ct + EPS) > ccl + EPS:
        return None

    return PivotSolution(
        pivots=pivots,
        fixed_weights=fixed_weights,
        fixing_weight=fixing_weight,
        variable_cap_total=variable_cap_total,
        allocation_factor=allocation_factor,
        allocated=allocated,
        area_weight=area_weight,
        high_cap_total=high_cap_total,
        low_cap_total=low_cap_total,
        area_overweight=area_overweight,
        high_caps_factor=high_caps_factor,
        low_caps_factor=low_caps_factor,
        weights=final,
        turnover=sum(abs(final[name] - weights[name]) for name in ranks),
        max_relative_increase=max(
            final[name] / weights[name] - 1.0 for name in ranks
        ),
        distance=math.sqrt(sum((final[name] - weights[name]) ** 2 for name in ranks)),
    )


def _consecutive(
    ranks: list[str], weights: Mapping[str, float]
) -> Iterator[tuple[float, float]]:
    """Yield each adjacent pair of weights, in the input ranking's order."""
    return ((weights[higher], weights[lower]) for higher, lower in pairwise(ranks))


def _trace(
    solution: PivotSolution,
    ranks: list[str],
    explored: int,
    compliant: int,
    icl: float,
    ccl: float,
    ct: float,
) -> list[str]:
    """Describe the winning candidate, one line per phase of Appendix II."""
    pivots = solution.pivots
    at_icl = ranks[: pivots.cap]
    at_ct = (
        ranks[pivots.high - 1 : pivots.low]
        if pivots.high is not None and pivots.low is not None
        else []
    )
    forced = " and ".join(
        f"{summarise_names(names)} at {level:.6g}"
        for names, level in ((at_icl, icl), (at_ct, ct))
        if names
    )
    variable = len(ranks) - len(at_icl) - len(at_ct)
    trace = [
        f"search: explored {explored} pivot combinations, {compliant} compliant",
        f"pivots: {pivots} of {len(ranks)}; forced {forced or 'nothing'}",
        (
            f"fixing: weight {solution.fixing_weight:.6g} over variable caps "
            f"{solution.variable_cap_total:.6g}"
        ),
        (
            f"allocation: {variable} variable caps scaled by "
            f"{solution.allocation_factor:.6g}"
        ),
    ]
    check = (
        f"CCL: names over {ct:.6g} total {solution.area_weight:.6g}, limit "
        f"{ccl:.6g}"
    )
    if solution.area_overweight > 0.0:
        trace.append(f"{check}; overweight {solution.area_overweight:.6g}")
        trace.append(
            f"reallocation: high caps {solution.high_cap_total:.6g} scaled by "
            f"{solution.high_caps_factor:.6g}, low caps "
            f"{solution.low_cap_total:.6g} scaled by "
            f"{solution.low_caps_factor:.6g}"
        )
    else:
        trace.append(f"{check}; within the limit")
    load = sum(weight for weight in solution.weights.values() if weight > ct + EPS)
    trace.append(
        f"result: heaviest {max(solution.weights.values()):.6g} against "
        f"{icl:.6g}, names over {ct:.6g} total {load:.6g} against {ccl:.6g}"
    )
    trace.append(
        f"quality: turnover {solution.turnover:.6g}, max relative increase "
        f"{solution.max_relative_increase:.6g}, distance {solution.distance:.6g}"
    )
    return trace
