"""Appendix C capping for the FTSE Nareit US Real Estate Capped Index Series.

FTSE Nareit US Real Estate Capped Index Series ground rules, v3.7 (August
2025), Appendix C, "Capping methodology".  The objective first:

    The objective of capping the FTSE Nareit US Real Estate Capped Index
    Series is to achieve no greater than 22.5% cap in any stock and all
    stocks above 5% to not exceed 45%.  The weights within the index are
    allowed to float intra-review until the next quarterly review.

Then the four stages, their operative wording quoted at length because
every one of them is short and each sentence does work:

    Stage one:
    If stocks from reserve lists are to be added, the weight of these stocks
    will be capped at 3% and its weight is retained.  The combined weight of
    the stocks drawn from the reserve lists may not exceed 30% of the index.

    Stage two:
    No individual company in the index can be greater than 22.5%.  A company
    with a weight greater than 22.5% is capped at 22.5% capping weight*.

    Stage three:
    Reweight and re-rank all companies by resulting weights largest to
    smallest.  Find the highest-ranked company by accumulated weight that is
    greater than 45%.  This company and the companies ranked before it form
    the top capping group.

    If the lowest-ranked company in the top capping group is less than 5%, no
    further capping is needed.  Otherwise proportionately cap the uncapped
    companies in the top capping group such that top capping group has an
    aggregate weight of 45% in the index**.

    If the result of this round of capping causes any issues in the top
    capping group to fall below 4.5%, the weights of those companies will be
    capped at 4.5%.

    Stage four:
    If the individual weights of the remaining lower ranking uncapped
    companies are greater than 4.5%, they will be capped at 4.5%.

    *In the case more than two companies require 22.5% capping, then the top
    capping weight will be revaluated.
    **Companies capped at 22.5% will not be capped further.

Four things about this engine are worth knowing before calling it.

* **Its capping factors are in ``(0, 1]``**, and ``invariants.factors_valid``
  applies.  That is not obvious -- stage three's 4.5% sentence sets a
  company's weight *up* off its proportionally capped value, which is the
  move that puts MSCI's factors above 1 (DECISIONS.md section 13).  It cannot
  here, because the stop test above it only lets stage three run when the
  group's lowest-ranked member is at least 5%, so every member meets the
  floor from above and 4.5% is a cut.  DECISIONS.md section 30.
* **It is a fixpoint exactly when its output meets the objective**, which it
  almost always does.  The reason is the stop test again -- see
  ``cap_nareit``'s docstring for the proof, and DECISIONS.md section 31.
* **It can return an index that misses the objective**, in one documented
  shape: four or more companies at 22.5%, where the fourth sits outside the
  top capping group and footnote ** forbids capping it further.  The last
  line of ``CapResult.trace`` says ``target met`` or ``target NOT met`` on
  every exit.
* **The reserve list is a caller input.**  Rule 5.9 maintains one only for
  the FTSE Nareit All Mortgage Capped Index, and which stocks were drawn from
  it at a given review is not derivable from a weight vector, so
  ``reserve_list`` is passed in and defaults to empty.
"""

from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from typing import Final

from capengine._engine import (
    CapRound,
    cap_and_redistribute,
    capping_factors,
    pin_and_redistribute,
    rank_by_weight,
    validate_weight_vector,
)
from capengine._text import summarise_names
from capengine.errors import CappingInputError, InfeasibleCapError
from capengine.invariants import aggregate_within, respects_cap
from capengine.schemes import EPS, MAX_ITERATIONS, CapResult

#: Stage one: "the weight of these stocks will be capped at 3%".  Rule 5.9.2
#: states the same pair for the reserve list itself -- "Each constituent will
#: be capped at 3% and in aggregate shall not exceed 30%."
RESERVE_CAP: Final = 0.03

#: Stage one: "The combined weight of the stocks drawn from the reserve lists
#: may not exceed 30% of the index."
RESERVE_AGGREGATE_CAP: Final = 0.30

