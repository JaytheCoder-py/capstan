"""Shared numeric constants and result/scheme types for capping engines.

No engine logic lives here — this module is the single source of truth for
the numeric guards (``EPS``, ``MAX_ITERATIONS``) and the data types every
engine consumes (``CapScheme``) and produces (``CapResult``).
"""

from dataclasses import dataclass
from typing import Final

EPS: Final = 1e-12
MAX_ITERATIONS: Final = 100


@dataclass(frozen=True)
class CapScheme:
    """Parameters describing a capping scheme.

    ``group_threshold``, ``group_cap``, and ``residual_cap`` are ``None``
    for schemes that have no group/aggregate stage (e.g. single-level
    capping).
    """

    individual_cap: float
    group_threshold: float | None
    group_cap: float | None
    residual_cap: float | None


@dataclass(frozen=True)
class CapResult:
    """The output of a capping engine run."""

    weights: dict[str, float]
    factors: dict[str, float]
    iterations: int
    trace: list[str]
