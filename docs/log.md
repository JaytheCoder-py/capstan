# Build log

Append-only. One entry per task: date, task, what was tried, what failed,
measured numbers if any.

## 2026-08-17 — Task 1: Scaffold

Created the package skeleton and toolchain: `pyproject.toml` (src layout,
`>=3.12`, dev dependency group `pytest`/`hypothesis`/`mypy`/`ruff`,
optional `fetch` group `pypdf`, `mypy --strict`, `ruff` with isort,
`pytest` testpaths); `src/capengine/__init__.py` (`__version__ = "0.1.0"`)
and `src/capengine/py.typed`; `src/capengine/schemes.py` with `EPS = 1e-12`,
`MAX_ITERATIONS = 100`, and the frozen `CapScheme`/`CapResult`
dataclasses (no engine logic); `.github/workflows/ci.yml`; `.venv` created
with Python 3.12 and dev deps installed into it; `docs/DECISIONS.md`
seeded with the six entries from the build plan (pinning tests marked
*pending*); one smoke test `tests/test_scaffold.py` proving the package
imports and the test harness runs.

Nothing failed. `ruff check .`, `mypy --strict`, and `pytest` all ran
clean against the venv interpreter (1 passed). No measured numbers yet —
no engine logic exists.

## 2026-08-17 — Task 3: Rule 4.4 single-level capping

Built `src/capengine/single_level.py` (`cap_single_level`), the first
version of `src/capengine/invariants.py` (`sums_to_one`, `respects_cap`,
`factors_valid`, `proportions_preserved`), and `src/capengine/errors.py`
(`CappingError` and the three subclasses `CappingInputError`,
`InfeasibleCapError`, `ConvergenceError`). Rule 4.4.1's wording was read
back off `corpus/capping-methodology-guide.pdf` page 11 with pypdf and
matches the build plan's quote word for word.

**What the spec would not settle.** The task brief described capping
factors two ways at once: as `final_weight / input_weight`, and as the
renormalisation identity `final_i = c_i·m_i / Σ_j c_j·m_j` with uncapped
`c = 1`. Those are not the same number — redistribution lifts the uncapped
names, so the shared denominator absorbs part of the reduction. Worked on
case A (A 0.50, B 0.30, C 0.20 at a 0.40 cap): the ratio reading gives
`c_A = 0.8`, the renormalisation reading gives `c_A = 2/3`, and only 2/3
reproduces the final weights when the factors are applied and the index
renormalised. Went with renormalisation, which is what the guide's own
E.13 gives — and which pins E.13's ambiguous `I` ("the percentage of the
index represented by all uncapped constituents") as the *post*-capping
share, `1 − k·y`. Under the pre-capping reading E.13 collapses to
`c_i = y/w_i`, i.e. the ratio convention, and then the uncapped names are
never lifted at all, contradicting 4.4.1's own second sentence.

**Falsified by measurement.** E.13 was expected to hold only where one
round of capping suffices (that is all the brief claims for it). It in
fact holds for the cascade too: every capped name finishes at exactly the
cap and the final uncapped set stays proportional to input, so
`Σ_J final = 1 − k·y` regardless of how many rounds ran. Cross-checked on
the two-round case C and it agrees.

**Measured numbers.**
* Iteration headroom: 20,000 random 3–200-name vectors with feasible caps
  peaked at **6** rounds against `MAX_ITERATIONS = 100`. Adversarial input
  is far closer to the bound — geometric masses (ratio 0.5) at the tightest
  feasible cap `1/n` took **37** rounds at n=200, **76** at n=500, and
  **exceeded 100 at n=1000**, where the engine raises `ConvergenceError`.
  The bound is fine for review-sized universes and is *not* a safe bound
  for a Russell-scale one. Left `MAX_ITERATIONS` alone (Task 1 owns
  `schemes.py`) and recorded the numbers in DECISIONS.md §3.