#: Stage two: "No individual company in the index can be greater than 22.5%",
#: and the first half of the appendix's objective.
INDIVIDUAL_CAP: Final = 0.225

#: Stage three: "such that top capping group has an aggregate weight of 45% in
#: the index", and the second half of the objective.
GROUP_AGGREGATE_CAP: Final = 0.45

#: Stage three's stop test: "If the lowest-ranked company in the top capping
#: group is less than 5%, no further capping is needed."  It is also the
#: threshold the objective is written against -- "all stocks above 5% to not
#: exceed 45%" -- which is why it can stop the procedure (DECISIONS.md section
#: 29).
GROUP_ENTRY_THRESHOLD: Final = 0.05

#: Stage three's floor and stage four's cap, which are the same number: "to
#: fall below 4.5%, the weights of those companies will be capped at 4.5%" and
#: "greater than 4.5%, they will be capped at 4.5%".
RESIDUAL_CAP: Final = 0.045

#: Footnote *: "In the case more than two companies require 22.5% capping".
#: Two companies at 22.5% accumulate to exactly 45%, which stage three's
#: target can still accommodate; three accumulate to 67.5%, which no capping
#: of the others can bring back under footnote ** (DECISIONS.md section 28).
REVALUATION_TRIGGER: Final = 2


def cap_nareit(
    weights: Mapping[str, float], reserve_list: AbstractSet[str] = frozenset()
) -> CapResult:
    """Cap ``weights`` onto Appendix C's 22.5%/45% objective.

    ``weights`` is a company vector: combine share lines with
    ``lines.combine_lines`` first, because every sentence of the appendix
    ranks and caps *companies* (guide rule 3.2.1).  ``reserve_list`` names the
    stocks drawn from the reserve list at this review, which stage one caps at
    3% and holds there; it is empty for an index with no reserve list, which
    is every index in the series except FTSE Nareit All Mortgage.

    ``CapResult.factors`` follow the ``(0, 1]`` convention and
    ``invariants.factors_valid`` applies to them.  Each stage either pins a
    company at or below where it stood and lifts the rest, or scales a group
    down; nothing in the appendix ever lifts a named company, so no factor
    can exceed 1.  Stage three's 4.5% floor is the case that looks like an
    exception and is not: it only runs when the group's lowest-ranked member
    is at least 5%, so setting a member to 4.5% is a cut, and DECISIONS.md
    section 30 has the proof.

    **The engine is a fixpoint exactly when its output meets the objective**,
    and then it is exact: capping that output returns it bit for bit with
    every factor at 1.  After a full run the group holds at least 45% and
    every company outside it is at most 4.5%, so on the second run the
    accumulated weight first passes 45% at a company that is either outside
    the group (at most 4.5%) or floored inside it (exactly 4.5%) -- either way
    under 5%, so stage three's stop test fires and nothing moves.  A run that
    stopped early is a fixpoint for the plainer reason that it changed nothing
    to begin with.

    The converse holds too, and it is not a technicality: where the output
    misses the objective -- the four-at-the-cap shape below -- the second run
    *does* move weight, because the uncapped fourth company is then the
    largest name and the re-ranking builds a different group around it.  Cap
    once and publish; a second pass does not repair the first.  DECISIONS.md
    section 31.

    **The returned weights can miss the objective**, in one shape: four or
    more companies capped at 22.5%.  The top capping group is then the top
    three, and the fourth sits outside it holding 22.5%, which footnote **
    forbids capping further and stage four therefore leaves alone.  The last
    trace line reports ``target met`` or ``target NOT met`` on every exit;
    a caller publishing the index should read it, or re-check the weights
    with ``invariants.respects_cap`` and ``invariants.aggregate_within``.

    Raises:
        CappingInputError: ``weights`` is not a normalised company vector, or
            ``reserve_list`` names a stock the index does not hold.
        InfeasibleCapError: too few companies sit outside the top capping
            group to carry the rest of the index at 4.5% apiece.
        ConvergenceError: a redistribution loop did not settle within
            ``MAX_ITERATIONS`` rounds.
    """
    validate_weight_vector(weights)
    _validate_reserve_list(weights, reserve_list)

    current = dict(weights)
    pinned: set[str] = set()
    trace = [_stage_one(current, reserve_list, pinned)]

    at_cap, rounds = _stage_two(current, pinned)
    iterations = len(rounds)
    trace.extend(
        f"stage 2 iter {number}: capped {summarise_names(record.breachers)} at "
        f"{INDIVIDUAL_CAP:.6g}; redistributed {record.excess:.6g}"
        for number, record in enumerate(rounds, start=1)
    )
    # The count, not just the names: footnote * is a test on it, and it is
    # what decides whether the objective is reachable at all (section 28).
    trace.append(
        f"stage 2: {len(at_cap)} company/companies capped at "
        f"{INDIVIDUAL_CAP:.6g}"
    )

    group, accumulated = _select_top_group(current)
    lowest = current[group[-1]]
    trace.append(
        f"stage 3: top capping group {summarise_names(group)} ({len(group)} of "
        f"{len(weights)}); accumulated weight {accumulated:.6g} against "
        f"{GROUP_AGGREGATE_CAP:.6g}, lowest-ranked member {lowest:.6g}"
    )

    if lowest < GROUP_ENTRY_THRESHOLD - EPS:
        trace.append(
            f"stage 3: lowest-ranked member {lowest:.6g} is below "
            f"{GROUP_ENTRY_THRESHOLD:.6g}, so no further capping is needed"
        )
    else:
        trace.extend(_stage_three(current, group, at_cap, pinned))
        stage_four = _stage_four(current, pinned)
        iterations += len(stage_four)
        trace.extend(
            f"stage 4 iter {number}: capped {summarise_names(record.breachers)} "
            f"at {RESIDUAL_CAP:.6g}; redistributed {record.excess:.6g}"
            for number, record in enumerate(stage_four, start=1)
        )
        if not stage_four:
            trace.append(f"stage 4: no company exceeded {RESIDUAL_CAP:.6g}")

    final = {name: current[name] for name in weights}
    load = sum(
        weight for weight in final.values() if weight > GROUP_ENTRY_THRESHOLD + EPS
    )
    trace.append(
        f"result: {_objective_outcome(final)} - heaviest "
        f"{max(final.values()):.6g} against {INDIVIDUAL_CAP:.6g}, names over "
        f"{GROUP_ENTRY_THRESHOLD:.6g} total {load:.6g} against "
        f"{GROUP_AGGREGATE_CAP:.6g}"
    )
    return CapResult(
        weights=final,
        factors=capping_factors(weights, final, pinned),
        iterations=iterations,
        trace=trace,
    )


