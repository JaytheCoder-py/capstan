"""Make the ``tools/`` helper modules importable from the test suite.

The fetch tools are standalone scripts, not part of the installed package, so
``tools/`` is not on ``sys.path`` by default.  Adding it here lets tests import
``fetch_lib`` under the same module name the scripts use.
"""

import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
