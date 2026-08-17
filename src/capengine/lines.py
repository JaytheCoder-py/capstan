"""Share-line combination, the step before every capping rule.

FTSE Russell Capping Methodology guide v5.2 (June 2026), rule 3.2.1:

    All lines of the same company are combined as part of the capping process.

One sentence, and the whole of what the guide says about it — but skipping it
changes answers rather than tidiness.  Every published rule is written about
*companies*: rule 4.4 caps "any company" at y%, rule 4.2 counts "companies
that have a weight greater than 4.5%" towards its aggregate, and Appendix C of
the FTSE Nareit ground rules ranks "companies" to pick its top capping group.
A dual-line company left uncombined is two half-sized constituents, which can
sit below a cap the company breaches, and can fall outside a group the company
belongs in.

The engines take a company vector, so this is the caller's job to do first.
It lives in its own module rather than inside the engines because the line map
is reference data — it comes from the index provider, not from the weights —
and an engine that took one would be asking every caller with a single-line
universe to pass an empty mapping.
"""

from collections.abc import Mapping

from capengine._text import summarise_names
from capengine.errors import CappingInputError


def combine_lines(
    weights: Mapping[str, float], line_map: Mapping[str, str]
) -> dict[str, float]:
    """Sum ``weights``' share lines into company weights.

    ``line_map`` maps a line's key to the company key it belongs to.  A line
    with no entry keys itself, so a single-line company needs no entry: the
    map states which lines belong *together*, and a universe where nothing
    does is an empty map rather than an identity one.

    The result is in the order the companies' first lines appear in
    ``weights``, because ``_engine.rank_by_weight`` breaks ranking ties on
    that order (DECISIONS.md section 1) and a reordering here would quietly
    move which of two equally weighted companies counts as the larger.

    Raises:
        CappingInputError: ``weights`` is empty; ``line_map`` names a line the
            vector does not hold; or a line is mapped onto another line that
            is itself in the vector, which does not say whether the target is
            a company key or a line of some further company.
    """
    if not weights:
        raise CappingInputError("no constituents to combine")

    unknown = [line for line in line_map if line not in weights]
    if unknown:
        raise CappingInputError(
            "line map names line(s) that are not in the weight vector: "
            f"{summarise_names(sorted(unknown))}"
        )

    # A target that is itself a line of the vector is only unambiguous while
    # it has no map entry of its own; refusing it outright keeps the mapping a
    # flat line-to-company relation rather than a chain to be resolved.
    collisions = [
        f"{line} -> {company}"
        for line, company in line_map.items()
        if company != line and company in weights
    ]
    if collisions:
        raise CappingInputError(
            "line map points "
            f"{summarise_names(sorted(collisions))} at a company key that is "
            "also a line in the weight vector; map every line of the company, "
            "including that one, onto a key of its own"
        )

    combined: dict[str, float] = {}
    for line, weight in weights.items():
        company = line_map.get(line, line)
        combined[company] = combined.get(company, 0.0) + weight
    return combined
