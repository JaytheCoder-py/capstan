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

The same rule applies **inside** the narrative functions.  An f-string is only
safe in its interpolated parts; its literal halves are ordinary prose and can
carry a typed figure exactly like a constant can.  A first version of this
guard checked only module-level constants and was probed false on precisely
that gap, so it now walks every string literal inside every `note_*` function
as well.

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
    r"(?m)^\s*\d+\.\s",  # markdown ordered-list markers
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


def _prose_literals(node: ast.AST) -> list[str]:
    """String literals under ``node`` that are prose a reader will see.

    Deliberately *not* ``ast.walk``: a format specifier like ``:.3f`` is a
    ``JoinedStr`` too, and its digits are precision, not measurement.  Walking
    blindly reports every one of them and buries the real hits, so the
    recursion skips ``FormattedValue.format_spec`` and keeps everything else.
    """
    literals: list[str] = []
    if isinstance(node, ast.FormattedValue):
        # The value is expression, not prose; the spec is formatting.
        return literals
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        literals.append(node.value)
        return literals
    for child in ast.iter_child_nodes(node):
        literals.extend(_prose_literals(child))
    return literals


def narrative_function_literals() -> dict[str, list[str]]:
    """Every string literal inside a ``note_*`` function, by function name.

    Both plain strings and the literal segments of f-strings: an f-string
    protects only what it interpolates, and the prose between the placeholders
    is exactly as capable of carrying a typed figure as a constant is.
    """
    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    found: dict[str, list[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or not node.name.startswith(
            "note_"
        ):
            continue
        found[node.name] = _prose_literals(node)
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


def test_no_narrative_function_literal_states_a_number() -> None:
    """The same rule, inside the functions that interpolate.

    This is the half a first version of this guard missed, and it is the
    larger half: most of the document's prose lives in ``note_*`` functions,
    so a guard checking only module constants was checking the smaller surface
    while the document header claimed it checked everything.
    """
    offenders: dict[str, list[str]] = {}
    for name, literals in narrative_function_literals().items():
        numbers = [
            number
            for literal in literals
            for number in re.findall(r"\d[\d.,]*", strip_citations(literal))
        ]
        if numbers:
            offenders[name] = numbers
    assert not offenders, (
        "these narrative functions contain typed numerals in their literal "
        "text: "
        + "; ".join(
            f"{name} -> {', '.join(numbers)}"
            for name, numbers in sorted(offenders.items())
        )
        + ". Interpolate the value instead; an f-string protects only the "
        "parts inside the braces."
    )


def test_the_guard_covers_where_the_prose_actually_lives() -> None:
    """The guard must not check a rump while the header claims coverage."""
    functions = narrative_function_literals()
    assert len(functions) >= 5, f"only found {sorted(functions)}"
    assert sum(len(bodies) for bodies in functions.values()) > 20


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
    unrendered = [
        key
        for key in registry
        if f'SECTIONS["{key}"]' not in source
        and f"SECTIONS['{key}']" not in source
    ]
    assert not unrendered, (
        f"section(s) {sorted(unrendered)} are registered but never referenced; "
        "the registry and the document disagree"
    )
    assert sorted(registry.values()) == list(range(1, len(registry) + 1)), (
        f"section numbers are not a contiguous run from 1: {registry}"
    )

    # Any literal "section N" left in the source is a hardcoded pointer.
    literals = re.findall(r"section (\d+)", source, flags=re.IGNORECASE)
    assert not literals, (
        f"hardcoded section number(s) {sorted(set(literals))} in reconcile.py; "
        "interpolate from SECTIONS instead"
    )
