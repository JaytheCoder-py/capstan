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

**Pinning test:** *pending* — added with single-level capping (Task 3).

## 3. Termination guard

**Ambiguity:** the spec defines no numeric tolerance or iteration cap for
the "repeated until no company weight exceeds y%" language.

**Choice:** `EPS = 1e-12` breach tolerance and `MAX_ITERATIONS = 100`,
defined once in `schemes.py` and imported everywhere.

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
§3.

**Pinning test:** *pending* — added with single-level capping (Task 3).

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
