"""The intra-review table must show the company the values narrative cites.

The narrative guard (``test_reconcile_narrative.py``) stops typed numerals in
prose.  What it cannot stop is a sentence citing a table for a measurement the
table does not display — which is how the values note went stale: it quoted
the intra-review share-drift measurements for the company carrying the factor
ladder, while that table's two worst-six selections no longer picked that
company up.  The row selection therefore takes the carrier explicitly, from
the same computation the note uses, and these tests pin that the carrier's
rows are rendered no matter how well it agrees.
"""

from reconcile import CAPPED_FUNDS, PARENT_FUND, IntraReview, render_intra_review


def comparison(names: list[str], carrier: str) -> IntraReview:
    """One synthetic review where ``carrier`` is the best-agreeing name.

    Every other name agrees worse and drifts further, so neither of the two
    worst-six selections can reach the carrier: if its row appears, it
    appeared through the third criterion and nothing else.
    """
    others = [name for name in names if name != carrier]
    figures = {name: 1 for name in others} | {carrier: 5}
    drift = {name: 0.01 + index * 0.001 for index, name in enumerate(others)}
    drift[carrier] = 0.0001
    return IntraReview(
        review="2025-12",
        first="20251222",
        second="20260306",
        names=names,
        figures=figures,
        drift=drift,
        share_drift={
            CAPPED_FUNDS[0]: {name: 0.002 for name in names},
            PARENT_FUND: {name: 0.003 for name in names},
        },
    )


def test_the_carrier_is_shown_even_when_it_agrees_well() -> None:
    """The carrier's row must exist for the values note's quote to be checked."""
    names = [f"N{index}" for index in range(9)] + ["CAR"]
    rendered = "\n".join(render_intra_review([comparison(names, "CAR")], "CAR"))

    assert "| 2025-12 | CAR | 5 | +0.010% | +0.200% | +0.300% |" in rendered
    # The caption must state the third criterion, not just apply it.
    assert "union of three selections" in rendered
    assert "CAR, the company" in rendered


def test_without_a_carrier_the_selection_is_the_two_worst_six_unions() -> None:
    """No carrier, no third criterion: neither the row nor the caption claim."""
    names = [f"N{index}" for index in range(9)] + ["CAR"]
    rendered = "\n".join(render_intra_review([comparison(names, "CAR")], None))

    assert "| 2025-12 | CAR |" not in rendered
    assert "union of two selections" in rendered
