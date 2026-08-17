"""Shared numeric constants, result types, and the named-scheme registry.

No engine logic lives here — this module is the single source of truth for
the numeric guards (``EPS``, ``MAX_ITERATIONS``), the type every engine
produces (``CapResult``), the type that states a scheme's *constraint*
(``CapScheme``), and the registry that maps a published index family's name
onto the engine and parameters that cap it.

The registry is the layer between an index name and the arithmetic.  A
caller who knows their index is capped "FTSE Nareit" should not also have
to know that Appendix C is 22.5/5/45/4.5 and lives in ``nareit.py``::

    from capengine.schemes import scheme

    result = scheme("NAREIT_CAPPED").cap(weights)

``scheme(key).constraint`` states what the published index must satisfy;
``scheme(key).cap`` is the procedure that gets it there.  The two are
separate on purpose — the constraint is the published law and the algorithm
is the provider's design (see ``docs/DECISIONS.md``).

**Why the registry is built lazily.** Every engine imports this module for
``EPS`` and ``CapResult``, so a module-level import of the engines here
would close a cycle.  ``registry()`` therefore imports them on first call
and caches the result; the arrows in the import graph still all point at
this module.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from types import MappingProxyType
from typing import Final

from capengine.errors import CappingInputError

EPS: Final = 1e-12
MAX_ITERATIONS: Final = 100


@dataclass(frozen=True)
class CapScheme:
    """The constraint a capped index is published against.

    Not the algorithm: this is the statement a finished index has to
    satisfy — "no company above ``individual_cap``, and companies above
    ``group_threshold`` no more than ``group_cap`` in aggregate" — and it
    is what ``invariants.py`` checks a result against.  How the weights get
    there is the engine's business, and the published rules leave much of
    it open.

    ``group_threshold``, ``group_cap``, and ``residual_cap`` are ``None``
    for schemes that have no group/aggregate stage (e.g. single-level
    capping).  ``residual_cap`` is a limit the scheme states for the
    companies *below* the threshold, which most schemes do not have.

    ``largest_company_cap`` is rule 4.3's ``x``: the looser level the
    largest company alone is allowed, where ``individual_cap`` is the ``y``
    every other company takes.  It is ``None`` for every scheme with one
    individual level, which is all of them but UCITS 30/18.
    """

    individual_cap: float
    group_threshold: float | None
    group_cap: float | None
    residual_cap: float | None
    largest_company_cap: float | None = None


@dataclass(frozen=True)
class CapResult:
    """The output of a capping engine run.

    ``factors`` are in whichever convention the engine's own rule
    publishes, and the two conventions in use here are not
    interchangeable.  Rules 4.3, 4.4 and 4.5 and Appendix C return the
    renormalised one ``invariants.factors_valid`` asserts — ``(0, 1]``,
    with ``1.0`` meaning the company's mass was not scaled down — subject to
    ``_engine.capping_factors``'s all-pinned fallback, which the rule 4.5
    ladder does reach: with no free company left to anchor on, the company
    held back least is put on exactly ``1.0`` even though it was reduced.
    Rule 4.2 returns E.12's ``final / original`` instead, which exceeds 1
    for every company its capping lifted, and MSCI 10/40 returns that same
    ratio for the same reason; rule 4.2's UCITS 30/18 variant is the
    exception to its own rule, because it is rule 4.3 and carries rule
    4.3's factors.  DECISIONS.md sections 13, 19 and 30.

    ``iterations`` counts whatever the engine's rule calls a step, so it
    is comparable within an engine and not across them: redistribution
    rounds for rules 4.3 and 4.4, and for Appendix C's stages 2 and 4;
    stage 1's rounds plus the ladder sub-stages that actually moved
    weight, for rule 4.5; step 1's rounds plus step 3's and step 4's E.3
    rounds where those run, for rule 4.2 — again except UCITS 30/18, which
    counts rule 4.3's rounds because it runs rule 4.3; and the number of
    pivot combinations explored for MSCI 10/40, which has no convergence
    loop to count rounds of.  Each engine's own docstring carries the
    detail.
    """

    weights: dict[str, float]
    factors: dict[str, float]
    iterations: int
    trace: list[str]


@dataclass(frozen=True)
class NamedScheme:
    """One published index family, and the way to cap it.

    ``cap`` takes a company weight vector and nothing else: everything the
    scheme fixes is already bound.  Combine share lines with
    ``lines.combine_lines`` first — every published rule is written about
    companies (guide rule 3.2.1).

    ``engine`` names the function ``cap`` calls, as a dotted path, so a
    trace or a report can say which procedure produced a result.
    ``reference`` is the document and clause the parameters come from.
    ``notes`` records what the bound call cannot carry, and is empty for
    every scheme where it carries everything.
    """

    key: str
    label: str
    engine: str
    reference: str
    constraint: CapScheme
    cap: Callable[[Mapping[str, float]], CapResult]
    notes: str = ""


@cache
def registry() -> Mapping[str, NamedScheme]:
    """Every named scheme this package implements, keyed by name.

    Read-only and cached, so the mapping can be shared and iterated
    without copying.  Use ``scheme(key)`` for a single lookup; this is for
    enumerating what exists.
    """
    from capengine import msci_10_40, nareit, regulatory, three_level
    from capengine.msci_10_40 import cap_msci_10_40
    from capengine.nareit import cap_nareit
    from capengine.regulatory import RegulatoryVariant, cap_regulatory
    from capengine.single_level import cap_single_level
    from capengine.three_level import cap_three_level

    def single(cap: float) -> Callable[[Mapping[str, float]], CapResult]:
        return lambda weights: cap_single_level(weights, cap)

    def rule_4_2(
        variant: RegulatoryVariant,
    ) -> Callable[[Mapping[str, float]], CapResult]:
        return lambda weights: cap_regulatory(weights, variant)

    def regulatory_scheme(key: str, label: str) -> NamedScheme:
        """One row of rule 4.2.1's table, as a named scheme.

        The 4.5% threshold is the same in every row — "All companies that
        have a weight greater than 4.5% in aggregate ..." — and is carried
        from the engine's own constant rather than retyped.  UCITS 30/18
        is the row with no aggregate bullet, so it carries no threshold and
        no aggregate cap, and its x allowance goes where rule 4.3 puts it.
        """
        variant = regulatory.VARIANTS[label]
        aggregate = variant.aggregate_cap
        return NamedScheme(
            key=key,
            label=f"FTSE Russell rule 4.2 {variant.label}",
            engine="capengine.regulatory.cap_regulatory",
            reference=f"Capping Methodology guide v5.2 rule 4.2.1, {label} row",
            constraint=CapScheme(
                individual_cap=variant.individual_cap,
                group_threshold=(
                    None if aggregate is None else regulatory.COMBINATION_THRESHOLD
                ),
                group_cap=aggregate,
                residual_cap=None,
                largest_company_cap=variant.largest_company_cap,
            ),
            cap=rule_4_2(variant),
        )

    schemes = [
        NamedScheme(
            key="SINGLE_10",
            label="FTSE Russell rule 4.4 single-level, 10%",
            engine="capengine.single_level.cap_single_level",
            reference="Capping Methodology guide v5.2 rule 4.4",
            constraint=CapScheme(
                individual_cap=0.10,
                group_threshold=None,
                group_cap=None,
                residual_cap=None,
            ),
            cap=single(0.10),
            notes=(
                "Rule 4.4 is one cap and the rule does not fix its value; "
                "10% is the level rule 4.5's stage 1 applies and the one "
                "the guide's own worked wording uses. Call "
                "capengine.single_level.cap_single_level for any other level."
            ),
        ),
        NamedScheme(
            key="FTSE_10_5_40",
            label="FTSE Russell rule 4.5 three-level, 10/5/40",
            engine="capengine.three_level.cap_three_level",
            reference=(
                "Capping Methodology guide v5.2 rule 4.5, published as rule "
                "4.7.4: 'No company is greater than 10%, and all companies "
                "that have a weight greater than 5% in aggregate are no more "
                "than 40% of the index'"
            ),
            constraint=CapScheme(
                individual_cap=three_level.INDIVIDUAL_CAP,
                group_threshold=three_level.AGGREGATE_THRESHOLD,
                group_cap=three_level.AGGREGATE_LIMIT,
                residual_cap=three_level.TAIL_LEVEL,
            ),
            cap=cap_three_level,
            notes=(
                "The ladder's levels are fixed by the rule, so there is "
                "nothing to parameterise. Do not re-cap the result: rule "
                "4.5's output meets both published constraints but is not "
                "in general a fixpoint of the procedure (DECISIONS.md §12)."
            ),
        ),
        regulatory_scheme("FTSE_UCITS", "UCITS"),
        regulatory_scheme("FTSE_UCITS_30_18", "UCITS 30/18"),
        regulatory_scheme("RIC", "RIC"),
        regulatory_scheme("RIC_22_5_45", "RIC 22.5/45"),
        regulatory_scheme("RIC_6_45", "RIC 6/45"),
        regulatory_scheme("RIC_10_45", "RIC 10/45"),
        regulatory_scheme("RIC_10_48", "RIC 10/48"),
        regulatory_scheme("40_ACT", "40 Act"),
        regulatory_scheme("40_ACT_15_22_5", "40 Act 15/22.5"),
        NamedScheme(
            key="NAREIT_CAPPED",
            label="FTSE Nareit US Real Estate Capped Index Series",
            engine="capengine.nareit.cap_nareit",
            reference=(
                "FTSE Nareit US Real Estate Capped Index Series ground rules "
                "v3.7 (August 2025), Appendix C"
            ),
            constraint=CapScheme(
                individual_cap=nareit.INDIVIDUAL_CAP,
                group_threshold=nareit.GROUP_ENTRY_THRESHOLD,
                group_cap=nareit.GROUP_AGGREGATE_CAP,
                residual_cap=nareit.RESIDUAL_CAP,
            ),
            cap=cap_nareit,
            notes=(
                "The bound call passes an empty reserve list, which is exact "
                "for every index in the series except FTSE Nareit All "
                "Mortgage: rule 5.9 maintains a reserve list only for that "
                "one, and which stocks were drawn from it at a given review "
                "is not derivable from a weight vector. A caller with one "
                "calls capengine.nareit.cap_nareit directly."
            ),
        ),
        NamedScheme(
            key="MSCI_10_40",
            label="MSCI 10/40 (9/36/4.5 buffered)",
            engine="capengine.msci_10_40.cap_msci_10_40",
            reference=(
                "MSCI 10/40 Indexes Methodology (August 2021), section 3.2 "
                "and Appendix I"
            ),
            constraint=CapScheme(
                individual_cap=msci_10_40.ICL,
                group_threshold=msci_10_40.CT,
                group_cap=msci_10_40.CCL,
                residual_cap=None,
            ),
            cap=cap_msci_10_40,
            notes=(
                "The buffered limits, which is what MSCI applies at 19 or "
                "more group entities. Section 3.4 cuts the buffer as the "
                "count falls to 18, 17 and 16; pass icl/ccl/ct to "
                "capengine.msci_10_40.cap_msci_10_40 for those."
            ),
        ),
    ]
    return MappingProxyType({entry.key: entry for entry in schemes})


def scheme(key: str) -> NamedScheme:
    """Look up one named scheme.

    Raises:
        CappingInputError: no scheme is registered under ``key``. The
            message lists the ones that are, because the failure mode is a
            typo or a near-miss on a family name.
    """
    known = registry()
    if key not in known:
        raise CappingInputError(
            f"no capping scheme named {key!r}; capengine knows "
            f"{', '.join(sorted(known))}"
        )
    return known[key]
