"""Tests for the named-scheme registry.

The registry is the layer between an index name and the arithmetic: a
caller who knows their index is "FTSE Nareit capped" should not also have
to know that Appendix C is 22.5/5/45/4.5 and lives in `nareit.py`.  Every
assertion here therefore restates the published parameters independently
of the registry rather than reading them back out of it — a registry that
agrees with itself proves nothing.

Two shapes of drift are what these tests exist to catch:

* the registry's declared constraint drifting from the engine's own
  published constants (each engine states its limits as module constants
  with the sentence they come from);
* the registry's bound call drifting from what the engine does when called
  directly with the documented parameters.
"""

import re
from collections.abc import Mapping
from pathlib import Path

import pytest

from capengine import msci_10_40, nareit, regulatory, three_level
from capengine.errors import CappingInputError
from capengine.msci_10_40 import cap_msci_10_40
from capengine.nareit import cap_nareit
from capengine.regulatory import VARIANTS, cap_regulatory
from capengine.schemes import CapResult, NamedScheme, registry, scheme
from capengine.single_level import cap_single_level
from capengine.three_level import cap_three_level
from capengine.two_level import cap_two_level

#: A 25-company vector, concentrated enough at the top that every scheme in
#: the registry has something to do and large enough for every engine's
#: feasibility floor (rule 4.2's 23-company branch, MSCI's 19 group
#: entities).  The tail is flat so the vector is easy to reason about.
CONCENTRATED: dict[str, float] = {
    "A": 0.24,
    "B": 0.16,
    "C": 0.11,
    "D": 0.08,
    "E": 0.06,
} | {f"N{index:02d}": 0.35 / 20 for index in range(20)}


def test_the_registry_carries_the_published_parameters_for_every_scheme() -> None:
    """The constraint each named index is published against, restated.

    Five numbers per scheme, in `CapScheme`'s order: the individual cap,
    the threshold above which companies count towards an aggregate, the
    aggregate cap, the residual cap applied to everything below the
    threshold, and the looser level rule 4.3 allows the largest company
    alone.  `None` means the published scheme states no such limit — rule
    4.4 is one cap and nothing else, neither rule 4.2 nor MSCI 10/40 caps
    its tail at a level of its own, and UCITS 30/18 is the only row of any
    of them with two individual levels.
    """
    assert {
        key: (
            entry.constraint.individual_cap,
            entry.constraint.group_threshold,
            entry.constraint.group_cap,
            entry.constraint.residual_cap,
            entry.constraint.largest_company_cap,
        )
        for key, entry in registry().items()
    } == {
        "SINGLE_10": (0.10, None, None, None, None),
        "FTSE_10_5_40": (0.10, 0.05, 0.40, 0.04, None),
        "FTSE_UCITS": (0.09, 0.045, 0.38, None, None),
        "FTSE_UCITS_30_18": (0.18, None, None, None, 0.30),
        "RIC": (0.20, 0.045, 0.48, None, None),
        "RIC_22_5_45": (0.225, 0.045, 0.45, None, None),
        "RIC_6_45": (0.06, 0.045, 0.45, None, None),
        "RIC_10_45": (0.10, 0.045, 0.45, None, None),
        "RIC_10_48": (0.10, 0.045, 0.48, None, None),
        "40_ACT": (0.225, 0.045, 0.225, None, None),
        "40_ACT_15_22_5": (0.15, 0.045, 0.225, None, None),
        "NAREIT_CAPPED": (0.225, 0.05, 0.45, 0.045, None),
        "MSCI_10_40": (0.09, 0.045, 0.36, None, None),
    }


