# DECISIONS

Every choice the published spec fails to make, recorded here: ambiguity,
choice, citation, and the pinning test that locks it in. Rows marked
*pending* have their pinning test added when the relevant engine task lands.

## 1. Tie-breaking in group selection and "n-th largest"

**Ambiguity:** the capping guide's ranking language ("largest", "second
largest", ...) does not specify what happens when two companies have equal
weight.

**Choice:** rank by weight descending; ties broken by stable input order
(the order names first appear in the input mapping).

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries" §1.

**Pinning test:** *pending* — added with the three-level ladder (Task 4),
which is the first engine whose ranking is order-sensitive.

## 2. `>` vs `≥` at the cap boundary

**Ambiguity:** the Capping Methodology guide v5.2 and its companion
overview document disagree on the breach comparison at the boundary; the
overview document uses `>=`.

**Choice:** strict `>` (plus the `EPS` guard), per guide v5.2.

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
§2; FTSE Russell Capping Methodology guide v5.2 (June 2026).

**Pinning test:**
`tests/test_single_level.py::test_weight_exactly_at_the_cap_is_not_a_breach` —
two names at exactly 50% under a 50% cap come back untouched. Under the
overview document's `>=` reading both would be capped, which also leaves
the redistribution step with no uncapped names to spread the excess over.

## 3. Termination guard

**Ambiguity:** the spec defines no numeric tolerance or iteration cap for
the "repeated until no company weight exceeds y%" language.

**Choice:** `EPS = 1e-12` breach tolerance and `MAX_ITERATIONS = 100`,
defined once in `schemes.py` and imported everywhere.

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
§3.

**Pinning tests:** three, one per half of the decision.
`tests/test_single_level.py::test_overshoot_smaller_than_eps_is_not_a_breach`
pins the tolerance — a weight over the cap by 5e-13 must not start a
capping round.
`tests/test_single_level.py::test_refusing_to_iterate_past_the_guard`
pins the bound — with `MAX_ITERATIONS` monkeypatched to 1, a case needing
two rounds raises `ConvergenceError` instead of returning weights that
still breach.
`tests/test_single_level_properties.py::test_capping_converges_well_inside_the_iteration_guard`
pins that the bound holds over generated vectors.

**Measured headroom (2026-08-17, single-level engine):** 20,000 random
vectors of 3–200 names with uniform masses and feasible caps peaked at **6**
rounds. Adversarial input is much closer to the bound: geometrically decaying
masses (ratio 0.5) at the tightest feasible cap (`1/n`) took **37** rounds at
n=200 and **76** at n=500, and *exceeded* 100 at n=1000, where the engine
raises `ConvergenceError`. The bound is therefore correct for review-sized
universes but is not a safe upper bound for a Russell-scale universe at a cap
near `1/n`. Revisit when an engine is pointed at a full index — see the Task 3
report.

## 4. Rule 4.3 redistribution basis

**Ambiguity:** the two-level rule (4.3) specifies that excess weight from
capped companies is redistributed across uncapped companies, but does not
state the redistribution basis.

**Choice:** pro-rata by weight, documented here as an inference (not
stated explicitly in the guide).

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
§4.

**Pinning test:** *pending* — added with two-level capping (Task 4).

## 5. UCITS aggregate cap value

**Ambiguity:** the companion overview document self-contradicts, giving
48% for the UCITS aggregate cap in one table.

**Choice:** 38%, per guide v5.2 (the primary spec document).

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
§5; FTSE Russell Capping Methodology guide v5.2 (June 2026).

**Pinning test:** *pending* — added with regulatory capping (Task 6).

## 6. Engine input granularity

**Ambiguity:** real-world index constituents may have multiple share
lines (e.g. multiple share classes) per company, but the capping rules are
expressed in terms of company-level weights.

**Choice:** capping engines take company-level weight vectors as input;
`lines.py` combines share lines into company weights before capping (guide
§3.2.1).

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
§6.

**Pinning test:** *pending* — added with `lines.py` (Task 7).
