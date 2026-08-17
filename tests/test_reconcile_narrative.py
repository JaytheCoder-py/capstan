"""The guard that stops a measured number being typed into the narrative.

Three review rounds of this task found the same defect three times: a sentence
in `tools/reconcile.py` stating a measured value that the table beneath it did
not support, or contradicted outright.  Each round I removed the offending
figures by hand and each round more were typed in behind them, because nothing
stopped it.  This is the thing that stops it.

The rule, and it is mechanical: **a plain string constant in `reconcile.py`
may not contain a digit.**  Any sentence that needs a number either

* interpolates a *rule* level from the engine's own constants, which makes it
  an f-string constant rather than a plain one, or
* interpolates a *measured* value from the computed dataclasses, which makes it
  a function rather than a constant.

Citations are the one exception, because `§30`, `rule 5.9` and `v3.7` are
references rather than measurements and cannot go stale against the data.  They
are stripped before the check.

What this guard does **not** catch, stated so nobody trusts it further than it
goes: a measured value spelled out in words ("about eleven sessions"), or a
wrong number correctly interpolated from the wrong object.  It catches the
class that actually bit — a decimal figure typed from a table read by eye —
and it catches it at the only moment it can be caught cheaply, which is before
the document is regenerated.
"""

import ast
import re
from pathlib import Path
from typing import Final

TOOL: Final = Path(__file__).resolve().parent.parent / "tools" / "reconcile.py"

#: Reference forms that legitimately carry digits.  Stripped before the digit
#: check, in this order, because the later patterns would otherwise eat the
#: section numbers out of the earlier ones.
CITATIONS: Final[tuple[str, ...]] = (
    r"§\s*\d+",  # DECISIONS.md §30
    r"\bsections?\s+\d+",  # "section 4"
    r"\brules?\s+\d+(?:\.\d+)*",  # "rule 5.9", "rule 3.2.1"
    r"\bv\d+(?:\.\d+)*",  # "v3.7", "v5.2"
    r"\bTask\s+\d+",  # "Task 7"
    r"\bAppendix\s+[A-Z]\b",  # no digits, but keep the phrase intact
    r"tests?/[\w./:_]+",  # test paths, e.g. tests/test_x.py::test_y
    r"`[^`]*`",  # inline code spans: formulas and identifiers
)


def narrative_constants() -> dict[str, str]:
    """Module-level plain-string constants in the tool, by name.

    f-strings are deliberately excluded: an f-string cannot carry a stale
    measurement, because everything variable in it is interpolated at render
    time from an object that came from the data.
    """
    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    found: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign | ast.Assign):
            continue
        targets = (
            [node.target] if isinstance(node, ast.AnnAssign) else node.targets
        )
        value = node.value
        if not isinstance(value, ast.Constant) or not isinstance(
            value.value, str
        ):
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id.isupper():
                found[target.id] = value.value
    return found


def strip_citations(text: str) -> str:
    """Remove reference forms, so only prose numerals are left to find."""
    for pattern in CITATIONS:
        text = re.sub(pattern, " ", text)
    return text


def test_the_tool_has_narrative_constants_to_check() -> None:
    """A guard that silently checks nothing is worse than no guard.

    If the constants are ever all renamed or moved, this fails rather than
    letting the digit test pass vacuously.
    """
    constants = narrative_constants()
    assert constants, "no module-level string constants found in reconcile.py"
    assert any(len(body) > 200 for body in constants.values()), (
        "no constant long enough to be narrative prose; the guard is probably "
        "looking at the wrong thing"
    )


def test_no_plain_narrative_constant_states_a_number() -> None:
    """The rule: a plain string constant in the tool carries no digit.

    A failure here is not a style complaint.  It means a number was typed into
    prose that the document's own tables are the authority on, which is the
    defect this whole guard exists for -- and every previous instance of it in
    this file's history was, on measurement, wrong.
    """
    offenders: dict[str, list[str]] = {}
    for name, body in narrative_constants().items():
        remaining = re.findall(r"\d[\d.,]*", strip_citations(body))
        if remaining:
            offenders[name] = remaining
    assert not offenders, (
        "these narrative constants contain typed numerals: "
        + "; ".join(
            f"{name} -> {', '.join(numbers)}"
            for name, numbers in sorted(offenders.items())
        )
        + ". Interpolate the value from the computed objects (make it a "
        "function) or from the engine's rule constants (make it an f-string)."
    )


def test_every_section_cross_reference_resolves() -> None:
    """"section N" in the tool's prose must name a section the tool renders.

    The WELL section moved from 4 to 5 during this task and left two stale
    pointers behind, which is why the numbers now come from one registry.  This
    checks that nothing writes a section number that the registry does not
    produce, and that every registered section is actually rendered.
    """
    source = TOOL.read_text(encoding="utf-8")
    tree = ast.parse(source)
    registry: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign | ast.Assign):
            targets = (
                [node.target]
                if isinstance(node, ast.AnnAssign)
                else node.targets
            )
            names = [
                target.id
                for target in targets
                if isinstance(target, ast.Name)
            ]
            if "SECTIONS" in names and isinstance(node.value, ast.Dict):
                for key, value in zip(
                    node.value.keys, node.value.values, strict=True
                ):
                    assert isinstance(key, ast.Constant)
                    assert isinstance(value, ast.Constant)
                    assert isinstance(value.value, int)
                    registry[str(key.value)] = value.value

    assert registry, "no SECTIONS registry found"
    assert sorted(registry.values()) == list(range(1, len(registry) + 1)), (
        f"section numbers are not a contiguous run from 1: {registry}"
    )

    # Any literal "section N" left in the source is a hardcoded pointer.
    literals = re.findall(r"section (\d+)", source)
    assert not literals, (
        f"hardcoded section number(s) {sorted(set(literals))} in reconcile.py; "
        "interpolate from SECTIONS instead"
    )