def _validate_reserve_list(
    weights: Mapping[str, float], reserve_list: AbstractSet[str]
) -> None:
    """Raise unless every reserve name is a company in the index.

    The argument is the set of stocks *drawn* from the reserve list and added
    at this review, not the reserve list itself, so a name the index does not
    hold means the caller and the engine disagree about what was added.
    Ignoring it would publish an index whose reserve block was never capped.
    """
    absent = [name for name in reserve_list if name not in weights]
    if absent:
        raise CappingInputError(
            "reserve list names stock(s) that are not in the index: "
            f"{summarise_names(sorted(absent))}"
        )


def _stage_one(
    current: dict[str, float], reserve_list: AbstractSet[str], pinned: set[str]
) -> str:
    """Stage one: cap the reserve-list additions at 3%, the block at 30%.

    "The weight of these stocks will be capped at 3% and its weight is
    retained" -- "retained" is read as pinning (DECISIONS.md section 27): the
    stock holds its capped weight through stages 2 to 4 rather than floating
    back up on the next redistribution, which is the only reading under which
    the 3% cap survives the rest of the procedure.

    "The combined weight of the stocks drawn from the reserve lists may not
    exceed 30% of the index" bites only above ten additions, since ten at 3%
    is exactly 30%.  Over that, the block is scaled proportionately onto 30%,
    which is the one adjustment that keeps the additions in the order the
    reserve list ranked them (DECISIONS.md section 27).
    """
    if not reserve_list:
        return "stage 1: no reserve-list additions"

    levels = {
        name: min(current[name], RESERVE_CAP)
        for name in current
        if name in reserve_list
    }
    combined = sum(levels.values())
    scaled = combined > RESERVE_AGGREGATE_CAP + EPS
    if scaled:
        levels = {
            name: level * RESERVE_AGGREGATE_CAP / combined
            for name, level in levels.items()
        }

    excess = pin_and_redistribute(current, levels, pinned)
    detail = (
        f"the block totalled {combined:.6g}, over {RESERVE_AGGREGATE_CAP:.6g}, "
        f"so it was scaled onto {RESERVE_AGGREGATE_CAP:.6g}"
        if scaled
        else f"the block totals {combined:.6g}, within {RESERVE_AGGREGATE_CAP:.6g}"
    )
    return (
        f"stage 1: capped {len(levels)} reserve-list addition(s) at "
        f"{RESERVE_CAP:.6g}; {detail}; redistributed {excess:.6g}"
    )