* Suite mutation check: four defects seeded into the engine one at a time
  — factors as `final/input`, equal-split instead of pro-rata
  redistribution, `>=` instead of `>` at the boundary, and dropping the
  `EPS` tolerance — were caught by 7, 5, 9 and 6 tests respectively. No
  seeded defect survived, so neither the invariants nor the property tests
  are vacuous.
* Dropping `EPS` also tripled the suite's runtime (4.8s to 38s): without
  the tolerance the engine grinds out extra rounds shaving float dust off
  the cap. The guard buys correctness *and* convergence speed.

**Found while probing, then fixed.** The n=3000 probe fed the validator a
vector where 1,900 masses had underflowed to zero, and the rejection came
back as a 14,055-character exception listing every name. Truncated to the
first 8 plus a total (`_summarise_names`), TDD'd like everything else.

137 tests pass in 4.8s; `ruff check .` and `mypy --strict` clean.

## 2026-08-17 — Task 4: Rules 4.3 (two-level) and 4.5 (three-level ladder)

Built `src/capengine/two_level.py` (`cap_two_level`) and
`src/capengine/three_level.py` (`cap_three_level`), extracted the moves both
share with rule 4.4 into `src/capengine/_engine.py`, moved the name-list
truncation into `src/capengine/_text.py` so the invariants can use it
without an import cycle, and added `aggregate_within` to
`src/capengine/invariants.py` — the shape of every aggregate constraint in
the guide, rule 4.5's 5%/40% included.

**Where the fetched guide governed over the brief.** Both rules were read
back off `corpus/capping-methodology-guide.pdf` pages 11-12 with pypdf.
Rule 4.3 matches the brief. Rule 4.5 diverges in two places. The brief has
stage 2 gated — "check whether ... is greater than 40%. While breached,
apply sub-stages in order" — but the guide runs stage 2a and 2b
unconditionally and only tests the aggregate *after* 2b, so the second
largest company is capped to 9% even in an index that already complies
("Thus only one company will have a 10% weight in the index"). And the
brief's 2f caps "sixth at 4%", where the guide caps "the sixth largest
company **and any lower ranking companies**". Both followed the guide;
DECISIONS.md §11 records the first.

**What the spec would not settle** — four new DECISIONS entries (7-10),
each with a pinning test verified by seeding its opposite: which company
holds rule 4.3's x allowance (§7), when the ladder's ranking is read and
whether a settled rank keeps receiving redistribution (§8), whether
sub-stage 2f iterates (§9), and whether stage 3 re-tests the individual
10% cap as well as the aggregate (§10). §9 is the load-bearing one: under
the iterative reading of 2f, stage 3 is unreachable — a pass that drives
the tail to 4% leaves the companies over 5% inside the top five, which the
ladder caps at 10+9+8+7+6 = 40% exactly, never *greater than* 40%.

**Measured numbers.**
* Rule 4.3, fixed against re-elected largest company: the two readings
  disagree on **9,132 of 20,000** generated vectors, by up to **0.34** of
  index weight. Only the fixed reading satisfies the rule's own
  termination condition; the re-electing one finishes with two companies
  above y.
* Rule 4.5 strategy coverage, 4,000 generated vectors: **5.9%** refused as
  infeasible, **45%** reached stage 2f, **30%** needed stage 3 to repeat
  stage 2, pass count ran to **8** against the guard of 100, and no result
  violated either published constraint. Idempotence was exact — 0.0 drift
  over 3,769 re-runs, none of which moved any weight. Worst
  renormalisation error 8.3e-17; worst spread across free-company lift
  ratios 1.7e-15, both far inside the `EPS` tolerances asserted.
* Suite mutation check: nine defects seeded one at a time — per-round
  election of the largest company, the largest company given y, ranking
  re-read per sub-stage, settled ranks left unpinned, 2f iterated, the
  individual cap never re-tested, stage 2 gated on the aggregate, `>=` at
  the 40% limit, and equal-split redistribution — caught by 4, 14, 7, 13,
  8, 4, 7, 2 and 31 tests respectively. None survived.

