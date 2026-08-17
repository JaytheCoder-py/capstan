# CapEngine — index weight-capping engine: build plan

**Date:** 2026-08-16 · **Status:** executing (subagent-driven, TDD mandatory)
**Mode:** agent-built — implementer subagents write all code test-first; controller orchestrates and reviews; Jason directs and owns decisions.
**Runs in parallel with Review Radar** (zero shared infrastructure). The ground-rules agent layer is a separate, later plan — it waits for Radar's Vertex run and will import this package as its calculation tool. Nothing in this plan touches `reviewradar/`.

## Definition of done (the CV bullet)

> Implemented FTSE Russell's published index weight-capping methodologies (single-, two-, three-level, and regulatory UCITS/RIC/40-Act capping) as a property-tested Python engine — validated exactly against MSCI's published 10/40 worked example, and reconciled against live capped-index ETF holdings (FTSE Nareit 22.5/5/45), recovering the fund's applied capping factors to 4 significant figures.

Build until the bullet is true, or change the bullet. No claim ships unmeasured.

## Verified data ground (2026-08-16)

Full inventory in memory note `capping-engine-data-viability`. Essentials:

1. **Spec.** FTSE Russell *Capping Methodology* guide v5.2 (June 2026), free direct PDF: Rule 4.2 regulatory (UCITS 9/4.5/38; RIC 20/48 + five variants; 40 Act 22.5/22.5), Rule 4.3 two-level, Rule 4.4 single-level (closed-form factor E.13), Rule 4.5 three-level 10/9/8/7/6/4 ladder. Appendix A maps ~160 indices to rules. Russell US / FTSE UK / GEIS ground rules delegate capping to this guide.
2. **Golden fixture.** FTSE Russell publishes zero worked examples. MSCI's 10/40 methodology (Aug 2021, free PDF) has a complete 21-row worked example with every intermediate scalar — the only executable public ground truth.
3. **Real-data validation.** iShares REZ (239545, FTSE Nareit All Residential Capped) and REM (239543, All Mortgage Capped) track 22.5/5/45/4.5-capped indexes; USRT (239544, Equity REITs 40-Act Capped, caps dormant) is an approximate uncapped proxy; REZ constituents are a strict subset of USRT's. Holdings free at historical `asOfDate` via the BlackRock endpoint. Caps visibly bind at quarterly reviews; REZ_w/USRT_w recovers common capping factors to 4–5 significant figures.
4. **Smoke test.** Russell Top 200 Growth pre/post RIC capping table (28 Jun 2024, ±0.1%) in the Russell style-capping consultation PDF; proves share lines combine before capping (guide §3.2.1).

## Non-goals

- No index construction beyond capping: no eligibility, free float, corporate actions, review scheduling.
- No agent/LLM code. The engine imports with zero agent or network dependencies.
- No vendored documents: LSEG terms bar reproduction ("stored in a retrieval system" included); MSCI's PDF likewise. `corpus/` and `data/` are gitignored; fetch scripts re-create them.

## Design

### Layout

```
CapEngine/
  pyproject.toml            # >=3.12; mypy --strict; ruff; pytest + hypothesis
  src/capengine/
    schemes.py              # CapScheme, CapResult, EPS, MAX_ITERATIONS, registry
    single_level.py         # Rule 4.4  (closed-form factor E.13 cross-check)
    two_level.py            # Rule 4.3
    three_level.py          # Rule 4.5 ladder
    regulatory.py           # Rule 4.2 six-step (UCITS / RIC / 40 Act variants)
    nareit.py               # Nareit capped Appendix C (22.5/5/45/4.5, reserve list)
    msci_10_40.py           # MSCI variant — bearer of the golden fixture
    lines.py                # share-line → company combiner (guide §3.2.1)
    holdings.py             # iShares holdings CSV parser (offline, importable)
    invariants.py           # reusable postcondition checks (used by tests + reconcile)
  tools/
    fetch_docs.py           # methodology PDFs → corpus/ (gitignored), manifest-stamped
    fetch_holdings.py       # REZ/REM/USRT CSVs → data/ (gitignored)
    reconcile.py            # real-data reconciliation → docs/reconciliation.md
  tests/                    # offline only, never network
  docs/DECISIONS.md         # every choice the published spec fails to make
  docs/log.md               # append-only build log
```

