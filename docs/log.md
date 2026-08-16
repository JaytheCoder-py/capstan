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