def _stage_two(
    current: dict[str, float], pinned: set[str]
) -> tuple[set[str], list[CapRound]]:
    """Stage two: "A company with a weight greater than 22.5% is capped at
    22.5% capping weight."

    Run as the guide's usual cap-and-redistribute loop rather than a single
    pass: pinning the breachers lifts everyone still free, which can push a
    company that was just under 22.5% over it.  Returns the companies this
    stage put on the cap, which is what footnote * counts and footnote **
    protects.
    """
    already = set(pinned)
    rounds = cap_and_redistribute(
        current,
        dict.fromkeys(current, INDIVIDUAL_CAP),
        pinned,
        MAX_ITERATIONS,
        f"Appendix C stage 2 capping at {INDIVIDUAL_CAP:.6g}",
    )
    return pinned - already, rounds


def _select_top_group(current: Mapping[str, float]) -> tuple[list[str], float]:
    """Stage three: "Reweight and re-rank all companies by resulting weights
    largest to smallest.  Find the highest-ranked company by accumulated
    weight that is greater than 45%.  This company and the companies ranked
    before it form the top capping group."

    The group is therefore the shortest run from the top whose accumulated
    weight passes 45%, and the company that passes it is *in* the group.  The
    comparison is strict (DECISIONS.md section 2), which is what puts a third
    company into the group when two are capped at 22.5% and accumulate to
    exactly 45%.

    "Reweight" is already done: every stage redistributes what it caps, so
    ``current`` sums to one on entry.  Ties in the ranking fall back on input
    order (DECISIONS.md section 1).

    A run always exists, because the whole index accumulates to 1.
    """
    group: list[str] = []
    accumulated = 0.0
    for name in rank_by_weight(current):
        group.append(name)
        accumulated += current[name]
        if accumulated > GROUP_AGGREGATE_CAP + EPS:
            break
    return group, accumulated