Weight vectors are `dict[str, float]` (company id → weight), insertion-ordered; no numpy. Engines are pure functions returning `CapResult` (final weights, per-name factors, iteration trace — the trace is the future agent layer's raw material).

### Numerics

float64. Breach test strict: `w > cap + EPS`, `EPS = 1e-12`. Every iterative loop guarded at `MAX_ITERATIONS = 100`. Decimal rejected: spec gives no decimal semantics; reconciliation data arrives as decimal-formatted floats.

### DECISIONS.md seed entries

Each entry: ambiguity → choice → citation → pinning test. (1) Tie-breaking in group selection and "n-th largest": weight descending, then stable input order. (2) `>` vs `≥` at cap boundary: strict `>` per guide v5.2 (overview doc's `>=` noted). (3) Termination: EPS + 100-iteration guard (spec has neither). (4) Rule 4.3 redistribution basis: pro-rata by weight, documented as inference. (5) UCITS aggregate: 38% per guide v5.2; overview doc self-contradicts (48% in one table). (6) Engine input is company-level; `lines.py` combines share lines first.

## Validation — three tiers

1. **Golden (exact):** MSCI 10/40 worked example — 21 rows + all intermediate scalars, matched at printed precision. Fixture is a short cited numeric table in the test file, not a vendored document.
2. **Properties (Hypothesis), every engine:** weights sum to 1; no breach of any cap; factors ∈ (0, 1]; idempotence; uncapped relative proportions preserved where the rule implies it; convergence within guard.
3. **Real-data reconciliation** via `tools/reconcile.py` on fetched fixtures at ≥3 quarterly review dates: constraint satisfaction with drift quantified; capping-factor recovery vs USRT proxy to 4 significant figures; the WELL anomaly investigated and explained or reported unresolved; Russell Top 200 Growth smoke test ±0.1pp.

## Global Constraints

These bind every task. Copy verbatim into reviewer dispatches.

- Python ≥3.12; `mypy --strict` clean on `src` and `tests`; `ruff check` clean.
- Tests are offline-only: no test may open a network connection. Network I/O lives only in `tools/` and thin fetch functions excluded from unit testing; all parsing/validation logic is pure and tested offline.
- TDD is mandatory for every behavior: failing test first, RED evidence (command + failing output) and GREEN evidence in the task report. Scaffold/config files are exempt; any function with logic is not.
- `EPS = 1e-12`, strict `>` breach comparisons, `MAX_ITERATIONS = 100`, float64 — defined once in `schemes.py`, imported everywhere; no magic numbers.
- Engines are pure: no I/O, no globals mutation; input `dict[str, float]` insertion-ordered; deterministic tie-break = weight descending then stable input order.
- `corpus/`, `data/`, `.venv/`, `.superpowers/` gitignored; no PDF or downloaded artifact ever committed.
- Every spec ambiguity resolved in code gets a DECISIONS.md entry with a pinning test.
- Every task appends one entry to `docs/log.md` (append-only): date, task, what was tried, what failed, measured numbers if any.
- README claims must be measured, never aspirational.

## Engineering gates

`mypy --strict`; ruff clean; offline tests; measured claims; append-only log. Non-negotiable.

## Open choices (Jason can override)

Name `CapEngine`; MSCI in scope (carries the only golden fixture; "constraint is law, algorithm is provider design" framing); float64 over Decimal.

---

## Task 1: Scaffold

Create the package skeleton and toolchain. Repo is already initialized on branch `build/engine` with the plan committed; work in `C:\Users\jason\OneDrive\Desktop\Projects\lseg training\CapEngine`.

Deliverables:

1. `pyproject.toml`: project `capengine`, `requires-python = ">=3.12"`, src layout (`src/capengine/`), no runtime dependencies. Dev dependency group: `pytest`, `hypothesis`, `mypy`, `ruff`. Optional group `fetch`: `pypdf` (used only by `tools/`, never by `src/capengine/`). Configure `mypy --strict` (packages `capengine`, plus `tests` as typed), `ruff` (defaults + isort), `pytest` (testpaths `tests`).
2. `src/capengine/__init__.py` with `__version__ = "0.1.0"` and `src/capengine/py.typed`.
3. `src/capengine/schemes.py`: `EPS: Final = 1e-12`, `MAX_ITERATIONS: Final = 100`, frozen dataclass `CapScheme(individual_cap: float, group_threshold: float | None, group_cap: float | None, residual_cap: float | None)`, frozen dataclass `CapResult(weights: dict[str, float], factors: dict[str, float], iterations: int, trace: list[str])`. No engine logic yet.
4. Extend `.gitignore`: `corpus/`, `data/`, `.venv/`, `__pycache__/`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, `dist/` (keep the existing `.superpowers/` line).
5. `.github/workflows/ci.yml`: on push/PR — install dev deps, run `ruff check .`, `mypy --strict`, `pytest`. Single job, Python 3.12, no network use in tests.
6. Create `.venv` (`python -m venv .venv`), install dev deps into it, and use it for all verification. Record exact commands in the report.
7. `docs/DECISIONS.md` seeded with the six entries from the plan's "DECISIONS.md seed entries" section (ambiguity + choice + citation; "pinning test" column marked *pending* until the relevant engine task lands). `docs/log.md` created with its first entry.
8. One smoke test `tests/test_scaffold.py`: imports `capengine`, asserts `__version__`, constructs a `CapScheme` and a `CapResult`. (Scaffold is the TDD config exemption; this test proves the harness runs.)

Acceptance: `ruff check .` clean; `mypy --strict` clean; `pytest` 1 passing test with pristine output; CI YAML parses (`python -c "import yaml; yaml.safe_load(open('.github/workflows/ci.yml'))"` — pyyaml may be installed into the venv for this check only, or validate by eye and say so); everything committed.

## Task 2: Fetchers and the holdings parser

Two thin network tools plus one fully-tested offline parser. TDD applies to every parsing/validation function; the network wrappers stay thin and untested.

### `tools/fetch_docs.py`

Downloads the methodology corpus to `corpus/` (gitignored). Exact URLs:

```
https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/russell-us-indexes-construction-and-methodology.pdf
https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/ftse-uk-index-series-ground-rules.pdf
https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/ftse-global-equity-index-series-ground-rules.pdf
https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/icb-ground-rules.pdf
https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/ftse-nareit-us-real-estate-capped-index-series-ground-rules.pdf
https://www.lseg.com/content/dam/ftse-russell/en_us/documents/policy-documents/capping-methodology-guide.pdf
https://www.lseg.com/content/dam/ftse-russell/en_us/documents/policy-documents/corporate-actions-and-events-guide.pdf
https://www.lseg.com/content/dam/ftse-russell/en_us/documents/policy-documents/ftse-faq-document-russell-us-equity-2026.pdf
https://www.msci.com/eqb/methodology/meth_docs/MSCI_10_40_Indexes_Methodology_Aug2021.pdf
```

Validation logic (pure functions in `src/capengine/` is wrong — this is tool-side; put pure helpers in `tools/fetch_lib.py`, tested offline): response must start with `%PDF-` magic bytes (the LSEG 404 page is HTML, historically exactly 54,872 bytes — treat any non-`%PDF-` response as failure and name the size in the error); extract a version/date string from page 1 text via `pypdf` (e.g. "v5.2, June 2026") with a tolerant regex; write `corpus/manifest.json`: url, filename, sha256, bytes, version string (or null), fetched_at timestamp passed in or from clock.

### `tools/fetch_holdings.py`

Downloads iShares holdings CSVs to `data/` (gitignored). Endpoint pattern (verified working):

```
https://www.blackrock.com/varnish-api/blk-one01-product-data/product-data/api/v1/get-fund-document?userType=individual&siteEntryPassthrough=true&locale=en_US&portfolioId={PID}&asOfDate={YYYYMMDD}&component=holdings&fileType=csv
```

Funds: REZ = 239545, REM = 239543, USRT = 239544. A `--fixtures` mode downloads all three funds at the reconciliation dates `20251222`, `20260323`, `20260622` (first trading day after each quarterly review's effective third Friday) into `data/fixtures/`.

### `src/capengine/holdings.py` (offline, importable, fully TDD)

Parses an iShares holdings CSV into typed records. Known format facts (verified):

- The real header row starts with `Ticker,Name` — locate it by scanning, never by fixed offset; preamble rows above it vary by vintage.
- REZ/USRT have 15 columns; REM has 16 (extra `Type` column). Handle both by header-name mapping, not position.
- `Weight (%)` and `Market Value`/`Quantity` carry comma thousands separators and quoted fields.
- Filter to `Asset Class == "Equity"` rows for weight vectors.
- A too-recent `asOfDate` returns a header-only template — raise a distinct `EmptyHoldingsError`.
- Provide `weights_from_holdings(records) -> dict[str, float]` returning ticker → weight normalized to sum 1.0 (raw file weights are percentages that may not sum to exactly 100).

Commit 3–5 small hand-trimmed fixture excerpts under `tests/fixtures/holdings/` (a dozen rows each: one REZ-format, one REM-format with `Type`, one header-only template, one with preamble variants). These are short factual excerpts, fine to commit.

Acceptance: parser handles all fixtures; all logic TDD'd with RED/GREEN evidence; no test touches the network; mypy/ruff clean.

## Task 3: Rule 4.4 single-level capping

`src/capengine/single_level.py`, strictly TDD. Also create `src/capengine/invariants.py` (first version) since the tests need it.

Spec (Capping Methodology guide v5.2, Rule 4.4 — fetch the corpus with `python tools/fetch_docs.py` and verify the wording yourself; the prose extracts fine with pypdf):

> "Any company whose index weight is greater than y% is capped at y%. The weights of the remaining index constituent companies are increased as a consequence of reducing the weights of the larger companies. The weights of uncapped constituent companies are then checked and if they exceed y% they are also capped at y%. This process is repeated until no company weight exceeds y%."

API: `cap_single_level(weights: Mapping[str, float], cap: float) -> CapResult`. Iterate: cap breachers (strict `>` + EPS), redistribute the excess pro-rata across uncapped names, repeat until no breach; guard at MAX_ITERATIONS. Raise `InfeasibleCapError` when `n_names * cap < 1 - EPS`.

Closed-form cross-check (guide formula E.13): for the subset of inputs where exactly one round of capping suffices, the capping factor for capped name *i* equals `y × Σ_{j∈J} m_j / (I × m_i)` where J = uncapped names, m = input weight mass, I = share of index held by uncapped names. Write a unit test comparing the iterative engine to this closed form on such inputs.

`invariants.py` postconditions (each a small pure function returning violations): `sums_to_one(weights, tol)`, `respects_cap(weights, cap, tol)`, `factors_valid(factors)` (∈ (0,1]), `proportions_preserved(before, after, uncapped_names, tol)`.

Tests: unit tests for hand-computed 3–5 name cases (compute expected values by hand in the test, show the arithmetic in a comment); cascade case where redistribution pushes a second name over the cap; already-capped input is a fixpoint (idempotence); infeasible cap raises; Hypothesis property tests generating normalized random vectors (3–200 names, weights from a positive float strategy, normalized) asserting all invariants plus idempotence and convergence.

DECISIONS.md: add the pinning-test references for entries (2) strict `>` and (3) termination.

## Task 4: Rules 4.3 (two-level) and 4.5 (three-level ladder)

`src/capengine/two_level.py` and `src/capengine/three_level.py`, strictly TDD. Fetch the corpus and read Rule 4.3 and Rule 4.5 in `corpus/capping-methodology-guide.pdf` — the controller's transcription below is a starting point; the fetched guide text governs. Both rules are prose (no formula-image issue).

Rule 4.3 (two-level): largest company capped at x%, all others at y% (x > y); excess redistributed across uncapped companies (basis unspecified — pro-rata by weight per DECISIONS entry 4); repeat until stable. API: `cap_two_level(weights, x, y) -> CapResult`.

Rule 4.5 (three-level ladder), transcribed from the guide:

- Stage 1: iteratively cap all companies at 10%.
- Stage 2: check whether "the total index weight of those companies whose individual weights exceed 5% is greater than 40%". While breached, apply sub-stages in order: 2a cap the largest at 10% (already true), 2b cap the second largest at 9%, 2c third at 8%, 2d fourth at 7%, 2e fifth at 6%, 2f sixth at 4% — after each sub-stage, redistribute and re-check the 40% condition before applying the next.
- Documented edge case (quote it in the test): "where the 40% threshold is breached we move to stage 2c even if the second largest company has not been capped" — i.e. sub-stage progression is by rank position, driven by the breach check, not by whether the previous rank was actually reduced.
- Stage 3: if still breached after 2f, repeat Stage 2.

API: `cap_three_level(weights) -> CapResult` (the ladder's levels are fixed by the rule; no parameters). "n-th largest" ranking uses the DECISIONS entry (1) tie-break: weight descending, then stable input order — add its pinning test.

Tests: hand-computed unit cases including one that exercises the edge case and one where Stage 2 must run twice (Stage 3); Hypothesis properties: final weights satisfy both the 10% individual constraint and the 5%/40% aggregate constraint (or the input was infeasible — raise `InfeasibleCapError` when the constraint set cannot be met, e.g. fewer than 8 names all huge); idempotence; convergence.

## Task 5: MSCI 10/40 and the golden fixture

`src/capengine/msci_10_40.py`, strictly TDD — and the golden test comes first, before any implementation. Fetch `corpus/MSCI_10_40_Indexes_Methodology_Aug2021.pdf` (via `tools/fetch_docs.py`) and implement from its algorithm sections and Appendices I–II. MSCI's parameters: Issuer Cap Limit 9%, Combined Cap Limit 36% (sum of issuers >4.5% capped at 36%), Cap Threshold 4.5%.

The golden fixture (Appendix worked example, 21 group entities, weights in %):

| # | Orig | Fixed | Allocated | Final |
|---|------|-------|-----------|-------|
| 1 | 12.0 | 9.0 | 9.0 | 9.0 |
| 2 | 8.7 | 9.0 | 9.0 | 9.0 |
| 3 | 8.6 | 8.6 | 8.9 | 8.2 |
| 4 | 5.5 | 5.5 | 5.7 | 5.2 |
| 5 | 4.8 | 4.8 | 5.0 | 4.6 |
| 6 | 4.7 | 4.5 | 4.5 | 4.5 |
| 7 | 4.7 | 4.5 | 4.5 | 4.5 |
| 8 | 4.5 | 4.5 | 4.5 | 4.5 |
| 9 | 4.4 | 4.5 | 4.5 | 4.5 |
| 10 | 4.3 | 4.5 | 4.5 | 4.5 |
| 11 | 4.3 | 4.5 | 4.5 | 4.5 |
| 12 | 4.2 | 4.5 | 4.5 | 4.5 |
| 13 | 4.1 | 4.5 | 4.5 | 4.5 |
| 14 | 4.0 | 4.5 | 4.5 | 4.5 |
| 15 | 3.9 | 3.9 | 4.0 | 4.3 |
| 16 | 3.0 | 3.0 | 3.1 | 3.3 |
| 17 | 3.0 | 3.0 | 3.1 | 3.3 |
| 18 | 2.9 | 2.9 | 3.0 | 3.2 |
| 19 | 2.9 | 2.9 | 3.0 | 3.2 |
| 20 | 2.9 | 2.9 | 3.0 | 3.2 |
| 21 | 2.6 | 2.6 | 2.7 | 2.9 |

Published intermediate scalars the test must also assert (from the same appendix): fixing weight = 1.4; sum of variable caps = 40.1; allocation factor = 1 + (1.4/40.1) = 1.03; sum CCL = 37.6; sum high caps = 19.6; sum low caps = 21.9; area overweight = 1.6; high caps factor = 1 − (1.6/19.6) = 0.92; low caps factor = 1 + (1.6/21.9) = 1.07; final combined-cap load = 36.0 (entities 1+2+3: 9.0+9.0+8.2). Note entity 2 *rises* to 9.0 (the Cap Pivot) — this algorithm reallocates upward as well as capping down; implement MSCI's actual pivot/reallocation procedure from the PDF, not a naive cap-and-redistribute.

Golden test asserts every column at the table's printed precision (one decimal place; use rounding, not tolerance, to compare). The fixture lives in the test file as a cited table (source comment with document title and appendix), not as a vendored document.

Also: Hypothesis properties (ICL respected; combined load ≤ 36 + tol; sums to one; convergence), and DECISIONS.md entry if MSCI's text leaves anything to choice (record what and why).

## Task 6: Rule 4.2 regulatory capping

`src/capengine/regulatory.py`, strictly TDD. The hardest task — the six-step algorithm with variant parameter table and count short-circuits.

**Source fidelity requirement:** re-run `python tools/fetch_docs.py`, then render the Capping Methodology guide's formula pages 9–11 to PNG at ~170 dpi using PyMuPDF (`pip install pymupdf` into the venv; a throwaway script is fine) and READ THE IMAGES. pypdf's text extraction of these pages mangles the 2-D equations (verified) — never implement a formula from the extracted text. The transcription below is a verified starting point; the rendered images govern.

Variant table (y = individual cap, z = aggregate cap on names > 4.5%):

| Variant | y | z | short-circuit: final after Step 1 if fewer than |
|---|---|---|---|
| UCITS | 9% | 38% | 19 companies |
| UCITS 30/18 | 30% largest, 18% rest | — | — |
| RIC | 20% | 48% | 15 |
| RIC 22.5/45 | 22.5% | 45% | 15 |
| RIC 6/45 | 6% | 45% | 21 |
| RIC 10/45 | 10% | 45% | 18 |
| RIC 10/48 | 10% | 48% | 17 |
| 40 Act | 22.5% | 22.5% | 19 |
| 40 Act 15/22.5 | 15% | 22.5% | 20 |

Algorithm (verify each step against the rendered pages):

1. **Step 1:** iteratively cap at y% (reuse the single-level engine). If the result satisfies the aggregate target, or the variant's company-count short-circuit applies, those are the final weights.
2. **Step 2:** rank by capped weight descending (tie-break per DECISIONS entry 1); select group G = the company whose cumulative weight intersects z% plus all companies above it. Weights capped at y% in Step 1 are discarded for this construction.
3. **Step 3:** intermediary weights w′ — for ≥23 companies: iteratively cap everything at 4.5%. For <23: G members get 4.5%; non-G members get `w_i / v × 4.5%` where `v = max weight outside G`; then iteratively cap at w′.
4. **Step 4:** elevate G to aggregate z% via formula E.2.1 (when the minimum uncapped weight in G, u, is < 4.5%) or E.2.2 (when u ≥ 4.5%); if any weight now exceeds y%, apply E.3.x repeatedly until none does.
5. **Step 5a (≥23):** distribute 1−z% over T = non-G names: `w_i* = (1−z%) × (w_i′/Σ_T w′ + a×d_i)` with `d_i = w_i/Σ_T w − w_i′/Σ_T w′` and `a = (1/d_h) × (0.045/(1−z%) − w_h′/Σ_T w′)`, h = highest-uncapped-weight company in T; if `d_h = 0`, skip 5a. **Step 5b (<23):** `w_i* = w_i′ + a×d_i`, `d_i = (4.5% − w_i′)/Σ_T(4.5% − w_j′)`, `a = (1−z%) − Σ_T w_i′`.
6. **Step 6:** factors `c_i = w_i*/w_i` (E.12).

API: `cap_regulatory(weights: Mapping[str, float], variant: RegulatoryVariant) -> CapResult` with the variant enum/registry carrying (y, z, short-circuit count, ≥23-branch behavior).

Tests: unit cases per branch (short-circuit fires; Step-1-suffices; full pipeline ≥23; full pipeline <23; E.3 loop engages), hand-verified where feasible; Hypothesis properties per variant: individual ≤ y + tol, aggregate of names > 4.5% ≤ z + tol, sums to one, idempotence, convergence, factors valid.

**Smoke test (approximate, documented):** Russell Top 200 Growth, US close 28 Jun 2024, RIC variant (y=20, z=48). Disclosed uncapped weights: Microsoft 13.2, Apple 12.2, Nvidia 11.7, Amazon 6.9, Alphabet 8.0 (A 4.3 + C 3.7, combined per §3.2.1); disclosed RIC-capped: 11.8, 11.0, 10.7, 6.5, 7.6 (4.1+3.5); disclosed aggregate of >5% names: 52.0 → 47.6. The full universe is undisclosed: construct the residual (100 − 52.0 = 48.0) as N synthetic names in a plausible decaying distribution all below 4.5, run the engine, assert the five disclosed outputs within ±0.15pp. If no reasonable residual construction hits tolerance, report DONE_WITH_CONCERNS with the best deviation achieved — the controller adjudicates (it may become a reconcile-tier check instead).

**Side check:** fetch the FTSE Global Factor Index Series ground rules and search for the reported "loop 100 times before relaxation" precedent; add the citation to DECISIONS entry (3) if real, or mark the guard as our own choice if not.

## Task 7: Nareit capped engine and the reconciliation harness

Two parts, strictly TDD for all engine and computation logic.

### `src/capengine/nareit.py`

Implement Appendix C of `corpus/ftse-nareit-us-real-estate-capped-index-series-ground-rules.pdf` (fetch and read it — the controller transcription is a starting point; the PDF governs):

- Stage 1: reserve-list additions capped at 3%, combined ≤ 30% (API takes `reserve_list: set[str] = frozenset()`; empty in reconciliation).
- Stage 2: cap any company > 22.5% at 22.5%.
- Stage 3: re-rank; find the highest-ranked company whose accumulated weight exceeds 45% — it and all above it form the top capping group. If the group's lowest member < 5%, stop. Else proportionately cap the group's uncapped members so the group aggregates to 45%; members already capped at 22.5% are not capped further; any member driven below 4.5% is set to 4.5%.
- Stage 4: remaining companies > 4.5% outside the group handling per the PDF's residual stage.
- The PDF's footnote "more than two companies require 22.5% capping → top capping weight will be revaluated" is undefined — DECISIONS.md entry with your documented choice.

### `src/capengine/lines.py`

`combine_lines(weights: Mapping[str, float], line_map: Mapping[str, str]) -> dict[str, float]` — sums share-line weights into company weights (guide §3.2.1); trivial but TDD'd.

### `tools/reconcile.py`

Offline computation over `data/fixtures/` (downloaded via `tools/fetch_holdings.py --fixtures`; the tool itself never fetches). For each review date (2025-12-22, 2026-03-23, 2026-06-22):

1. **Constraint satisfaction:** parse REZ and REM holdings; check 22.5% individual and 45% aggregate constraints; report each breach magnitude as price-drift (holdings are 1 trading day past the effective date) — quantified, not hand-waved.
2. **Factor recovery:** REZ constituents ⊂ USRT. Build the proxy uncapped vector: USRT weights restricted to REZ names, renormalized. Implied fund factors = REZ_w / proxy_w (per name). Run `cap_nareit` on the proxy vector; compare engine factors to implied factors: report the common-factor value, per-name deviations, and significant-figure agreement. Target: 4 significant figures on the uncapped cluster.
3. **WELL anomaly:** the largest name (WELL) sits above the uncapped cluster constant on some dates — pure capping cannot produce that. Test hypotheses you can compute (line combination? renormalization basis? drift?), and write up what you find — explained or honestly unresolved.
4. Write `docs/reconciliation.md`: tables per date, the recovered factors, deviations, anomaly findings. These numbers become README claims — measured only.

Unit-test the computation helpers (proxy construction, factor comparison, sig-fig agreement) offline with small synthetic fixtures. The tool run itself against real fixtures is executed and its output committed as `docs/reconciliation.md`.

## Task 8: README, registry, DECISIONS polish

1. `src/capengine/schemes.py`: finalize the named-scheme registry mapping index families to engines/parameters — at minimum: `FTSE_UCITS` (regulatory, 9/38), `RIC` (20/48), `40_ACT` (22.5/22.5), `NAREIT_CAPPED` (22.5/5/45/4.5), `MSCI_10_40` (9/36/4.5), `SINGLE_10` (Rule 4.4, 10%), plus doc references. TDD: registry lookup tests.
2. `README.md`: what CapEngine is; the constraint-is-law/algorithm-is-design framing; how to run; the validation story with the *measured* numbers pulled from `docs/reconciliation.md` and the golden-fixture status; the licensing note (corpus fetched, never vendored); honest limitations (WELL anomaly status, no UCITS-family real-data validation, smoke-test approximation).
3. `docs/DECISIONS.md`: every entry has its pinning test named; no *pending* rows remain.
4. `docs/log.md` final entry. All gates green: ruff, mypy --strict, full pytest.
