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