def _stage_three(
    current: dict[str, float],
    group: list[str],
    at_cap: set[str],
    pinned: set[str],
) -> list[str]:
    """Stage three's capping: the group onto 45%, then the 4.5% floor.

    "Proportionately cap the uncapped companies in the top capping group such
    that top capping group has an aggregate weight of 45% in the index" --
    the members footnote ** has frozen at 22.5% keep their weight, and the
    rest share what is left of the 45% in proportion to what they hold.

    Footnote * suspends that freeze when more than two companies were capped
    at 22.5%: their 22.5% capping weight is itself revaluated, which here
    means they join the proportional capping like any other member
    (DECISIONS.md section 28).  Without it the group would be stuck at 67.5%
    or more, because three frozen members already outweigh the target.

    "If the result of this round of capping causes any issues in the top
    capping group to fall below 4.5%, the weights of those companies will be
    capped at 4.5%" is applied as written -- one pass, no re-proportioning
    afterwards -- so the group can close above 45% (DECISIONS.md section 29).
    """
    revaluated = len(at_cap) > REVALUATION_TRIGGER
    frozen = [
        name
        for name in group
        if name in pinned and not (revaluated and name in at_cap)
    ]
    capped = [name for name in group if name not in frozen]

    held = sum(current[name] for name in frozen)
    share = sum(current[name] for name in capped)
    remaining = GROUP_AGGREGATE_CAP - held
    if remaining < -EPS or not capped:
        raise InfeasibleCapError(
            f"the top capping group's {len(frozen)} frozen member(s) hold "
            f"{held!r} of the index, so its {len(capped)} remaining member(s) "
            f"cannot bring the group back to {GROUP_AGGREGATE_CAP!r}"
        )

    scale = remaining / share
    levels = {name: current[name] for name in frozen}
    floored: list[str] = []
    for name in capped:
        level = current[name] * scale
        if level < RESIDUAL_CAP:
            floored.append(name)
            level = RESIDUAL_CAP
        levels[name] = level

    pin_and_redistribute(current, levels, pinned)
    trace = [
        (
            f"stage 3: {'revaluated the capping weight of ' if revaluated else ''}"
            f"{len(capped)} member(s) scaled by {scale:.6g} onto "
            f"{remaining:.6g}, with {len(frozen)} frozen at {held:.6g}"
        )
    ]
    if floored:
        trace.append(
            f"stage 3: {summarise_names(floored)} fell below "
            f"{RESIDUAL_CAP:.6g} and were set to it, so the group closes at "
            f"{sum(levels.values()):.6g}"
        )
    return trace


def _stage_four(current: dict[str, float], pinned: set[str]) -> list[CapRound]:
    """Stage four: "If the individual weights of the remaining lower ranking
    uncapped companies are greater than 4.5%, they will be capped at 4.5%."

    "Uncapped" is read as "not already pinned by stages 1 to 3"
    (DECISIONS.md section 29), which is what ``cap_and_redistribute`` skips
    over anyway.  The feasibility check in front of the loop turns the one
    case that cannot converge -- too few companies outside the group to hold
    what is left at 4.5% each -- into a statement of the shortfall rather
    than a hundred fruitless rounds.
    """
    free = [name for name in current if name not in pinned]
    carried = 1.0 - sum(current[name] for name in current if name in pinned)
    if len(free) * RESIDUAL_CAP < carried - EPS:
        raise InfeasibleCapError(
            f"{len(free)} company/companies outside the top capping group can "
            f"hold at most {len(free) * RESIDUAL_CAP!r} of the index at "
            f"{RESIDUAL_CAP!r} apiece, which is short of the {carried!r} left "
            "for them"
        )
    return cap_and_redistribute(
        current,
        dict.fromkeys(current, RESIDUAL_CAP),
        pinned,
        MAX_ITERATIONS,
        f"Appendix C stage 4 capping at {RESIDUAL_CAP:.6g}",
    )


def _objective_outcome(weights: Mapping[str, float]) -> str:
    """"target met" or "target NOT met", against Appendix C's own objective.

    "No greater than 22.5% cap in any stock and all stocks above 5% to not
    exceed 45%."  Both halves are tested on every exit, so the phrase means
    the same thing wherever it appears in the trace.  Note the threshold is
    5%, not the 4.5% that stages three and four cap at, and not the 4.5% that
    rule 4.2 of the capping guide writes its aggregate against.
    """
    missed = respects_cap(weights, INDIVIDUAL_CAP, EPS) or aggregate_within(
        weights, GROUP_ENTRY_THRESHOLD, GROUP_AGGREGATE_CAP, EPS
    )
    return "target NOT met" if missed else "target met"
