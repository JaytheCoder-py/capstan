"""Unit tests for share-line combination.

Capping Methodology guide v5.2 section 3.2.1: "All lines of the same company
are combined as part of the capping process."  One sentence, so the tests
here are about the edges the sentence does not mention: a line map that
names lines the vector does not hold, a company whose lines are spread
through the vector, and the ordering of the result.
"""

import pytest

from capengine.errors import CappingInputError
from capengine.lines import combine_lines


def test_lines_of_the_same_company_are_summed() -> None:
    """Guide 3.2.1's whole content, on the case it was written for.

    Alphabet's two lines in the Russell Top 200 Growth snapshot are 4.3 and
    3.7 points, and the capping process sees one 8.0-point company.
    """
    combined = combine_lines(
        {"GOOGL": 0.043, "GOOG": 0.037, "MSFT": 0.132},
        {"GOOGL": "Alphabet", "GOOG": "Alphabet"},
    )
    assert combined == {"Alphabet": pytest.approx(0.080), "MSFT": 0.132}


def test_a_line_absent_from_the_map_keys_itself() -> None:
    """A single-line company needs no entry, and does not get one.

    The map is a statement about which lines belong together, not a roster of
    the index; requiring an identity entry per single-line company would make
    the caller restate the universe to say nothing.
    """
    assert combine_lines({"A": 0.6, "B": 0.4}, {}) == {"A": 0.6, "B": 0.4}


def test_the_company_keeps_the_position_of_its_first_line() -> None:
    """Insertion order is load-bearing downstream.

    ``_engine.rank_by_weight`` breaks ties on the order names first appear in
    the mapping (DECISIONS.md section 1), so a combiner that reordered the
    vector would silently change which of two equal companies is "largest".
    The company therefore lands where its first line was.
    """
    combined = combine_lines(
        {"X1": 0.2, "Y": 0.5, "X2": 0.3},
        {"X1": "X", "X2": "X"},
    )
    assert list(combined) == ["X", "Y"]
    assert combined["X"] == pytest.approx(0.5)


def test_mapping_two_companies_onto_one_key_merges_them() -> None:
    """The map's target is a company key, not a line's own ticker.

    Nothing stops a caller pointing both lines at a name that is not either
    ticker, which is what the guide's "company" is: an identity above the
    listing.
    """
    assert combine_lines({"P": 0.5, "Q": 0.5}, {"P": "Co", "Q": "Co"}) == {"Co": 1.0}


def test_a_map_entry_for_an_absent_line_is_rejected() -> None:
    """A line map naming a ticker the vector does not hold is a mismatch.

    Silently ignoring it hides the case that actually happens: a line map
    built for last quarter's universe, applied to this quarter's, where the
    company whose lines should have merged no longer merges.  The weights
    would still sum to one and nothing downstream would notice.
    """
    with pytest.raises(CappingInputError, match="ZZZ"):
        combine_lines({"A": 1.0}, {"ZZZ": "Something"})


def test_a_line_mapped_onto_another_line_still_present_is_rejected() -> None:
    """``{"GOOG": "GOOGL"}`` with GOOGL also in the vector is ambiguous.

    It could mean "fold GOOG into the GOOGL line" or "GOOGL is itself a line
    of a company called GOOGL that GOOG also belongs to".  The two readings
    agree here, but they stop agreeing the moment GOOGL gets its own map
    entry, so the shape is refused rather than guessed at.
    """
    with pytest.raises(CappingInputError, match="GOOGL"):
        combine_lines({"GOOGL": 0.6, "GOOG": 0.4}, {"GOOG": "GOOGL"})


def test_an_empty_vector_is_rejected() -> None:
    """There is no company vector to hand a capping engine."""
    with pytest.raises(CappingInputError, match="no constituents"):
        combine_lines({}, {})
