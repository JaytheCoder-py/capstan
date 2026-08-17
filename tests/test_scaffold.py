"""Smoke test proving the package, toolchain, and test harness all run."""

import capengine
from capengine.schemes import CapResult, CapScheme


def test_scaffold_imports_and_constructs() -> None:
    assert capengine.__version__ == "0.1.0"

    scheme = CapScheme(
        individual_cap=0.10,
        group_threshold=None,
        group_cap=None,
        residual_cap=None,
    )
    assert scheme.individual_cap == 0.10

    result = CapResult(
        weights={"A": 0.5, "B": 0.5},
        factors={"A": 1.0, "B": 1.0},
        iterations=0,
        trace=[],
    )
    assert result.weights == {"A": 0.5, "B": 0.5}
