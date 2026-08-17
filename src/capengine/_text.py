"""Message formatting shared by the invariants and the capping engines.

A capping run reports on constituents by name, in exception messages, in
invariant violations, and in trace lines.  A real index has thousands of
them, so every one of those places needs the same truncation rule; keeping
it here stops the engines and the checkers from drifting apart, and avoids
an import cycle between ``invariants`` (which the engines import) and the
engines' own shared internals.
"""

from collections.abc import Sequence
from typing import Final

#: How many names a message lists before it switches to a count.  A
#: malformed upstream vector can have thousands of offending rows, and a
#: multi-kilobyte message buries its own diagnosis.
NAMES_IN_MESSAGE: Final = 8


def summarise_names(names: Sequence[str]) -> str:
    """Render a name list for a message, truncating a long one."""
    if len(names) <= NAMES_IN_MESSAGE:
        return ", ".join(names)
    listed = ", ".join(names[:NAMES_IN_MESSAGE])
    return f"{listed}, ... ({len(names)} names in total)"