def test_every_scheme_names_the_engine_that_runs_it() -> None:
    """The registry's job is the mapping, so the mapping is asserted."""
    assert {key: entry.engine for key, entry in registry().items()} == {
        "SINGLE_10": "capengine.single_level.cap_single_level",
        "FTSE_10_5_40": "capengine.three_level.cap_three_level",
        "FTSE_UCITS": "capengine.regulatory.cap_regulatory",
        "FTSE_UCITS_30_18": "capengine.regulatory.cap_regulatory",
        "RIC": "capengine.regulatory.cap_regulatory",
        "RIC_22_5_45": "capengine.regulatory.cap_regulatory",
        "RIC_6_45": "capengine.regulatory.cap_regulatory",
        "RIC_10_45": "capengine.regulatory.cap_regulatory",
        "RIC_10_48": "capengine.regulatory.cap_regulatory",
        "40_ACT": "capengine.regulatory.cap_regulatory",
        "40_ACT_15_22_5": "capengine.regulatory.cap_regulatory",
        "NAREIT_CAPPED": "capengine.nareit.cap_nareit",
        "MSCI_10_40": "capengine.msci_10_40.cap_msci_10_40",
    }


def test_the_declared_constraints_are_the_engines_own_constants() -> None:
    """The registry must not become a second source of the same numbers.

    Each engine states its limits as module constants carrying the sentence
    they were read from; the registry restates them for lookup.  Where the
    two name the same limit they are asserted equal here, so an engine that
    corrected a constant would take the registry with it.
    """
    ftse = registry()["FTSE_10_5_40"].constraint
    assert ftse.individual_cap == three_level.INDIVIDUAL_CAP
    assert ftse.group_threshold == three_level.AGGREGATE_THRESHOLD
    assert ftse.group_cap == three_level.AGGREGATE_LIMIT
    assert ftse.residual_cap == three_level.TAIL_LEVEL

    reit = registry()["NAREIT_CAPPED"].constraint
    assert reit.individual_cap == nareit.INDIVIDUAL_CAP
    assert reit.group_threshold == nareit.GROUP_ENTRY_THRESHOLD
    assert reit.group_cap == nareit.GROUP_AGGREGATE_CAP
    assert reit.residual_cap == nareit.RESIDUAL_CAP

    msci = registry()["MSCI_10_40"].constraint
    assert msci.individual_cap == msci_10_40.ICL
    assert msci.group_threshold == msci_10_40.CT
    assert msci.group_cap == msci_10_40.CCL

    for key, variant in (
        ("FTSE_UCITS", regulatory.UCITS),
        ("RIC", regulatory.RIC),
        ("40_ACT", regulatory.ACT_40),
    ):
        declared = registry()[key].constraint
        assert declared.individual_cap == variant.individual_cap
        assert declared.group_cap == variant.aggregate_cap
        assert declared.group_threshold == regulatory.COMBINATION_THRESHOLD


def same(left: CapResult, right: CapResult) -> bool:
    """Two runs agree on everything a caller can see."""
    return (
        left.weights == right.weights
        and left.factors == right.factors
        and left.iterations == right.iterations
        and left.trace == right.trace
    )


def test_the_bound_call_is_the_engine_call() -> None:
    """Each scheme's `cap` is its engine at the documented parameters.

    Written out per scheme rather than looped, because the parameters are
    the thing under test: a loop that re-read them from the registry would
    pass however wrong they were.
    """
    weights = CONCENTRATED

    assert same(scheme("SINGLE_10").cap(weights), cap_single_level(weights, 0.10))
    assert same(scheme("FTSE_10_5_40").cap(weights), cap_three_level(weights))
    assert same(
        scheme("FTSE_UCITS_30_18").cap(weights), cap_two_level(weights, 0.30, 0.18)
    )
    assert same(scheme("NAREIT_CAPPED").cap(weights), cap_nareit(weights))
    assert same(scheme("MSCI_10_40").cap(weights), cap_msci_10_40(weights))
    for key, label in (
        ("FTSE_UCITS", "UCITS"),
        ("RIC", "RIC"),
        ("RIC_22_5_45", "RIC 22.5/45"),
        ("RIC_6_45", "RIC 6/45"),
        ("RIC_10_45", "RIC 10/45"),
        ("RIC_10_48", "RIC 10/48"),
        ("40_ACT", "40 Act"),
        ("40_ACT_15_22_5", "40 Act 15/22.5"),
    ):
        assert same(
            scheme(key).cap(weights), cap_regulatory(weights, VARIANTS[label])
        ), key


