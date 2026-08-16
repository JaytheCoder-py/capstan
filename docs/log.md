# Build log

Append-only. One entry per task: date, task, what was tried, what failed,
measured numbers if any.

## 2026-08-17 — Task 1: Scaffold

Created the package skeleton and toolchain: `pyproject.toml` (src layout,
`>=3.12`, dev dependency group `pytest`/`hypothesis`/`mypy`/`ruff`,
optional `fetch` group `pypdf`, `mypy --strict`, `ruff` with isort,
`pytest` testpaths); `src/capstan/__init__.py` (`__version__ = "0.1.0"`)
and `src/capstan/py.typed`; `src/capstan/schemes.py` with `EPS = 1e-12`,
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

Built `src/capstan/single_level.py` (`cap_single_level`), the first
version of `src/capstan/invariants.py` (`sums_to_one`, `respects_cap`,
`factors_valid`, `proportions_preserved`), and `src/capstan/errors.py`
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

Built `src/capstan/two_level.py` (`cap_two_level`) and
`src/capstan/three_level.py` (`cap_three_level`), extracted the moves both
share with rule 4.4 into `src/capstan/_engine.py`, moved the name-list
truncation into `src/capstan/_text.py` so the invariants can use it
without an import cycle, and added `aggregate_within` to
`src/capstan/invariants.py` — the shape of every aggregate constraint in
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
