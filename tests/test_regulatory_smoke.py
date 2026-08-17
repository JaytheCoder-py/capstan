"""An approximate smoke test of rule 4.2 against a published capped index.

FTSE Russell publishes the Russell Top 200 Growth RIC Capped Index, and
discloses enough of its 28 June 2024 snapshot to check the engine's top of
book against real numbers: the parent index's five largest companies, the
same five after RIC capping, and the aggregate of the names over 5%.  The
full universe is not disclosed, so the rest of the index is synthesised.

    uncapped   Microsoft 13.2  Apple 12.2  Nvidia 11.7  Alphabet 8.0
               Amazon 6.9                                   total 52.0
    capped     Microsoft 11.8  Apple 11.0  Nvidia 10.7  Alphabet 7.6
               Amazon 6.5                                   total 47.6

Alphabet's two share lines (4.3 + 3.7 uncapped, 4.1 + 3.5 capped) are
combined into one company, per guide section 3.2.1: "All lines of the same
company are combined as part of the capping process."  The uncapped side is
combined here by ``lines.combine_lines``, which is the call the package
provides for that step and the reason the engine can take a plain company
vector; the capped side is quoted already combined, because it is what the
run is compared against rather than an input to it.

**This test does not reproduce the published numbers exactly, and cannot.**
Two facts fix that before any construction is chosen:

* Rule 4.2's Step 4 conserves the top group at *exactly* z%, which is 48%
  here.  The published five total 47.6%.  No input can produce both.
* The five capped weights are therefore not the output of a capping run on
  the five uncapped weights beside them.  Rule 4.1.1 computes the capping
  factors "based on prices at close on the second Friday of the review
  month" — 14 June 2024 — and the index then floats on those fixed factors
  until the next review.  The 28 June snapshot is two weeks of relative
  price movement past the vector the capping actually saw, which is
  exactly the sort of drift that takes a group from 48.0% to 47.6%.

What the test can assert, and does:

* **The construction does not matter.**  The five outputs are determined by
  the five uncapped weights alone — the group is the same five companies
  whatever the tail looks like, and step 4 is a closed-form split of
  ``z% - sum(w')`` across it.  Five very different tails are run and
  asserted to agree bit for bit, which is the strongest statement available
  about a universe nobody has published.
* **The raw deviation is 0.22pp at worst**, on Microsoft.
* **Put on the same footing — both groups scaled to the same total — the
  deviation falls to 0.14pp**, inside the 0.15pp the reconciliation was
  aimed at.  That is the comparison the drift argument above says is the
  meaningful one, and it is asserted at 0.15pp rather than at whatever the
  measurement happened to give.
"""

import pytest

from capengine.invariants import aggregate_within, respects_cap, sums_to_one
from capengine.lines import combine_lines
from capengine.regulatory import COMBINATION_THRESHOLD, RIC, cap_regulatory
from capengine.schemes import EPS

#: The five largest companies of the Russell Top 200 Growth index at the US
#: close on 28 June 2024, as the *share lines* the index holds them in and in
#: percentage points.  Alphabet is two lines; nobody else here is.
LINES: dict[str, float] = {
    "Microsoft": 13.2,
    "Apple": 12.2,
    "Nvidia": 11.7,
    "Alphabet A": 4.3,
    "Alphabet C": 3.7,
    "Amazon": 6.9,
}

#: Which lines belong to which company.  A line with no entry keys itself,
#: so only the two Alphabet lines appear.
LINE_MAP: dict[str, str] = {
    "Alphabet A": "Alphabet",
    "Alphabet C": "Alphabet",
}

#: The same five as *companies*, which is what rule 4.2 is written about and
#: what the engine takes.  Alphabet is 4.3 + 3.7 = 8.0.
UNCAPPED: dict[str, float] = combine_lines(LINES, LINE_MAP)

#: The same five in the RIC Capped index on the same date.  Alphabet is
#: 4.1 + 3.5, and the five total 47.6 against the parent's 52.0.
DISCLOSED: dict[str, float] = {
    "Microsoft": 11.8,
    "Apple": 11.0,
    "Nvidia": 10.7,
    "Alphabet": 7.6,
    "Amazon": 6.5,
}

#: The undisclosed remainder, and how many synthetic companies carry it.
#: 120 companies in total is the right order for a Russell Top 200 style
#: growth index.
RESIDUAL: float = 100.0 - sum(UNCAPPED.values())
RESIDUAL_NAMES: int = 115


def _scaled(shape: list[float]) -> list[float]:
    """Scale ``shape`` so it holds exactly the undisclosed residual."""
    total = sum(shape)
    return [value / total * RESIDUAL for value in shape]


