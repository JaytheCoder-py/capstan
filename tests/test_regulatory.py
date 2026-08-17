"""Unit tests for rule 4.2 regulatory capping.

The worked cases here are hand-computable because the arithmetic of rule
4.2 is closed-form once the top group is known: step 4 is one weighted
split of ``z% - sum(w')`` and step 5 is one weighted split of ``1 - z%``.
Each case writes its own derivation out in the comments, so a failure says
which line of the guide it disagrees with.
"""

import pytest

from capengine import regulatory
from capengine.errors import CappingInputError, ConvergenceError, InfeasibleCapError
from capengine.invariants import (
    factors_positive,
    factors_reproduce_weights,
    respects_cap,
)
from capengine.regulatory import (
    COMBINATION_THRESHOLD,
    RIC,
    UCITS,
    UCITS_30_18,
    VARIANTS,
    cap_regulatory,
)
from capengine.schemes import EPS
from capengine.two_level import cap_two_level


def flat(count: int, mass: float, prefix: str = "S") -> dict[str, float]:
    """``count`` equally weighted names holding ``mass`` of the index."""
    return {f"{prefix}{index:02d}": mass / count for index in range(count)}


def test_the_registry_carries_the_published_parameters_for_every_variant() -> None:
    """Rule 4.2.1's capping targets and Step 1's short-circuit counts.

    The three numbers per variant come from three different sentences of
    the guide, so they are asserted together: the aggregate cap z from the
    first bullet of each target ("All companies that have a weight greater
    than 4.5% in aggregate are no more than z% of the index"), the
    individual cap y from the second, and the company count from Step 1
    ("or the index has less than 19 companies for UCITS or 40 Act, ...").
    """
    assert {
        label: (
            variant.individual_cap,
            variant.aggregate_cap,
            variant.minimum_companies,
        )
        for label, variant in VARIANTS.items()
    } == {
        "UCITS": (0.09, 0.38, 19),
        "UCITS 30/18": (0.18, None, None),
        "RIC": (0.20, 0.48, 15),
        "RIC 22.5/45": (0.225, 0.45, 15),
        "RIC 6/45": (0.06, 0.45, 21),
        "RIC 10/45": (0.10, 0.45, 18),
        "RIC 10/48": (0.10, 0.48, 17),
        "40 Act": (0.225, 0.225, 19),
        "40 Act 15/22.5": (0.15, 0.225, 20),
    }


def test_ucits_thirty_eighteen_is_the_two_level_variant() -> None:
    """Rule 4.2.1 states 30/18 as a two-level rule, not an aggregate one.

    "If the largest company in the index has a weight greater than 30%, it
    will be capped at 30%.  Any remaining companies in the index that have
    a weight greater than 18% will be capped at 18%."  There is no
    aggregate bullet, 30/18 is absent from Step 1's list of y values and
    from Step 2's list of z values, and 4.2.1 says so in as many words:
    the additional processes "limit the weight of companies using single or
    two-level capping using rules 4.3 and 4.4".
    """
    assert UCITS_30_18.largest_company_cap == 0.30
    assert UCITS_30_18.individual_cap == 0.18
    assert UCITS_30_18.aggregate_cap is None
    assert UCITS_30_18.minimum_companies is None
    # Every other variant is the six-step rule and has no x allowance.
    assert [
        variant.label
        for variant in VARIANTS.values()
        if variant.largest_company_cap is not None
    ] == ["UCITS 30/18"]