**Found while probing, then fixed.** The first seeding of the rule 4.3
per-round-election defect caught **nothing**, and the DECISIONS entry had
already been written claiming otherwise. The seeding was wrong, not the
claim — it re-elected only after the inner loop had already converged, so
no re-election ever happened. Seeded properly it is caught by four tests,
but only after adding
`test_the_x_allowance_stays_with_the_company_that_was_largest_on_input`,
the worked case above; the suite as first written did not discriminate the
two readings at all. Every pinning-test claim in DECISIONS §7-§11 was
re-verified by seeding after that.

**Two defects the tests found after the engines looked finished.** Both
were in `capping_factors`, both in the same place — the assumption that
some company always escapes being pinned, which rule 4.4 guarantees and
the rule 4.5 ladder does not.

1. *Division by zero.* The Hypothesis suite shrank to 19 companies at 2/39
   and one at 1/39: pass 1 pins nineteen of them and lifts the twentieth
   to 18.4%, stage 3 repeats, and pass 2 pins the remaining one. With
   every company pinned at some point there is no untouched subset to fix
   the scale of the factors, and the denominator is 0/0. Fixed by
   anchoring directly on the company held back least when that happens —
   the same number the untouched subset would have given. 49 of 21,052
   stress vectors take that path.
2. *A factor above 1.* A stress probe over 30,000 vectors found a pinned
   company at `1.0000000000000002`: stage 1 capped the largest company and
   lifted the rest, then 2b pinned the second largest far above where it
   sat, so it was never held back and its factor is exactly 1 in exact
   arithmetic — but `final * D / m` rounds three times. That is outside
   the `(0, 1]` the convention promises and on the wrong side of the
   `factor == 1.0` test callers use to tell a capped company from an
   untouched one. Now snapped to 1.0 when it is over by at most `EPS`;
   anything further over is a real defect and is still reported by
   `factors_valid`.

Re-measured after both fixes: 21,052 rule 4.5 runs and 30,000 rule 4.3
runs, no invariant violation, worst renormalisation error 5.6e-17 and
1.7e-15 respectively.

Also fixed the Task 3 review minor on unbounded trace lines: rule 4.4's
trace now truncates its name list like the new engines, pinned by
`test_trace_line_stays_readable_when_a_whole_index_is_capped`.

198 tests pass in 20s; `ruff check .` and `mypy --strict` clean.

## 2026-08-17 — Task 4 review fixes

Two Important findings from review, plus a third the fix work surfaced.

**1. Rule 4.5's output is not a fixpoint of rule 4.5, and the property
suite claimed it was.** Verified the reviewer's 24-name counterexample
exactly (A, B, C at 0.10, D at 0.0895, twenty at 0.030525): 2c's
redistribution lifts D — read as rank 4 at the top of the pass — to
0.09333571, above the 9% the ladder gave rank 2, and the pass exits because
both published constraints hold. Re-running caps D and lifts the next
company just over 9% in turn: 0.093336 → 0.090372 → 0.090041 → 0.090005 →
…, asymptotic. The controller ruled guide-fidelity over idempotence, so the
engine is unchanged; instead §12 of DECISIONS records the behaviour with
the worked case, `test_the_result_need_not_be_a_fixpoint_of_the_procedure`
pins it (verified: it fails if the engine is made to loop to stability),
the false idempotence property is replaced by
`test_re_running_preserves_both_published_constraints` carrying the
counterexample as an `@example`, and `cap_three_level`'s docstring warns
consumers not to re-cap until stable.

Measured: re-running moved weight on 3 of 3,803 vectors from the property
strategy — the assertion passed review because the region is that rare —
and on 168 of 3,299 from the shape that provokes it, worst drift 3.8e-3.
Those spins do settle in float: median 10 further re-runs, max 11 of 168.