def test_the_nareit_scheme_caps_without_a_reserve_list() -> None:
    """The one engine argument the registry cannot carry, stated as such.

    `cap_nareit` takes the stocks drawn from the reserve list at this
    review, which is not derivable from a weight vector and is not a
    property of the scheme.  The bound call passes none, which is exact for
    every index in the series except FTSE Nareit All Mortgage; a caller
    with a reserve list calls the engine directly.
    """
    entry = scheme("NAREIT_CAPPED")
    assert "reserve list" in entry.notes
    assert same(entry.cap(CONCENTRATED), cap_nareit(CONCENTRATED, frozenset()))


@pytest.mark.parametrize("key", sorted(registry()))
def test_every_scheme_returns_a_distribution_its_factors_rebuild(key: str) -> None:
    """One run of every named scheme, checked for the two things all share.

    Not the caps: rule 4.2 and Appendix C can both publish a documented
    breach (DECISIONS.md §25 and §28), and asserting compliance here would
    be asserting the engines' own tested behaviour a second time.  What
    every scheme owes its caller unconditionally is a distribution over the
    same names, and factors that rebuild it.
    """
    result = scheme(key).cap(CONCENTRATED)

    assert set(result.weights) == set(CONCENTRATED)
    assert sum(result.weights.values()) == pytest.approx(1.0, abs=1e-9)
    rebuilt = {
        name: result.factors[name] * mass for name, mass in CONCENTRATED.items()
    }
    total = sum(rebuilt.values())
    for name, weight in result.weights.items():
        assert rebuilt[name] / total == pytest.approx(weight, abs=1e-9)


def test_every_scheme_cites_the_document_it_comes_from() -> None:
    """A scheme nobody can trace to a published sentence is a magic number."""
    for key, entry in registry().items():
        assert entry.reference.strip(), key
        assert any(
            token in entry.reference
            for token in ("rule 4.", "Appendix C", "MSCI 10/40")
        ), (key, entry.reference)


def test_looking_up_an_unknown_scheme_lists_the_known_ones() -> None:
    """The failure mode is a typo, so the message has to be a menu."""
    with pytest.raises(CappingInputError, match="FTSE_UCITS") as caught:
        scheme("UCITS")
    assert "UCITS" in str(caught.value)


def test_the_registry_cannot_be_edited_by_a_caller() -> None:
    """It is shared and cached, so handing out a mutable dict would leak."""
    with pytest.raises(TypeError):
        registry()["SINGLE_10"] = registry()["RIC"]  # type: ignore[index]


def test_the_registry_covers_every_engine_in_the_package() -> None:
    """A sixth engine added without a scheme name would be unreachable here.

    The public entry points are discovered from the source rather than
    listed, so the assertion is about the package as it stands and not
    about a list somebody has to remember to extend.  Two are expected to
    be absent, and both for a stated reason.
    """
    named = {entry.engine for entry in registry().values()}
    source = Path(__file__).resolve().parent.parent / "src" / "capengine"
    public = {
        f"capengine.{path.stem}.{name}"
        for path in source.glob("*.py")
        if not path.stem.startswith("_")
        for name in re.findall(
            r"^def (cap_\w+)", path.read_text(encoding="utf-8"), re.MULTILINE
        )
    }

    assert named <= public
    assert public - named == {
        # Rule 4.2.1 states UCITS 30/18 as a rule 4.3 scheme, so the
        # registry reaches `cap_two_level` the way the guide does — through
        # `cap_regulatory`'s own delegation, pinned above.
        "capengine.two_level.cap_two_level",
        # One iteration of Appendix II, not the procedure: it exists to
        # reproduce the worked example and takes pivots a caller has no way
        # to choose (DECISIONS.md §14).
        "capengine.msci_10_40.cap_at_pivots",
    }


def test_the_entry_type_is_frozen() -> None:
    """Entries are shared across callers; nothing may rebind one in place."""
    entry = scheme("RIC")
    assert isinstance(entry, NamedScheme)
    with pytest.raises(AttributeError):
        entry.label = "something else"  # type: ignore[misc]


def test_a_scheme_runs_on_a_mapping_it_does_not_own() -> None:
    """`Mapping`, not `dict`: the engines take one and the registry must too."""
    weights: Mapping[str, float] = CONCENTRATED
    assert scheme("SINGLE_10").cap(weights).weights["A"] == pytest.approx(0.10)
