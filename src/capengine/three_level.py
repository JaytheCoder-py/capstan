"""Rule 4.5 three-level capping.

FTSE Russell Capping Methodology guide v5.2 (June 2026), rule 4.5.
Stage 1 is rule 4.4 at 10%:

    Any companies whose weights are greater than 10% are capped at 10%.
    The weights of all lower ranking companies are increased
    correspondingly. The weights of lower ranking companies are then
    checked and if they exceed 10% they are also capped at 10%. This
    process is repeated until no constituent weight exceeds 10%.

Stage 2 then walks a ladder of rank positions.  Sub-stage 2a notes that
"if the second largest company is capped at 10% its weight will be
reduced to 9% as detailed in Stage 2b below. Thus only one company will
have a 10% weight in the index."  Sub-stages 2b to 2e each read like:

    If the weight of the second largest company is greater than 9%, the
    company's weight is capped at 9% and the weights of the remaining
    companies are increased correspondingly.
    Following this procedure, if the total index weight of those companies
    whose individual weights exceed 5% is NOT greater than 40% then no
    further capping is required.
    However, if the total index weight of those companies whose individual
    weights exceed 5% IS greater than 40%, then the procedure moves onto
    stage 2c.
    Please note: where the 40% threshold is breached we move to stage 2c
    even if the second largest company has not been capped.

Sub-stage 2f closes the ladder:

    If the weights of the sixth largest company and any lower ranking
    companies are greater than 4%, those companies' weights are capped at
    4% and the weights of lower ranking companies are increased
    correspondingly.
    The process then moves to Stage 3.

    Stage 3
    Following the application of Stage 2, the weights of each company are
    checked. If the total index weight of those companies whose individual
    weights exceed 5% is greater than 40% in aggregate, then further
    capping is required and Stage 2 is repeated.

Three things the rule leaves open, each recorded in DECISIONS.md:

* Rank positions are read once per pass of stage 2 and a position stops
  taking redistribution once its sub-stage has settled it, capped or not
  (section 8).  Otherwise capping the second largest to 9% can lift the
  third largest past it, and the next sub-stage's "third largest" would
  name the company just capped.
* Sub-stage 2f caps in a single sweep; the outer repetition is stage 3's
  job (section 9).  Every other stage that iterates says so in as many
  words, and this is the only reading under which stage 3 can ever fire.
* Stage 3 repeats on the individual 10% cap as well as the aggregate
  condition (section 10).  The indices this rule serves are published as
  "No company is greater than 10%, and all companies that have a weight
  greater than 5% in aggregate are no more than 40% of the index" (guide
  rule 4.7.4), and a redistribution can lift an unsettled company past
  10% on the way to satisfying the aggregate.
"""

from collections.abc import Mapping
from typing import Final

from capengine._engine import (
    cap_and_redistribute,
    capping_factors,
    pin_and_redistribute,
    rank_by_weight,
    validate_weight_vector,
)
from capengine._text import summarise_names
from capengine.errors import ConvergenceError, InfeasibleCapError
from capengine.schemes import EPS, MAX_ITERATIONS, CapResult

#: Stage 1's cap, and the individual limit the finished index must meet.
INDIVIDUAL_CAP: Final = 0.10

#: Sub-stages 2a to 2e: the level for the largest company, the second
#: largest, and so on down to the fifth.
LADDER_LEVELS: Final = (0.10, 0.09, 0.08, 0.07, 0.06)

#: Sub-stage 2f: the level for "the sixth largest company and any lower
#: ranking companies".
TAIL_LEVEL: Final = 0.04

#: The aggregate condition tested after 2b to 2e and again at stage 3:
#: "the total index weight of those companies whose individual weights
#: exceed 5% is greater than 40%".
AGGREGATE_THRESHOLD: Final = 0.05
AGGREGATE_LIMIT: Final = 0.40

#: The guide letters the sub-stages a to f; the trace uses the same
#: labels so a line can be read straight against the rule.
SUB_STAGES: Final = "abcdef"


def cap_three_level(weights: Mapping[str, float]) -> CapResult:
    """Cap ``weights`` down the rule 4.5 ladder.

    The levels are fixed by the rule, so there is nothing to parameterise.

    **Do not re-cap the result until it stops changing.** The output meets
    both published constraints, but it is not in general a fixpoint of this
    procedure, and re-running can spin asymptotically — see DECISIONS.md
    section 12. Cap once and publish what comes back.
    """
    validate_weight_vector(weights)
    if len(weights) * INDIVIDUAL_CAP < 1.0 - EPS:
        raise InfeasibleCapError(
            f"{len(weights)} companies capped at {INDIVIDUAL_CAP!r} can hold at "
            f"most {len(weights) * INDIVIDUAL_CAP!r} of the index, which is "
            "short of 1.0"
        )

    current = dict(weights)
    settled: set[str] = set()
    trace: list[str] = []

    moves = _run_stage_one(current, settled, trace)

    pass_number = 0
    while True:
        pass_number += 1
        pinned: set[str] = set()
        complete, pass_moves = _run_stage_two(current, pinned, trace, pass_number)
        settled |= pinned
        moves += pass_moves
        if complete:
            break
        if pass_number == MAX_ITERATIONS:
            # A universe too small for the ladder need not announce itself
            # by running a sub-stage out of companies to redistribute to:
            # 2f only caps what is over 4%, so there is usually someone
            # left under it to receive, and the procedure oscillates
            # instead.  Diagnose it as what it is before blaming the
            # arithmetic.
            capacity = _ladder_capacity(len(weights))
            if capacity < 1.0 - EPS:
                raise InfeasibleCapError(
                    f"the ladder holds one company at each of "
                    f"{', '.join(f'{level!r}' for level in LADDER_LEVELS)} and "
                    f"the remaining {len(weights) - len(LADDER_LEVELS)} at "
                    f"{TAIL_LEVEL!r}, which is at most {capacity!r} of the "
                    "index and short of 1.0"
                )
            raise ConvergenceError(
                f"three-level capping ran {MAX_ITERATIONS} passes of stage 2 "
                "without meeting the 10% individual cap and the 5%/40% "
                "aggregate condition together"
            )

    return CapResult(
        weights=current,
        factors=capping_factors(weights, current, settled),
        iterations=moves,
        trace=trace,
    )