**2. DECISIONS §4 named a test that does not discriminate.** Confirmed by
re-implementing rule 4.3 with an equal split: on case C it returns a final
vector identical to pro-rata (difference 0.0), because the free companies
D/E/F are equal and absorb the same remainder either way. Seeding the equal
split leaves both worked cases §4 cited passing. Rewrote §4 to name what
does catch it — the trace assertion on `redistributed 0.028`, and
`proportions_preserved` in the property suite — and added
`test_redistribution_is_pro_rata_and_not_an_equal_split`, a worked case
with *unequal* free companies (A 0.40, B 0.20, C 0.14, D 0.10, E 0.09,
F 0.07) whose final vectors differ by 0.01 of index weight and by a whole
round. Verified it fails under the seeded equal split.

**3. Found while fixing: an infeasible universe reported as a numerical
failure.** Seeding defect 1 put a new region into Hypothesis's example
database, and the restored engine then failed on it: eighteen companies,
twelve at 4/51 and six at 1/102. Eighteen companies give the ladder a
capacity of 0.10+0.09+0.08+0.07+0.06+13×0.04 = **0.92**, so the aggregate
condition is unreachable however the weights fall — but unlike the
twelve-company case, 2f always leaves someone under 4% to receive the
redistribution, so no sub-stage runs out of recipients. The procedure
oscillates with period 2 until the pass guard stops it, and reported
`ConvergenceError` — "ran 100 passes without settling", which sends the
caller to look at the arithmetic instead of at the universe. Now the guard
asks whether the ladder could ever have fitted (a static function of the
company count) and raises `InfeasibleCapError` with the capacity when it
could not. Capacity is deliberately *not* checked up front: a small index
that never breaches the 40% condition is capped perfectly well.

Measured after the fix: 20,000 vectors of 10–60 companies gave 16,076
capped, 3,924 refused as infeasible and **0 convergence failures**; and
3,000 vectors produced results identical to the pre-fix engine in
3,000 cases, so the change is purely diagnostic.

201 tests pass in 17s; `ruff check .` and `mypy --strict` clean.

## 2026-08-17 — Task 5: MSCI 10/40 and the golden fixture

`src/capengine/msci_10_40.py`, from the MSCI 10/40 Indexes Methodology
(August 2021), sections 3.2–3.4 and Appendices I–III.

