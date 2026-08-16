# capstan

An implementation of FTSE Russell's published **index weight-capping methodologies** as a
pure, property-tested Python engine.

Capping is the point where an index methodology stops being a description and becomes
arithmetic: a document says "no company above 10%, and companies above 5% no more than 40%
in aggregate", and something has to turn that into a set of capping factors that actually
satisfies it. The published rules fix the *constraint*; they leave a surprising amount of
the *algorithm* to the provider. This package implements the arithmetic, and documents
every place the spec was ambiguous alongside the test that pins the choice.

```bash
uv sync
uv run pytest              # 198 tests, no network
uv run mypy --strict       # clean on src, tests and tools
uv run ruff check .
```

Judgement calls: [`docs/DECISIONS.md`](docs/DECISIONS.md) · build plan:
[`docs/plans/`](docs/plans/) · what was tried and what failed:
[`docs/log.md`](docs/log.md)

---

## What is implemented

Against the FTSE Russell *Capping Methodology* guide **v5.2 (June 2026)**:

| Rule | What it does | Module | Status |
|---|---|---|---|
| **4.4** single-level | One cap `y%`, applied iteratively until no company breaches it | [`single_level.py`](src/capstan/single_level.py) | done, property-tested |
| **4.3** two-level | Largest company capped at `x%`, all others at `y%`, excess redistributed to uncapped names, repeated to convergence | [`two_level.py`](src/capstan/two_level.py) | done, property-tested |
| **4.5** three-level | Stage 1 at 10%, then a ladder over rank positions (10/9/8/7/6, tail at 4%), then a re-test stage | [`three_level.py`](src/capstan/three_level.py) | done, property-tested |
| **4.2** regulatory | UCITS 9/4.5/38, RIC 20/48 and variants, 40 Act 22.5/22.5 | — | **not yet built** |

Supporting pieces: [`holdings.py`](src/capstan/holdings.py) parses published iShares
holdings CSV exports (variable preamble depth, per-fund header width, trailing
disclaimer); [`invariants.py`](src/capstan/invariants.py) holds the postconditions every
engine's output must satisfy, as pure functions returning violation messages so the same
checks serve unit tests, Hypothesis properties, and a future runtime audit;
[`tools/`](tools/) fetches the specs and holdings files on demand.

## Where the validation actually stands

The build plan defines three tiers of validation. Being straight about which are live:

| Tier | What it proves | Status |
|---|---|---|
| **Properties** (Hypothesis) | Weights sum to 1; no cap breached; factors ∈ (0,1]; idempotence; uncapped proportions preserved where the rule implies it; convergence inside the iteration guard | **live** for all three engines |
| **Golden (exact)** | MSCI's published 10/40 worked example — 21 rows and every intermediate scalar, matched at printed precision. FTSE Russell publishes no worked examples, so this is the only executable public ground truth. | **not yet built** |
| **Real-data reconciliation** | Recover the capping factors actually applied by iShares REZ and REM (FTSE Nareit capped indexes) at quarterly review dates, using USRT as an approximate uncapped proxy | **not yet built** |

So: the engines are proven *self-consistent and constraint-satisfying* over generated
inputs, and not yet proven to agree with a published capped index. Nothing in this README
claims otherwise, and no measured reconciliation number exists to quote yet.

## Design commitments

- **Engines are pure.** No I/O, no global mutation. Network access lives only in
  `tools/`; no test opens a socket.
- **One source of numeric truth.** `EPS = 1e-12`, `MAX_ITERATIONS = 100`, strict `>` for
  breach comparisons, float64 — defined once in
  [`schemes.py`](src/capstan/schemes.py) and imported everywhere.
- **Deterministic tie-breaks.** Weight descending, then stable input order — because
  "the largest company" and "the n-th largest" are load-bearing phrases in rules 4.3 and
  4.5, and ties decide which name gets pinned.
- **Every ambiguity is a documented decision.** Eleven entries in
  [`DECISIONS.md`](docs/DECISIONS.md), each with the citation and the test that locks the
  choice in — e.g. whether `>` or `≥` applies at the cap boundary, whether rule 4.5's
  sub-stage 2f iterates, and what stage 3 re-tests.

## Licensing — why there is no corpus in this repo

The methodology PDFs this engine implements are free to download but not free to
redistribute; LSEG's terms bar reproduction, including storage in a retrieval system, and
MSCI's do likewise. So `corpus/` and `data/` are gitignored and **no specification PDF or
downloaded holdings file is ever committed**. `tools/fetch_docs.py` and
`tools/fetch_holdings.py` re-create them from the publishers on demand. The only data in
the repo is a handful of short holdings excerpts under `tests/fixtures/`, kept small
enough to serve as format fixtures.

## Scope

Capping only — no eligibility screening, free-float adjustment, corporate actions or
review scheduling. The engine imports with zero agent, network or LLM dependencies, which
is deliberate: a ground-rules question-answering agent is planned as a later layer in this
repo, and it will import this package as its calculation tool rather than the other way
round.

## Status

In progress. Rules 4.3, 4.4 and 4.5 are built and property-tested; rule 4.2 regulatory
capping, the MSCI golden fixture, and real-data reconciliation are the next tasks. The
build plan in [`docs/plans/`](docs/plans/) carries the full task list and the definition
of done.
