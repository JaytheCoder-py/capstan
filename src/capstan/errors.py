"""Exceptions raised by the capping engines.

Kept separate from the engine modules so that every engine — single-level,
two-level, three-level, regulatory — raises from one vocabulary, and a
caller can catch ``CappingError`` without importing whichever engine it
happened to call.
"""


class CappingError(Exception):
    """Base class for capping-engine failures."""


class CappingInputError(CappingError):
    """The weight vector or scheme parameter is not something to cap.

    Distinct from ``InfeasibleCapError``: that one means a well-formed
    request that cannot be satisfied, this one means the request never made
    sense — an empty universe, a non-positive weight, a cap outside
    ``(0, 1]``, or weights that are not a normalised distribution.
    """


class InfeasibleCapError(CappingError):
    """The requested cap cannot be satisfied by the given constituents.

    ``n`` companies capped at ``y`` can account for at most ``n * y`` of the
    index, so a cap below ``1 / n`` leaves weight with nowhere to go.  This
    is a scheme/universe mismatch, not a numerical failure.
    """


class ConvergenceError(CappingError):
    """A capping loop hit ``MAX_ITERATIONS`` without settling.

    The published rules say only "repeated until no company weight exceeds
    y%", so the iteration bound is ours (DECISIONS.md §3).  Reaching it
    means the loop would otherwise have returned weights that still breach
    the cap, which is worth an exception rather than a silent near-miss.
    """