**Standalone, not built on `_engine`.** The three FTSE rules are all the
same two moves — pin a company at a level, lift the rest pro-rata — and
`_engine` exists to make them agree on the boundary comparison and the
factor convention. MSCI is a different shape: it *forces* a chosen set of
group entities onto ICL and CT, upward as readily as downward (the
appendix's entity 2 rises from 8.7% to 9.0%), solves the rest by a single
proportional allocation, corrects the combined cap with two more factors,
and then does the whole thing again for every pivot combination and keeps
the best by published quality criteria. There is no convergence loop at
all. Reusing `pin_and_redistribute` would have meant passing a set that is
never redistributed to, a "lift" that can be a reduction, and a `pinned`
set that means the opposite of what it means elsewhere. Shared instead:
`CapResult`, the error vocabulary, `validate_weight_vector`,
`validate_cap`, `rank_by_weight`, `summarise_names`, and `EPS`.

**Golden first, and it caught something.** The 21-row Appendix II table
and all ten published intermediates went in as `tests/test_msci_10_40.py`
before the module existed (RED: `ModuleNotFoundError`). Implemented from
the PDF; every column and every scalar matched at the printed precision on
the first run. The one test that failed was the fixture's own guard: MSCI's
**Final result** column prints twenty-one cells that sum to **99.9** under
a total row of **100.0**. That is display rounding in the document, not an
error — the exact weights sum to 1.0, and rounding them to the figure's one
decimal place reproduces the published cells exactly, 99.9 included. The
test now asserts both numbers and says why.

**Seven seeded defects, seven caught.** Strict-vs-loose area comparison,
allocating the fixing weight to low caps only, dividing the high caps
factor by the whole area instead of the variable high caps, shifting the
overweight datum, using one CCL factor instead of two, spreading the
fixing weight over the fixed entities too, and forcing the cap pivot to CT
instead of ICL. Each was seeded into the engine and each broke the golden
test.

**Appendix II is one iteration, not the answer.** The figures' pivots are
not what MSCI's own search would choose for MSCI's own input: they move
8.6% of the index where the best of the 65 compliant candidates moves
7.4%, and 14 candidates beat the published one on turnover. So the engine
has two entry points — `cap_at_pivots` runs the appendix's calculation for
one combination and is what the fixture is pinned against, and
`cap_msci_10_40` runs the search. A test pins the gap so nobody later
"corrects" the search into reproducing the fixture (DECISIONS.md §14).

**Two independent confirmations that the reading is right.** The engine's
feasibility bound — the most of the index `n` group entities can hold under
ICL/CCL/CT — is short of 1.0 until `n` reaches **19**, which is section
3.4's own floor ("A minimum of 19 group entities ... is required"), and
falls to **16** with the buffer removed, which is section 3.4's other
number ("discontinued if the number of group entities drops below 16 as
mathematically no solution can satisfy the 10% and 40% constraints").
Neither was fitted; both fell out of the arithmetic.

**Idempotence holds here, and for a reason.** Rule 4.5's output is not a
fixpoint of rule 4.5 (§12), so this was verified before being asserted.
It follows from the quality criteria: a compliant vector always admits a
pivot combination that reproduces it at turnover zero, and turnover is the
first criterion. Measured over 2,000 vectors of 19–32 group entities:
**none** refused, **no** postcondition violation, **no** rank crossing, and
re-capping moved weight on **none** of them (worst drift 6.9e-17). 65% of
the winners needed the combined-cap correction, so that branch is covered.

**Factors are MSCI's, not FTSE's.** Appendix III defines the factor as the
assigned weight over the uncapped opening weight, and its renormalisation
denominator is the sum of the constrained weights, which is 1 — so the
factor is `final / original` and legitimately exceeds 1 for an entity the
pivots lift. `invariants.factors_valid` would reject that, so two checks
were added alongside it: `factors_positive` (what this engine guarantees)
and `factors_reproduce_weights` (convention-neutral; holds for the FTSE
engines too). DECISIONS.md §13.

Six new DECISIONS entries, §13–§18. 251 tests pass in 42s;
`ruff check .` and `mypy --strict` clean.

## 2026-08-17 — Task 6: Rule 4.2 regulatory capping

`src/capengine/regulatory.py`: `cap_regulatory(weights, variant)` over all
nine variants of rule 4.2.1, with the six-step procedure, both company-count
branches, and the E.3 overflow loop.

**The formulas were read off rendered pages, not extracted text.** pypdf
mangles the guide's 2-D equations — E.2.1's numerator comes out as three
separate lines with the fraction bar lost — so pages 8 to 11 were rendered
to PNG with PyMuPDF at 170 dpi and the formula regions re-cropped at 400 to
500 dpi and read directly. Every equation from E.1 to E.12 was transcribed
from the image. Two readings that the extracted text left genuinely
ambiguous were settled that way: E.2.1's `|w_k' - u|` offset sits *inside*
the denominator's sum (it has to, or the shares do not sum to 1 and the
group does not land on z%), and E.11's index set is T, not G.

**The guide's own numbers confirmed two structural readings.** Step 1's
short-circuit counts — 19 for UCITS and 40 Act, 15 for RIC and RIC 22.5/45,
21 for RIC 6/45, 18 for RIC 10/45, 17 for RIC 10/48, 20 for 40 Act 15/22.5
— are exactly `ceil(z/y) + ceil((1-z)/4.5%)` for all eight, which is the
smallest index for which the capping target is satisfiable at all. And
Step 3's 23-company branch is exactly where `n x 4.5% >= 100%` starts to
hold, which is why the small branch cannot run the cap-and-redistribute
loop its text describes and assigns w' instead (DECISIONS.md §21). Neither
was fitted; both fell out of the arithmetic, and both are asserted by tests.

**"The weights that are capped at y% in Step 1 are discarded" was the hard
call.** Read as discarding the *companies* from the top group, it takes the
largest company in the index, puts it in T where it becomes step 5a's h,
and drives it to 4.5% while companies a third its size are elevated to y%.
Read as discarding the *weights* — Step 1's vector is used to rank and then
dropped, and steps 3 to 6 work from the uncapped weights — everything the
guide says afterwards is consistent: 4.2.2 caps "uncapped index weight", v
is "the largest uncapped weight", E.6, E.7 and E.12 all take w_i. Reading B
it is, with the rank inversion pinned as a test (DECISIONS.md §20).

**Two limitations are the engine's, honestly, and neither is a defect.**
The aggregate target is not always reachable: step 5 hands the companies
outside G the remaining `1 - z%`, and where there are too few of them to
carry it under 4.5% apiece, some finish above the threshold. The predicate
`(n - |G|) x 4.5% < 1 - z%` matched that breach **exactly** over 32,000
generated vectors, zero mismatches in either direction; 60% of the 191
breaches sat at the variant's own floor. And idempotence holds exactly when
the output is compliant — because a compliant vector re-enters Step 1,
breaches nothing, and takes the short-circuit — so the property is asserted
under that gate rather than unconditionally, the mistake §12 had to withdraw
for rule 4.5. DECISIONS.md §25 and §26.

**Smoke test against a published index: close, but not inside 0.15pp.**
Russell Top 200 Growth on 28 June 2024 under RIC. The five disclosed
capped weights total 47.6%, and rule 4.2's Step 4 conserves the top group
at *exactly* z = 48%, so no input reproduces both. The construction is
therefore irrelevant to the answer, which was verified rather than assumed:
five very different synthetic tails — geometric at 0.90 and 0.96, two power
laws, and flat — give bit-identical top-five outputs. Raw deviation 0.22pp
at worst (Microsoft, 12.02 against 11.80). Scaling both groups to the same
total, which is what comparing a factor-frozen index snapshot against a
fresh capping run requires, brings every name inside 0.14pp. Rule 4.1.1
explains the gap: the capping factors are fixed on "prices at close on the
second Friday of the review month" and the index then floats on them, so a
28 June snapshot is two weeks of price drift past the vector the capping
saw. Reported DONE_WITH_CONCERNS.

**The iteration guard now has a precedent.** FTSE Global Factor Index
Series Ground Rules v8.8 (July 2026) §6.6.2 bounds its own solver at 100:
"If after 100 iterations any of equations (27), (28) and (29) are not
satisfied, all targeted active exposures are reduced by 2.5%". It bounds a
tilt solver rather than a capping loop, and the Capping Methodology guide
has no bound anywhere, so 100 is FTSE's order of magnitude but the decision
to bound a capping loop at it stays ours. DECISIONS.md §3, which also
records rule 4.2's measured headroom: 22 rounds worst case over 32,000
vectors.

**Ten seeded defects, nine caught.** Dropping E.2.1's offset, taking E.2's
numerators from the step-1 weights, skipping step 5a's adjustment, reading
h off the intermediary weights, uniform step 5b shares, v from the whole
index, ignoring the company count, E.12 over the capped weight, excluding
the intersecting company from G, and ranking G by name — each was seeded and
each broke tests. The tenth, driving the E.3 loop's shares from w' rather
than w*, survived and *should*: the update is affine with one multiplier, so
the two bases give proportional numerators and identical shares unless the
E.3 loop pins the anchor itself. That is recorded in `_elevation_shares`
rather than chased with a test.

Eight new DECISIONS entries, §19–§26, plus §3's precedent and §5's
now-satisfied pinning test. 323 tests pass in 60s; `ruff check .` and
`mypy --strict` clean.

## 2026-08-17 — Correction to the Task 6 entry: the mutation count

The Task 6 entry above opens its mutation paragraph with "Ten seeded
defects, nine caught". Both numbers are wrong, and the paragraph is
internally inconsistent with itself: it then lists **ten** defects that
were caught and describes an eleventh that survived correctly.

The Task 6 report's table is the record. **Twelve defects were seeded and
eleven were caught**; the twelfth — driving the E.3 loop's shares from `w'`
rather than `w*` — survives and should, for the reason both the entry and
`_elevation_shares`' docstring give. The entry's own list omits one of the
eleven, `group ranked by input order`, which failed 1 test. Counted from
the report's table: 16, 16, 4, 3, 3, 3, 1, 1, 1, 1, 1 failures across the
eleven, and one correct survivor.

Left in place above rather than edited, per the append-only rule. The
conclusion the paragraph draws — that three of the tests exist only because
their mutants survived a first run — is unaffected.

## 2026-08-17 — Task 8: the registry, the README, and the ledger

**`src/capengine/schemes.py` gained the named-scheme registry.** Thirteen
entries covering all six engines: the nine variants of rule 4.2.1,
`NAREIT_CAPPED`, `MSCI_10_40`, `SINGLE_10` and `FTSE_10_5_40`. Each carries
the document its parameters come from, a `CapScheme` stating the constraint
the published index must satisfy, and a `cap` that takes a weight vector
and nothing else.

Two things the shape forced. `CapScheme` had no field for rule 4.3's `x`
allowance, so `FTSE_UCITS_30_18` could only have declared
`individual_cap = 18%` — false, since the largest company may reach 30%. A
`largest_company_cap` field with a `None` default fixes it and leaves every
existing construction unchanged. And the registry cannot be built at import
time: every engine imports `schemes` for `EPS` and `CapResult`, so a
module-level import of the engines closes a cycle that breaks on any
engine-first import. `registry()` is `@cache`d and imports inside the
function; both import orders are exercised.

`cap_nareit`'s reserve list is the one engine argument the registry cannot
carry — it is a property of the review, not of the scheme — so the bound
call passes an empty set and the entry's `notes` says so. Tested.

**The README was rewritten against the artifacts.** It had been written
when only rules 4.3, 4.4 and 4.5 existed and had drifted three claims past
true: idempotence "live for all three engines" (rule 4.5 was proven
non-idempotent in Task 4, §12), the reconciliation "not yet built", and
"no measured reconciliation number exists to quote yet" — the last two with
an 823-line computed document committed beside them. Every measured figure
in the new text is quoted from `docs/reconciliation.md` with its section
cited, from `docs/DECISIONS.md`, or from a test file.

Two claims came out weaker than the task brief proposed, because the
artifact says something narrower. The brief's "capped set exactly right on
all three reviews" is §3's statement, but §2's separation table answers
**no** for 2025-12-22 — BRT deviates further from the uncapped block than
WELL, which is capped — so the README states the §3 claim and discloses the
§2 overlap in the same paragraph. And §2's "at least 3 significant figures"
holds on the **≥1% stratum**, not the whole block, whose minimum is 1
significant figure on every date; the README carries the qualifier.

**`tests/test_readme_claims.py` is the README's guard**, the substitute for
the generator that keeps `reconciliation.md` honest. Thirteen tests: every
backticked figure in a table row citing `reconciliation.md` must appear in
that document verbatim; the quickstart's test count must equal a live
`pytest --collect-only` in a subprocess (and, offline, must not fall below
the number of test functions defined); the rebuild bound the README states
is recomputed from the document's own `vs limit` cells; the DECISIONS count
and the absence of *pending* rows are checked against the ledger; the engine
table is checked against the modules that define a `cap_*` function; any
paragraph mentioning idempotence must name rule 4.5. **Ten seeded README
defects, ten caught** — a wrong test count, a wrong figure digit, an
inflated bound, a revived "not yet built", a dropped module link, a wrong
DECISIONS count, a wrong iteration figure, a wrong frequency, a revived
"idempotence for all", and a registry key that does not resolve.

What it cannot catch is the same hole the reconciliation's guard has: a
correct number in a sentence that misdescribes it. That is why the text was
read row by row against each table it characterises, and why the two
weakenings above were found.

**DECISIONS.md.** §6's pinning test is no longer *pending* — `lines.py`
landed in Task 7 and three of its tests pin the entry. No pending rows
remain, the header no longer promises any, entries are numbered 1–35 with
no gaps, and every test named across the ledger exists (checked by parsing
both). `test_nareit_properties.py:100` cited
`test_the_trace_records_the_count_capped_at_the_limit`, renamed at some
point to `test_the_trace_records_one_line_per_stage`; fixed.

**Not done, deliberately.** The ledger's candidate enhancement — a
compliance boolean on `CapResult` — was not taken. It touches a frozen
dataclass all six engines construct, on the last task before a public push,
and the information is already available two ways: the last trace line says
`target met` or `target NOT met`, and `invariants.respects_cap` /
`aggregate_within` recompute it from the weights.

**Gates.** 469 tests pass in 85s (up from 432: 24 registry tests, 13 README
claims tests); `ruff check .` and `mypy --strict` clean over 43 files.

## 2026-08-17 — Task 8 review fixes

Two Important findings, both single sentences of the README, both the same
species: a claim scoped more widely than the rows behind it.

**1. The rejected-basis gap was quoted from one row and asserted of all of
them.** "Lands wider by a factor of fifty and more, on every review" was
computed from the individual-cap rows only. Section 3's rebuild tables pair
six rows across the two bases — the individual cap and the aggregate block
on each of three reviews; the 4.5% residual row has no rejected-basis
counterpart — and the ratios are 158.3, 16.5, 15602.0, 4822.0, 1220.6 and
557.2. December's aggregate row is 16.5, so "fifty and more" was false of it.
Fixed by stating both floors at the scope each covers: fifteen and more on
all six, a hundred and more on the individual cap. Both are now recomputed
from the document by
`test_the_rejected_basis_gap_the_readme_states_holds_on_every_row`, which
reads the two floors out of the sentence and checks each against the rows it
claims.

**2. The Headline results section said every figure in it came from
`docs/reconciliation.md`.** Six did not: 63 cells and 10 scalars come from
`tests/test_msci_10_40.py`, and 32,000/191 and 3,803/3.8e-3 from
DECISIONS.md §25 and §12. The intro now scopes that promise to the table and
names the two further sources, and the MSCI paragraph cites the test file it
takes its counts from.

Four reviewer minors folded in: the smoke-test bullet names its snapshot
(Russell Top 200 Growth against its RIC Capped index, 28 June 2024); the
five scalars listed after "10 published scalars" are marked as a sample;
"rebuilds each capped index" is now "the capped index at each review", REM
being constraint-checked and never rebuilt; and "lands all three published
constraints" is "lands on", five of the ten rebuild rows being labelled
breach at 0.0055pp or less.

Probed the new pin with six seeded defects; five failed as intended. The
sixth — deflating the everywhere floor from fifteen to ten — passes, and
should: ten is still true of every row, and the vacuity guard is set to
catch an order-of-magnitude deflation rather than a conservative one.

470 tests pass (the new pin is the 470th); `ruff check .` and
`mypy --strict` clean.