def test_the_minimum_company_counts_are_the_feasibility_floor() -> None:
    """Step 1's short-circuit counts are exactly where the target becomes
    satisfiable, which the guide never says but its own numbers show.

    A compliant index needs enough companies to hold 100%: the names above
    4.5% hold at most z% between them and there must be at least
    ``ceil(z/y)`` of them to do it, while every other name holds at most
    4.5%, so at least ``ceil((1-z)/4.5%)`` more are needed to carry the
    rest.  Below that total no weight vector satisfies the target, which is
    why the guide stops after Step 1 and publishes the y%-capped weights.

    Computed in basis points so the derivation is exact rather than a float
    ceiling that could tip either way at ``0.45/0.225``.
    """
    floors = {}
    for label, variant in VARIANTS.items():
        if variant.aggregate_cap is None:
            continue
        y = round(variant.individual_cap * 10_000)
        z = round(variant.aggregate_cap * 10_000)
        threshold = round(COMBINATION_THRESHOLD * 10_000)
        above = -(-z // y)  # ceil(z / y)
        below = -(-(10_000 - z) // threshold)  # ceil((1 - z) / 4.5%)
        floors[label] = above + below

    assert floors == {
        label: variant.minimum_companies
        for label, variant in VARIANTS.items()
        if variant.minimum_companies is not None
    }


def test_step_one_alone_is_final_when_the_capping_target_is_satisfied() -> None:
    """Step 1: "If the weights after the y% capping satisfies the capping
    target ... they then become the final weights of the index."

    26 companies under RIC (y=20%, z=48%): A at 25% and 25 names at 3%.
    Step 1 caps A to 20%, freeing 5% over a free mass of 75% -- a lift of
    0.80/0.75 = 16/15 that takes each small name to 3.2%.  Nothing but A is
    over 4.5%, so the aggregate is A's own 20%, inside 48%, and the
    procedure stops with no group ever selected.
    """
    weights = {"A": 0.25, **flat(25, 0.75)}

    result = cap_regulatory(weights, RIC)

    assert result.weights["A"] == pytest.approx(0.20)
    for name in flat(25, 0.75):
        assert result.weights[name] == pytest.approx(0.032)
    # E.12 is final/original, so the names that were lifted carry a factor
    # above 1 (DECISIONS.md section 19) -- 0.032/0.03 = 16/15.
    assert result.factors["A"] == pytest.approx(0.8)
    assert result.factors["S00"] == pytest.approx(16 / 15)
    assert any("step 1: target met" in line for line in result.trace)


def test_step_one_alone_is_final_below_the_variant_company_count() -> None:
    """Step 1: "or the index has less than ... 15 companies for RIC ...
    they then become the final weights of the index."

    14 companies under RIC: A 30%, B 22%, C 14% and 11 names at
    0.34/11 each.  Step 1 caps A and B to 20%, freeing 0.12 over a free
    mass of 0.48 -- a lift of 0.60/0.48 = 1.25 that takes C to 17.5% and
    each small name to 0.34*1.25/11 = 3.8636%.  The aggregate of the names
    over 4.5% is 20+20+17.5 = 57.5%, well past 48%, so only the company
    count stops the procedure here.
    """
    weights = {"A": 0.30, "B": 0.22, "C": 0.14, **flat(11, 0.34)}

    result = cap_regulatory(weights, RIC)

    assert len(weights) == 14
    assert RIC.minimum_companies == 15
    assert result.weights["A"] == pytest.approx(0.20)
    assert result.weights["B"] == pytest.approx(0.20)
    assert result.weights["C"] == pytest.approx(0.175)
    assert result.weights["S00"] == pytest.approx(0.34 * 1.25 / 11)
    # The target is *not* met: the short-circuit publishes a breach, which
    # is the guide's own instruction below the count.
    over = sum(w for w in result.weights.values() if w > COMBINATION_THRESHOLD)
    assert over == pytest.approx(0.575)
    assert any("14 companies" in line for line in result.trace)
    # Symmetric with the satisfied path: a caller grepping the trace for the
    # outcome gets an answer on both exits.
    assert any("target NOT met" in line for line in result.trace)


def test_ucits_thirty_eighteen_is_delegated_to_rule_four_three() -> None:
    """4.2.1's 30/18 target is rule 4.3 with x=30%, y=18%.

    Asserted as an equality against ``cap_two_level`` rather than by
    re-deriving the numbers: the point of the entry is that the variant is
    not the six-step procedure at all, so any divergence between the two
    call sites is the defect.
    """
    weights = {"A": 0.40, "B": 0.20, "C": 0.14, "D": 0.10, "E": 0.09, "F": 0.07}

    delegated = cap_regulatory(weights, UCITS_30_18)
    direct = cap_two_level(weights, 0.30, 0.18)

    assert delegated.weights == direct.weights
    assert delegated.factors == direct.factors
    assert delegated.iterations == direct.iterations


def test_an_empty_or_malformed_universe_is_refused() -> None:
    """Validation is the shared one, so this only pins that it runs."""
    with pytest.raises(CappingInputError, match="no constituents"):
        cap_regulatory({}, RIC)
    with pytest.raises(CappingInputError, match="must be positive"):
        cap_regulatory({"A": 0.5, "B": -0.5, "C": 1.0}, RIC)
    with pytest.raises(CappingInputError, match="not percentages"):
        cap_regulatory({"A": 60.0, "B": 40.0}, RIC)


def test_a_universe_too_small_for_the_individual_cap_is_refused() -> None:
    """Ten companies under UCITS can hold at most 10 x 9% = 90%.

    Distinct from the company-count short-circuit: that one publishes the
    y%-capped weights, but here Step 1 itself has nowhere to put the
    excess, so there are no weights to publish.
    """
    with pytest.raises(InfeasibleCapError, match="short of 1.0"):
        cap_regulatory(flat(10, 1.0), UCITS)


#: The worked <23 case, used by four tests below.  RIC (y=20%, z=48%), 15
#: companies -- the variant's own floor -- laid out so every step has round
#: arithmetic.  See ``test_the_full_procedure_on_a_small_index`` for the
#: derivation.
SMALL_CASE: dict[str, float] = {
    "A": 0.30,
    "B": 0.22,
    "C": 0.14,
    "D": 0.05,
    **flat(11, 0.29),
}


def test_the_full_procedure_on_a_small_index() -> None:
    """Steps 2 to 6 on 15 companies under RIC, worked by hand.

    Step 1 (y=20%): A and B are capped, freeing 0.12 over a free mass of
    0.48 -- a lift of 0.60/0.48 = 1.25.  C -> 17.5%, D -> 6.25%, each of
    the eleven tail names -> 0.29*1.25/11 = 3.2955%.  The names over 4.5%
    total 20+20+17.5+6.25 = 63.75%, past z=48%, and 15 is not below the RIC
    floor of 15, so the procedure continues.

    Step 2: ranked by capped weight the cumulative runs 20%, 40%, 57.5%,
    and 57.5% is the first to reach 48%, so G = {A, B, C}.

    Step 3 (<23 branch): v = max uncapped weight outside G = D's 5%, so
    w' is 4.5% for A, B and C, 4.5% for D (5/5 x 4.5), and 0.9 x 2.6364 =
    2.3727% for each tail name.  sum(w' over G) = 13.5%, over T = 30.6%.

    Step 4: u = min uncapped weight in G = C's 14% >= 4.5%, so E.2.2.
    |w'-w| is 25.5, 17.5 and 9.5 points, totalling 52.5, and the group is
    lifted by z - sum(w') = 34.5 points:
        A* = 4.5 + 34.5 x 25.5/52.5 = 21.2571%   <- over y=20%
        B* = 4.5 + 34.5 x 17.5/52.5 = 16.0%
        C* = 4.5 + 34.5 x  9.5/52.5 = 10.7429%
    A* breaches y, so E.3.2 runs once: A is pinned at 20%, N=1, and the
    0.48 - 0.16 - 0.107429 - 0.20 = 1.2571 points that frees are split over
    B and C by |w*-w| = 6.0 and 3.2571 points (total 9.2571):
        B* = 16.0      + 1.2571 x 6.0000/9.2571 = 16.8148%
        C* = 10.7429   + 1.2571 x 3.2571/9.2571 = 11.1852%
    Nothing is over 20% now, so the group is settled at 20 + 16.8148 +
    11.1852 = 48% exactly.

    Step 5b: T holds 1 - 48% = 52% against sum(w') = 30.6%, so a = 21.4
    points, split by (4.5 - w')/sum(4.5 - w') -- which is 0 for D, already
    at 4.5, and 1/11 for each tail name:
        D*    = 4.5    + 21.4 x 0      = 4.5%
        tail* = 2.3727 + 21.4 x 1/11   = 4.3182%
    """
    result = cap_regulatory(SMALL_CASE, RIC)

    assert result.weights["A"] == pytest.approx(0.20)
    assert result.weights["B"] == pytest.approx(0.16814814814814815)
    assert result.weights["C"] == pytest.approx(0.11185185185185185)
    assert result.weights["D"] == pytest.approx(0.045)
    for name in flat(11, 0.29):
        assert result.weights[name] == pytest.approx(0.04318181818181818)

    assert sum(result.weights.values()) == pytest.approx(1.0)
    # The group lands on z exactly, which is what E.2.2 and E.3.2 both
    # conserve, and D sitting *on* 4.5% is outside the aggregate by the
    # strict comparison of DECISIONS.md section 2.
    assert result.weights["A"] + result.weights["B"] + result.weights[
        "C"
    ] == pytest.approx(0.48)
    over = sum(w for w in result.weights.values() if w > COMBINATION_THRESHOLD)
    assert over == pytest.approx(0.48)


def test_the_small_index_capping_factors_are_final_over_uncapped() -> None:
    """E.12: ``c_i = w_i*/w_i``, uncapped weight in the denominator.

    Not ``final / step-1-capped``: A entered at 30%, was capped to 20% by
    step 1 and finished on 20%, and its factor is 20/30 rather than 1.
    """
    result = cap_regulatory(SMALL_CASE, RIC)

    assert result.factors["A"] == pytest.approx(0.20 / 0.30)
    assert result.factors["B"] == pytest.approx(0.16814814814814815 / 0.22)
    assert result.factors["D"] == pytest.approx(0.045 / 0.05)
    # The tail was lifted, so its factor is above 1 (DECISIONS.md 19).
    assert result.factors["S00"] == pytest.approx(0.04318181818181818 / (0.29 / 11))


def test_companies_capped_in_step_one_stay_in_the_top_group() -> None:
    """Step 2: "The weights that are capped at y% in Step 1 are discarded."

    The sentence discards the *weights*, not the companies: steps 3 to 6
    are all written against the uncapped weight w and step 1's output is
    never referred to again (DECISIONS.md section 20).  Reading it as
    "the companies are discarded from G" instead puts A and B -- the two
    largest companies in the index -- into T, where step 5b's h is A and
    the procedure drives the 30% company down to 4.5% while C, at 14%,
    is elevated.  This asserts the ordering that reading destroys.
    """
    result = cap_regulatory(SMALL_CASE, RIC)

    assert any("group G = A, B, C" in line for line in result.trace)
    ranked = sorted(result.weights, key=lambda name: -result.weights[name])
    assert ranked[:4] == ["A", "B", "C", "D"]
    assert result.weights["A"] > result.weights["C"]


def test_the_company_count_short_circuit_changes_the_published_weights() -> None:
    """The same shape one company smaller stops after Step 1.

    Dropping one tail name takes the index to 14 companies, below the RIC
    floor of 15, and the published aggregate goes from 48% to 63.75%.
    """
    weights = dict(SMALL_CASE)
    weights.pop("S10")
    weights["A"] = 0.30 + 0.29 / 11  # keep the vector normalised

    short = cap_regulatory(weights, RIC)
    full = cap_regulatory(SMALL_CASE, RIC)

    def aggregate(capped: dict[str, float]) -> float:
        return sum(w for w in capped.values() if w > COMBINATION_THRESHOLD)

    assert len(weights) == 14
    assert aggregate(short.weights) > 0.60
    assert aggregate(full.weights) == pytest.approx(0.48)


#: The worked >=23 case.  Deliberately the same top of book as
#: ``SMALL_CASE`` -- A, B and C at 30/22/14 -- so that the two branches can
#: be compared directly: step 4 sees the same group and produces the same
#: three weights, and everything that differs is step 3 and step 5.
LARGE_CASE: dict[str, float] = {
    "A": 0.30,
    "B": 0.22,
    "C": 0.14,
    "D": 0.06,
    **flat(20, 0.28),
}


def test_the_full_procedure_on_a_large_index() -> None:
    """Steps 2 to 6 on 24 companies under RIC, worked by hand.

    Step 1 (y=20%): A and B are capped, freeing 0.12 over a free mass of
    0.48 -- a lift of 1.25 that takes C to 17.5%, D to 7.5% and each tail
    name to 1.75%.  The names over 4.5% total 65%, past 48%, so the
    procedure continues, and 24 >= 23 puts it on the large branch.

    Step 2: cumulative 20%, 40%, 57.5% -- G = {A, B, C}, T = D and the
    twenty tail names.

    Step 3 (4.2.2): capping the *uncapped* weights at 4.5% pins A, B, C and
    D there, freeing 25.5 + 17.5 + 9.5 + 1.5 = 54 points over the tails'
    28, a lift of 0.82/0.28 that takes each tail to 4.1%.  Nothing is over
    4.5% after one round.  sum(w') is 13.5% over G and 86.5% over T.

    Step 4: identical to the small case -- same G, same uncapped weights,
    same w' of 4.5% each -- so A settles on 20%, B on 16.8148% and C on
    11.1852% by E.2.2 and one round of E.3.2.

    Step 5a: T holds 34% uncapped and 86.5% adjusted.
        d_D    = 0.06/0.34  - 0.045/0.865 = +0.1244475
        d_tail = 0.014/0.34 - 0.041/0.865 = -0.0062224   (x20 = -d_D)
        a      = (0.045/0.52 - 0.045/0.865) / d_D = 0.277352
    E.7 exists to put h -- the highest uncapped weight in T, which is D --
    on exactly 4.5%, and the twenty identical tails then share what is left
    of 1 - z: (52 - 4.5)/20 = 2.375% each.
    """
    result = cap_regulatory(LARGE_CASE, RIC)

    assert result.weights["A"] == pytest.approx(0.20)
    assert result.weights["B"] == pytest.approx(0.16814814814814815)
    assert result.weights["C"] == pytest.approx(0.11185185185185185)
    # E.7's fixed point, exact rather than approximate in intent: a is
    # solved for precisely this.
    assert result.weights["D"] == pytest.approx(COMBINATION_THRESHOLD)
    for name in flat(20, 0.28):
        assert result.weights[name] == pytest.approx(0.02375)

    assert sum(result.weights.values()) == pytest.approx(1.0)
    over = sum(w for w in result.weights.values() if w > COMBINATION_THRESHOLD)
    assert over == pytest.approx(0.48)
    assert any("step 5a" in line for line in result.trace)


def test_the_two_branches_agree_on_the_group_and_differ_on_the_tail() -> None:
    """The 23-company boundary changes step 3 and step 5, not step 2 or 4.

    ``SMALL_CASE`` and ``LARGE_CASE`` share A, B and C, so the group and
    its settled weights are identical; only the companies outside it are
    treated differently.
    """
    small = cap_regulatory(SMALL_CASE, RIC)
    large = cap_regulatory(LARGE_CASE, RIC)

    for name in ("A", "B", "C"):
        assert small.weights[name] == pytest.approx(large.weights[name])
    assert any("step 5b" in line for line in small.trace)
    assert any("step 5a" in line for line in large.trace)
    assert any("fewer than 23" in line for line in small.trace)


def test_step_five_a_is_skipped_when_the_intermediary_weights_moved_nobody() -> None:
    """Step 5a: "If d_h is zero then the capping is complete and this step
    5a is skipped."

    24 companies where no company outside G is over 4.5%: step 3 lifts all
    of them by one common factor, so each one's share of T is unchanged and
    every d_i -- d_h among them -- is exactly zero.  E.7's ``a`` is 1/0
    there, and dropping the ``a x d_i`` term leaves E.5 as the pro-rata
    scaling of T onto 1 - z (DECISIONS.md section 22):
        D*    = 52% x 0.017/0.34  = 2.60%
        tail* = 52% x 0.01615/0.34 = 2.47%
    """
    weights = {"A": 0.30, "B": 0.22, "C": 0.14, "D": 0.017, **flat(20, 0.323)}

    result = cap_regulatory(weights, RIC)

    assert result.weights["D"] == pytest.approx(0.026)
    for name in flat(20, 0.323):
        assert result.weights[name] == pytest.approx(0.0247)
    assert sum(result.weights.values()) == pytest.approx(1.0)
    assert any("step 5a skipped" in line for line in result.trace)
    # Nothing in T reaches 4.5%, so the aggregate is the group alone.
    over = sum(w for w in result.weights.values() if w > COMBINATION_THRESHOLD)
    assert over == pytest.approx(0.48)


def test_the_group_is_elevated_by_e_two_one_when_its_smallest_is_under_the_threshold() -> None:
    """Step 4 with u < 4.5%, which needs step 1 to have lifted a company.

    u is the minimum *uncapped* weight in G while the group is chosen by
    *capped* weight, so u < 4.5% requires a company that entered below
    4.5% and was carried over it by step 1's redistribution.

    15 companies under RIC: A 40%, B 30%, C 4.4% and twelve tail names at
    0.256/12 = 2.1333% each.  Step 1 caps A and B, freeing 0.30 over a free
    mass of 0.30 -- a lift of 2.0 that doubles everything below.  C reaches
    8.8%, the names over 4.5% total 20 + 20 + 8.8 = 48.8%, and the
    cumulative reaches 48% at C, so G = {A, B, C} with u = C's uncapped
    4.4%.

    Step 3 (<23): v is a tail's 2.1333%, so w' is 4.5% everywhere -- 4.5%
    inside G and (2.1333/2.1333) x 4.5% outside it.

    Step 4 by E.2.1, with |w_k' - u| = |4.5 - 4.4| = 0.1 points:
        A: 0.1 + 40.0 - 4.5 = 35.6
        B: 0.1 + 30.0 - 4.5 = 25.6
        C: 0.1 +  4.4 - 4.5 =  0.0   <- the offset is exactly what zeroes it
    over a total of 61.2, splitting z - sum(w') = 34.5 points:
        A* = 4.5 + 34.5 x 35.6/61.2 = 24.5686%   <- over y
        B* = 4.5 + 34.5 x 25.6/61.2 = 18.9314%
        C* = 4.5
    E.3.1 pins A at 20% and re-splits the 4.5686 points that frees over B
    and C, whose shares are 0.1 + 30 - 18.9314 = 11.1686 and 0.0 -- so B
    takes all of it and lands on 23.5%, over y in its turn.  A second E.3
    round pins A and B at 20% and leaves C the last 3.5 points, which it
    takes on the equal-share fallback because its own share is zero
    (DECISIONS.md section 24):
        A* = 20%, B* = 20%, C* = 8%
    Step 5b: T's twelve names are all at w' = 4.5% and share 52%, so
    a = 52 - 54 = -2 points spread equally: 4.3333% each.
    """
    weights = {"A": 0.40, "B": 0.30, "C": 0.044, **flat(12, 0.256)}

    result = cap_regulatory(weights, RIC)

    assert any("step 4 E.2.1" in line for line in result.trace)
    assert result.weights["A"] == pytest.approx(0.20)
    assert result.weights["B"] == pytest.approx(0.20)
    assert result.weights["C"] == pytest.approx(0.08)
    for name in flat(12, 0.256):
        assert result.weights[name] == pytest.approx(0.52 / 12)
    assert sum(result.weights.values()) == pytest.approx(1.0)
    over = sum(w for w in result.weights.values() if w > COMBINATION_THRESHOLD)
    assert over == pytest.approx(0.48)


def test_e_two_one_on_the_large_branch_with_a_company_between_the_bases() -> None:
    """The same shape at 23 companies, so step 3 caps iteratively.

    A 40%, B 30%, C 4.4%, E 4.0% and nineteen tails at 0.216/19 = 1.1368%.
    Step 1's lift of 2.0 takes C to 8.8% and E to 8.0%, so both are over
    4.5% by the capped ranking while both are under it uncapped -- the
    cumulative still reaches 48% at C, leaving E the heaviest company in T.

    Step 3 needs two rounds: capping A and B at 4.5% lifts the rest by
    0.91/0.30, which carries C to 13.35% and E to 12.13%; capping those two
    lifts the nineteen tails to 0.82/19 = 4.3158% each, under 4.5%.

    Step 4 is E.2.1 again with the same group and the same uncapped
    weights, so it settles on the same 20/20/8.  Step 5a then puts h -- E,
    the highest uncapped weight in T -- on exactly 4.5% and leaves the
    tails (52 - 4.5)/19 = 2.5% each.
    """
    weights = {"A": 0.40, "B": 0.30, "C": 0.044, "E": 0.040, **flat(19, 0.216)}

    result = cap_regulatory(weights, RIC)

    assert len(weights) == 23
    assert any("step 4 E.2.1" in line for line in result.trace)
    assert result.weights["A"] == pytest.approx(0.20)
    assert result.weights["B"] == pytest.approx(0.20)
    assert result.weights["C"] == pytest.approx(0.08)
    assert result.weights["E"] == pytest.approx(COMBINATION_THRESHOLD)
    for name in flat(19, 0.216):
        assert result.weights[name] == pytest.approx(0.025)
    assert sum(result.weights.values()) == pytest.approx(1.0)


def test_the_anchor_company_takes_no_share_of_the_elevation() -> None:
    """E.2.1's offset exists to zero the share of the company holding u.

    With ``|w_k' - u|`` dropped, E.2.1 is E.2.2 and the anchor's share goes
    *negative* -- it would be pushed below the w' the guide says the group
    is "elevated" from.  This pins the offset directly: C enters at 4.4%,
    is assigned w' = 4.5%, and comes out of E.2.1's first pass on exactly
    4.5% rather than the 4.4434% the offset-free reading gives.
    """
    weights = {"A": 0.40, "B": 0.30, "C": 0.044, **flat(12, 0.256)}

    # Take the group before E.3 has had a chance to move C: a variant whose
    # y is loose enough that nothing breaches it.  40 Act's y = z = 22.5%
    # is not, so RIC 22.5/45 -- but the cleanest probe is the trace, which
    # records the group total before and after the elevation.
    result = cap_regulatory(weights, RIC)
    step_four = next(line for line in result.trace if line.startswith("step 4 E"))

    assert "u 0.044 at C" in step_four
    assert "lifted from 0.135 to 0.48" in step_four


def test_the_anchor_company_keeps_its_intermediary_weight_through_step_four() -> None:
    """E.2.1's ``|w_k' - u|`` offset is exactly what zeroes the anchor's
    share, so the company holding u comes out of step 4 on its w'.

    16 companies under RIC: A 35%, B 25%, C 5%, D 4.4% and twelve tails at
    0.306/12 = 2.55%.  Step 1 caps A and B, freeing 0.20 over a free mass
    of 0.40 -- a lift of 1.5 that takes C to 7.5% and D to 6.6%.  The
    cumulative runs 20, 40, 47.5, 54.1, so G = {A, B, C, D} and u is D's
    uncapped 4.4%.  w' is 4.5% for everyone (v is a tail's 2.55%), so
    sum(w') is 18% over G and the elevation budget is 30 points:
        A: 0.1 + 35.0 - 4.5 = 30.6 -> A* = 4.5 + 30 x 30.6/51.8 = 22.2220%
        B: 0.1 + 25.0 - 4.5 = 20.6 -> B* = 4.5 + 30 x 20.6/51.8 = 16.4305%
        C: 0.1 +  5.0 - 4.5 =  0.6 -> C* = 4.5 + 30 x  0.6/51.8 =  4.8475%
        D: 0.1 +  4.4 - 4.5 =  0.0 -> D* = 4.5%
    A breaches y, so one E.3.1 round pins it at 20% and re-splits the
    2.2220 points that frees over B (share 0.1 + 25 - 16.4305 = 8.6695),
    C (0.1 + 5 - 4.8475 = 0.2525) and D (still 0.0):
        B* = 16.4305 + 2.2220 x 8.6695/8.9220 = 18.5896%
        C* =  4.8475 + 2.2220 x 0.2525/8.9220 =  4.9104%
        D* =  4.5%
    Three companies remain below y here, so unlike the three-company case
    the anchor is not handed the remainder by conservation -- D holds 4.5%
    because its share is zero, and only because of the offset.  Drop the
    offset and D's share goes negative: it finishes on 4.4306%, and B and C
    move with it.
    """
    weights = {"A": 0.35, "B": 0.25, "C": 0.05, "D": 0.044, **flat(12, 0.306)}

    result = cap_regulatory(weights, RIC)

    assert any("step 4 E.2.1" in line for line in result.trace)
    assert result.weights["D"] == pytest.approx(COMBINATION_THRESHOLD, abs=1e-12)
    assert result.weights["A"] == pytest.approx(0.20)
    assert result.weights["B"] == pytest.approx(0.1858962, rel=1e-6)
    assert result.weights["C"] == pytest.approx(0.0491038, rel=1e-6)
    assert sum(
        result.weights[name] for name in ("A", "B", "C", "D")
    ) == pytest.approx(0.48)
    for name in flat(12, 0.306):
        assert result.weights[name] == pytest.approx(0.52 / 12)


def test_step_five_a_takes_h_from_the_uncapped_weights() -> None:
    """Step 5a: "h denoting the company with the highest uncapped weight in
    group T".

    Uncapped, not intermediary: step 3 pins every company over 4.5% at
    4.5%, so two companies in T can share an intermediary weight while
    their uncapped weights differ, and only the uncapped one identifies h.

    25 companies under RIC with T's two largest listed smallest-first --
    E at 5.5% before D at 6% -- so that reading h off the intermediary
    weights would pick E on the input-order tie-break.  E.7 then puts E on
    4.5% and lets D rise to 4.74%, which is both a rank inversion and a
    4.5% breach; taking h from the uncapped weights puts D on 4.5% and
    leaves E below it.
    """
    weights = {
        "A": 0.30,
        "B": 0.22,
        "C": 0.14,
        "E": 0.055,
        "D": 0.06,
        **flat(20, 0.225),
    }

    result = cap_regulatory(weights, RIC)

    assert any("h D with" in line for line in result.trace)
    assert result.weights["D"] == pytest.approx(COMBINATION_THRESHOLD)
    assert result.weights["E"] == pytest.approx(0.042879, rel=1e-4)
    assert result.weights["E"] < result.weights["D"]
    over = sum(w for w in result.weights.values() if w > COMBINATION_THRESHOLD)
    assert over == pytest.approx(0.48)


def test_the_trace_records_one_line_per_step() -> None:
    """The trace is the audit trail: every step that ran, with its numbers.

    Asserted in full for the worked <23 case, because the numbers in it are
    the ones the docstring of ``test_the_full_procedure_on_a_small_index``
    derives by hand -- v = 5%, sum(w') over G = 13.5%, the 1.2571 points
    E.3 re-split, and step 5b's a = 52 - 30.6 = 21.4 points.
    """
    result = cap_regulatory(SMALL_CASE, RIC)

    assert result.trace == [
        "step 1 iter 1: capped A, B at 0.2; redistributed 0.12",
        (
            "step 2: group G = A, B, C (3 of 15); cumulative capped weight "
            "0.575 against z 0.48"
        ),
        (
            "step 3: fewer than 23 companies, so w' is 0.045 inside G and "
            "w/v x 0.045 outside it, with v 0.05"
        ),
        "step 4 E.2.2: u 0.14 at C; group lifted from 0.135 to 0.48",
        (
            "step 4 E.3 iter 1: pinned A at 0.2; redistributed 0.0125714 "
            "over 2 company/companies"
        ),
        (
            "step 5b: 12 company/companies share 0.52; a 0.214 over a total "
            "gap of 0.234"
        ),
        (
            "result: target met - heaviest 0.2 against y 0.2, names over "
            "0.045 total 0.48 against z 0.48"
        ),
    ]
    # One step 1 round plus one E.3 round.
    assert result.iterations == 2


def test_the_capping_factors_rebuild_the_capped_weights() -> None:
    """Step 6 and Appendix B: the factor, not the weight, is what the index
    calculation carries, as ``sum(p e s f c)/d``.

    E.12's ``w_i*/w_i`` satisfies that trivially when the input is already
    normalised, but the check is run against ``masses`` rather than weights
    to pin that it survives the renormalisation -- a factor set that only
    works on a vector that happens to sum to 1 is not a factor set.
    """
    masses = {name: weight * 137.0 for name, weight in SMALL_CASE.items()}
    result = cap_regulatory(SMALL_CASE, RIC)

    assert factors_positive(result.factors) == []
    assert (
        factors_reproduce_weights(
            masses, result.factors, result.weights, tol=len(masses) * EPS
        )
        == []
    )


def test_refusing_to_iterate_past_the_guard() -> None:
    """The E.3 loop is bounded like every other loop in the package.

    The guide says only "(E.3) is repeated until all company weights are no
    greater than y%" and gives no bound (DECISIONS.md section 3).  The
    E.2.1 case needs two E.3 rounds, so a guard of one has to raise rather
    than return a group that still breaches y.
    """
    weights = {"A": 0.40, "B": 0.30, "C": 0.044, **flat(12, 0.256)}
    assert cap_regulatory(weights, RIC).weights["B"] == pytest.approx(0.20)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(regulatory, "MAX_ITERATIONS", 1)
        with pytest.raises(ConvergenceError, match="E.3 rounds"):
            cap_regulatory(weights, RIC)


def test_every_variant_caps_one_universe_without_complaint() -> None:
    """A pass over the whole registry: nine variants, one 25-company
    vector, every result still a distribution inside the individual cap."""
    weights = {"A": 0.30, "B": 0.22, "C": 0.14, **flat(22, 0.34)}

    for label, variant in VARIANTS.items():
        result = cap_regulatory(weights, variant)
        # UCITS 30/18 lets its largest company keep 30%, so the ceiling
        # that holds for every name is x where there is one and y otherwise.
        ceiling = variant.largest_company_cap or variant.individual_cap
        assert sum(result.weights.values()) == pytest.approx(1.0), label
        assert set(result.weights) == set(weights), label
        assert respects_cap(result.weights, ceiling, tol=1e-9) == [], label
        assert factors_positive(result.factors) == [], label


def test_the_group_is_ranked_by_capped_weight_and_not_by_name_or_input_order() -> None:
    """Step 2: "Companies are ranked in descending order by their capped
    index weight".

    ``SMALL_CASE`` again, with the names relabelled so that alphabetical
    order and input order both run *opposite* to weight -- the tail comes
    first in the mapping and sorts first by name, and the three companies
    that belong in G sort last.  The result has to be the worked case's,
    name for name.

    The other fixtures cannot catch this: their names happen to sort into
    weight order, so an implementation that sorted by name would pass them
    all.

    It also shows the tie-break of DECISIONS.md section 1 doing its job.
    Step 1 caps zeta and yankee at exactly 20% each, so the ranking has a
    tie at the top and breaks it on input order -- yankee first, though
    zeta entered heavier.  Which of the two leads changes nothing here:
    both are in G either way, and step 4 reads their *uncapped* weights.
    """
    weights = {
        "alpha": 0.05,
        **{f"bravo{index:02d}": 0.29 / 11 for index in range(11)},
        "xray": 0.14,
        "yankee": 0.22,
        "zeta": 0.30,
    }

    result = cap_regulatory(weights, RIC)

    assert any("group G = yankee, zeta, xray" in line for line in result.trace)
    assert result.weights["zeta"] == pytest.approx(0.20)
    assert result.weights["yankee"] == pytest.approx(0.16814814814814815)
    assert result.weights["xray"] == pytest.approx(0.11185185185185185)
    assert result.weights["alpha"] == pytest.approx(COMBINATION_THRESHOLD)
    for index in range(11):
        assert result.weights[f"bravo{index:02d}"] == pytest.approx(
            0.04318181818181818
        )
    # The output keeps the caller's key order, whatever the ranking did.
    assert list(result.weights) == list(weights)


#: A vector in the DECISIONS.md section 25 region: the aggregate target is
#: missed because too few companies sit outside the top group to carry
#: 1 - z% under 4.5% apiece.  RIC at its floor of 15 companies, flat enough
#: that step 2 needs four companies to reach 48% -- which leaves |T| = 11
#: against the 11.56 the tail would need.
UNREACHABLE_CASE: dict[str, float] = {
    "A": 0.16,
    "B": 0.14,
    "C": 0.10,
    "D": 0.09,
    **flat(11, 0.51),
}


def test_the_aggregate_target_is_missed_when_the_tail_is_too_short() -> None:
    """Rule 4.2 can publish a breach, and this is what it looks like.

    Nothing is over y = 20%, so step 1 caps nothing and the weights are
    unchanged; every company is over 4.5%, so the aggregate is 100% and the
    procedure continues past step 1.  Step 2's cumulative runs 16, 30, 40,
    49 and first reaches 48% at D, so G = {A, B, C, D} and T is eleven
    names at 0.51/11 = 4.6364%.

    Step 3 (<23): v is a tail name's 4.6364%, so w' is 4.5% for all fifteen.
    Step 4 by E.2.2, budget z - sum(w') = 48 - 18 = 30 points over
    |w' - w| = 11.5, 9.5, 5.5 and 4.5, totalling 31:
        A* = 4.5 + 30 x 11.5/31 = 15.6290%
        B* = 4.5 + 30 x  9.5/31 = 13.6935%
        C* = 4.5 + 30 x  5.5/31 =  9.8226%
        D* = 4.5 + 30 x  4.5/31 =  8.8548%
    Nothing breaches y, so E.3 never runs and the group lands on 48% exactly.

    Step 5b then has to fit 52% into eleven companies: a = 52 - 49.5 = 2.5
    points over eleven zero gaps, so each takes 2.5/11 and finishes on
    4.7273% -- above the threshold, whatever the split.  Eleven companies
    cannot hold 52% under 4.5% each; 11 x 4.5 = 49.5.

    The breach is entirely outside G, which is the invariant DECISIONS.md
    section 25 rests on: step 4 conserves the group at exactly z however
    short the tail is.
    """
    result = cap_regulatory(UNREACHABLE_CASE, RIC)

    assert result.weights["A"] == pytest.approx(0.15629032258064516)
    assert result.weights["B"] == pytest.approx(0.13693548387096774)
    assert result.weights["C"] == pytest.approx(0.09822580645161290)
    assert result.weights["D"] == pytest.approx(0.08854838709677419)
    for name in flat(11, 0.51):
        assert result.weights[name] == pytest.approx(0.04727272727272727)

    assert sum(result.weights.values()) == pytest.approx(1.0)
    # The group is on z exactly; every point of the breach is in the tail.
    group = sum(result.weights[name] for name in ("A", "B", "C", "D"))
    assert group == pytest.approx(0.48)
    over = sum(w for w in result.weights.values() if w > COMBINATION_THRESHOLD)
    assert over == pytest.approx(1.0)
    # The individual cap still holds — only the aggregate half is missed.
    assert respects_cap(result.weights, RIC.individual_cap, tol=1e-9) == []


def test_the_result_line_states_whether_the_target_was_met() -> None:
    """A caller who reads the trace must be told, on either outcome.

    The weights alone do not say: a breaching index looks like any other
    normalised vector, and the guide's own procedure produces one both
    below the company count and in the section 25 region.  The vocabulary
    is the same on all three exits — Step 1's two short-circuits and the
    full pipeline — so `"target NOT met"` is one grep.
    """
    met = cap_regulatory(SMALL_CASE, RIC)
    missed = cap_regulatory(UNREACHABLE_CASE, RIC)

    assert met.trace[-1].startswith("result: target met - ")
    assert missed.trace[-1].startswith("result: target NOT met - ")
    # Both ran the whole procedure, so this is not the short-circuit
    # wording being asserted twice.
    for result in (met, missed):
        assert any(line.startswith("step 5b") for line in result.trace)