def _ladder_capacity(count: int) -> float:
    """Return the most of the index a fully applied ladder can hold.

    One company at each of 10, 9, 8, 7 and 6 per cent, and every company
    below them at 4 per cent.  Below 1.0 the aggregate condition is
    unreachable however the weights are arranged, which needs 20 companies.

    This is not checked up front: the ladder only runs to 2f when the
    aggregate condition is breached, and a small index that never breaches
    it is capped perfectly well.
    """
    return sum(LADDER_LEVELS) + TAIL_LEVEL * max(count - len(LADDER_LEVELS), 0)


def _run_stage_one(
    current: dict[str, float], settled: set[str], trace: list[str]
) -> int:
    """Apply stage 1 — rule 4.4 at 10% — and trace each round."""
    pinned: set[str] = set()
    rounds = cap_and_redistribute(
        current,
        dict.fromkeys(current, INDIVIDUAL_CAP),
        pinned,
        MAX_ITERATIONS,
        "stage 1 of three-level capping",
    )
    settled |= pinned
    trace.extend(
        f"stage 1 round {number}: capped {summarise_names(record.breachers)} at "
        f"{INDIVIDUAL_CAP:.6g}; redistributed {record.excess:.6g}"
        for number, record in enumerate(rounds, start=1)
    )
    return len(rounds)


def _run_stage_two(
    current: dict[str, float],
    pinned: set[str],
    trace: list[str],
    pass_number: int,
) -> tuple[bool, int]:
    """Run one pass of stage 2, ending at an exit check or at stage 3.

    Returns whether the index is now compliant, and how many sub-stages
    actually moved weight.
    """
    # Read once, at the top of the pass: sub-stage 2c asks for "the third
    # largest company", and if the ranking were re-read after 2b it could
    # name the company 2b has just capped (DECISIONS.md section 8).
    ranks = rank_by_weight(current)
    moves = 0

    for position, level in enumerate(LADDER_LEVELS):
        letter = SUB_STAGES[position]
        target = ranks[position]
        excess = pin_and_redistribute(current, {target: level}, pinned)
        moves += excess > 0.0
        trace.append(
            f"pass {pass_number} stage 2{letter}: pinned {target} at "
            f"{level:.6g}; redistributed {excess:.6g}"
        )
        if position == 0:
            # Stage 2a carries no check of its own; the guide first tests
            # the aggregate condition after 2b.
            continue

        check = f"stage 2{letter} check"
        total, over_cap = _compliance(current)
        if not over_cap and total <= AGGREGATE_LIMIT + EPS:
            trace.append(_check_line(pass_number, check, total, "capping complete"))
            return True, moves
        onward = f"continuing to stage 2{SUB_STAGES[position + 1]}"
        trace.append(
            _check_line(pass_number, check, total, _why(over_cap, onward))
        )

    # Sub-stage 2f: one sweep over "the sixth largest company and any lower
    # ranking companies", not a loop of its own (DECISIONS.md section 9).
    breachers = [
        name for name in ranks[len(LADDER_LEVELS) :] if current[name] > TAIL_LEVEL + EPS
    ]
    breachers.sort(key=lambda name: -current[name])
    excess = pin_and_redistribute(current, dict.fromkeys(breachers, TAIL_LEVEL), pinned)
    moves += excess > 0.0
    trace.append(
        f"pass {pass_number} stage 2f: pinned {summarise_names(breachers)} at "
        f"{TAIL_LEVEL:.6g}; redistributed {excess:.6g}"
    )

    total, over_cap = _compliance(current)
    if not over_cap and total <= AGGREGATE_LIMIT + EPS:
        trace.append(_check_line(pass_number, "stage 3", total, "capping complete"))
        return True, moves
    trace.append(
        _check_line(pass_number, "stage 3", total, _why(over_cap, "repeating stage 2"))
    )
    return False, moves


def _compliance(weights: Mapping[str, float]) -> tuple[float, list[str]]:
    """Return the aggregate being tested and any company over the cap."""
    total = sum(
        weight
        for weight in weights.values()
        if weight > AGGREGATE_THRESHOLD + EPS
    )
    over_cap = [
        name for name, weight in weights.items() if weight > INDIVIDUAL_CAP + EPS
    ]
    return total, over_cap


def _why(over_cap: list[str], onward: str) -> str:
    """Name the individual breach when it is what keeps the ladder going."""
    if over_cap:
        return f"{summarise_names(over_cap)} over {INDIVIDUAL_CAP:.6g}; {onward}"
    return onward


def _check_line(pass_number: int, stage: str, total: float, decision: str) -> str:
    return (
        f"pass {pass_number} {stage}: names over {AGGREGATE_THRESHOLD:.6g} total "
        f"{total:.6g}, limit {AGGREGATE_LIMIT:.6g}; {decision}"
    )