def constructions() -> dict[str, list[float]]:
    """Five residual tails, from nearly flat to steeply concentrated.

    The steep ones matter: ``geometric 0.90`` puts 4.8 points on its
    largest name, which step 3 caps at 4.5% and step 5a then has to place
    with a non-zero ``d_h``, while ``flat`` drives ``d_h`` to zero and takes
    the skip branch.  Both must leave the disclosed five untouched.
    """
    return {
        "geometric 0.96": _scaled([0.96**index for index in range(RESIDUAL_NAMES)]),
        "geometric 0.90": _scaled([0.90**index for index in range(RESIDUAL_NAMES)]),
        "power law k=6": _scaled(
            [1.0 / (index + 6.0) for index in range(RESIDUAL_NAMES)]
        ),
        "power law k=25": _scaled(
            [1.0 / (index + 25.0) for index in range(RESIDUAL_NAMES)]
        ),
        "flat": [RESIDUAL / RESIDUAL_NAMES] * RESIDUAL_NAMES,
    }


def universe(tail: list[float]) -> dict[str, float]:
    """The disclosed five plus a synthetic tail, as index weights."""
    vector = {
        **UNCAPPED,
        **{f"R{index:03d}": weight for index, weight in enumerate(tail)},
    }
    return {name: percent / 100.0 for name, percent in vector.items()}


def capped_top(tail: list[float]) -> dict[str, float]:
    """Run the engine over one construction and return the five, in points."""
    result = cap_regulatory(universe(tail), RIC)
    return {name: result.weights[name] * 100.0 for name in UNCAPPED}


def test_the_disclosed_five_do_not_depend_on_the_synthetic_tail() -> None:
    """The five outputs are a function of the five uncapped weights alone.

    Step 2 reaches z = 48% at Amazon whatever is below it (52.0 > 48.0 and
    nothing in the tail is large enough to rank above Amazon's 6.9), step 3
    puts every one of the five on 4.5% because every one is over it, and
    step 4 splits ``48 - 22.5 = 25.5`` points across them by ``w - 4.5``.
    Nothing in that chain reads the tail, so a disagreement between two
    constructions would mean the engine is leaking the tail into the group.
    """
    results = {label: capped_top(tail) for label, tail in constructions().items()}
    reference = results["geometric 0.96"]

    for label, got in results.items():
        for name, weight in got.items():
            assert weight == reference[name], f"{label} moved {name}"


def test_the_capped_top_of_book_reproduces_the_published_index() -> None:
    """The reconciliation itself, at both footings.

    E.2.2 with w' = 4.5% throughout:
        share_i = (w_i - 4.5) / 29.5, budget = 48 - 5 x 4.5 = 25.5
        Microsoft 4.5 + 25.5 x 8.7/29.5 = 12.0203   published 11.8
        Apple     4.5 + 25.5 x 7.7/29.5 = 11.1559   published 11.0
        Nvidia    4.5 + 25.5 x 7.2/29.5 = 10.7237   published 10.7
        Alphabet  4.5 + 25.5 x 3.5/29.5 =  7.5254   published  7.6
        Amazon    4.5 + 25.5 x 2.4/29.5 =  6.5746   published  6.5
    Raw, the worst gap is Microsoft's 0.22pp.  Scaling the engine's group
    from its 48.0 to the published 47.6 -- which is what comparing a
    factor-frozen index snapshot to a fresh capping run requires -- brings
    every name inside 0.14pp.
    """
    got = capped_top(constructions()["geometric 0.96"])
    total = sum(got.values())
    published = sum(DISCLOSED.values())

    assert total == pytest.approx(48.0), "step 4 conserves the group at z%"
    assert published == pytest.approx(47.6)

    raw = {name: got[name] - DISCLOSED[name] for name in DISCLOSED}
    assert max(abs(gap) for gap in raw.values()) == pytest.approx(0.2203, abs=5e-4)
    assert max(abs(gap) for gap in raw.values()) < 0.25

    rebased = {
        name: got[name] * published / total - DISCLOSED[name] for name in DISCLOSED
    }
    assert max(abs(gap) for gap in rebased.values()) < 0.15


def test_the_smoke_universe_satisfies_the_ric_target() -> None:
    """Whatever the reconciliation says, the output is a compliant index.

    "All companies that have a weight greater than 4.5% in aggregate are no
    more than 48% of the index; No individual company in the index has a
    weight greater than 20% of the index."
    """
    for label, tail in constructions().items():
        weights = universe(tail)
        result = cap_regulatory(weights, RIC)

        assert sums_to_one(result.weights, tol=len(weights) * EPS) == [], label
        assert respects_cap(result.weights, RIC.individual_cap, tol=1e-9) == [], label
        assert (
            aggregate_within(
                result.weights, COMBINATION_THRESHOLD, RIC.aggregate_cap or 1.0, tol=1e-9
            )
            == []
        ), label
