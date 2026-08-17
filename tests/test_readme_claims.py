"""The README makes measured claims. Pin them to the artifacts.

`docs/reconciliation.md` is generated and guarded — `test_reconcile_narrative`
fails if a measured numeral is typed into the tool's prose.  The README has no
such generator: it is written by hand, and by the end of this build it carried
three claims that had become false without anything going red.  It said the
idempotence property was "live for all three engines" after rule 4.5 had been
*proven* non-idempotent (DECISIONS.md §12); it said the real-data
reconciliation was "not yet built" and that "no measured reconciliation number
exists to quote yet", with `docs/reconciliation.md` committed beside it.  All
three were true when written.  They drifted, and drift is indistinguishable
from invention to a reader.

This module is the README's guard, in the same spirit and with the same
limits: it checks the numbers against the artifacts they are sourced from, not
the reasoning that surrounds them.  What it can catch is a figure that no
longer matches `docs/reconciliation.md`, a test count that has fallen behind
the suite, an engine table missing a module, and the specific phrases that were
wrong before.  What it cannot catch is a correct number in a sentence that
misdescribes it — the same hole the reconciliation's own guard has, and the
reason for the row-by-row reading that produced the current text.

Everything here is offline.  The one subprocess is a `pytest --collect-only`
in this repository.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

from capstan.schemes import registry

REPO = Path(__file__).resolve().parent.parent
README = REPO / "README.md"
RECONCILIATION = REPO / "docs" / "reconciliation.md"
DECISIONS = REPO / "docs" / "DECISIONS.md"
SOURCE = REPO / "src" / "capstan"
TESTS = REPO / "tests"


@pytest.fixture(scope="module")
def readme() -> str:
    return README.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def reconciliation() -> str:
    return RECONCILIATION.read_text(encoding="utf-8")


def defined_test_count() -> int:
    """Test *functions* defined under `tests/`, which is a lower bound."""
    return sum(
        len(re.findall(r"^def test_", path.read_text(encoding="utf-8"), re.MULTILINE))
        for path in TESTS.glob("test_*.py")
    )


def collected_test_count() -> int | None:
    """What `pytest --collect-only` says, or `None` if it cannot be run.

    A subprocess rather than an in-process collection: re-entering the
    running session's collector to count it is a good way to measure
    something other than what CI measures.  `--collect-only` executes no
    test, so the inner run cannot recurse into this one.
    """
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "--collect-only",
                "-q",
                "-p",
                "no:cacheprovider",
            ],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - environment
        return None
    match = re.search(r"(\d+) tests? collected", completed.stdout)
    return int(match.group(1)) if match else None


def claimed_test_count(readme: str) -> int:
    """The count the quickstart advertises."""
    match = re.search(r"uv run pytest\s+#\s*([\d,]+) tests", readme)
    assert match, "the README quickstart no longer states a test count"
    return int(match.group(1).replace(",", ""))


def test_the_claimed_test_count_is_the_collected_one(readme: str) -> None:
    """Exact, because the collection is cheap and reproducible offline."""
    collected = collected_test_count()
    if collected is None:  # pragma: no cover - environment
        pytest.skip("pytest --collect-only could not be run in a subprocess")
    assert claimed_test_count(readme) == collected


def test_the_claimed_test_count_is_not_below_what_is_defined(readme: str) -> None:
    """The floor, for any environment where the subprocess above is skipped.

    Parametrised cases put the collected count above the number of test
    functions, so this direction is the one that can be asserted without
    running anything — and it is the direction the claim decays in.
    """
    assert claimed_test_count(readme) >= defined_test_count()


# --------------------------------------------------------------------------
# Measured figures: every one is quoted from a committed artifact
# --------------------------------------------------------------------------


def sourced_figures(readme: str) -> list[tuple[str, str]]:
    """`(value, source)` for every row of a table whose last cell cites a doc.

    The README's results tables carry the artifact in their final column, so
    the figures can be checked without the test needing to know what any of
    them mean.  Values are wrapped in backticks to mark them as quotations
    rather than prose.
    """
    figures: list[tuple[str, str]] = []
    for line in readme.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 2 or "reconciliation.md" not in cells[-1]:
            continue
        figures.extend(
            (value, cells[-1])
            for cell in cells[:-1]
            for value in re.findall(r"`([^`]+)`", cell)
        )
    return figures


def test_the_readme_quotes_figures_from_the_reconciliation(readme: str) -> None:
    """There is something to check, before checking it.

    A regression that dropped the results table would otherwise leave the
    test below asserting over an empty list and passing.
    """
    assert len(sourced_figures(readme)) >= 10


def test_every_figure_sourced_to_the_reconciliation_appears_in_it(
    readme: str, reconciliation: str
) -> None:
    """The document is generated; the README is not. So the README is checked.

    Verbatim, character for character, because both sides print to a fixed
    number of decimal places and a "close enough" comparison here would
    re-open exactly the gap this file exists to close.
    """
    missing = [
        (value, source)
        for value, source in sourced_figures(readme)
        if value not in reconciliation
    ]
    assert not missing, (
        f"{len(missing)} figure(s) sourced to docs/reconciliation.md do not "
        f"appear in it: {missing}"
    )


def rebuild_deviations(reconciliation: str) -> list[float]:
    """Every `vs limit` cell of section 3's rebuild tables, in pp.

    Those tables are the ones with a `rebuilt (corrected)` column, which is
    what makes them findable without depending on the surrounding prose.
    """
    deviations: list[float] = []
    for line in reconciliation.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 6 or not line.startswith("|"):
            continue
        match = re.fullmatch(r"([+-]\d+\.\d+) pp", cells[4])
        if match and cells[5] in {"within", "breach"}:
            deviations.append(abs(float(match.group(1))))
    return deviations


def test_the_rebuild_bound_the_readme_states_holds_in_the_document(
    readme: str, reconciliation: str
) -> None:
    """The README rounds the rebuild's worst miss up to a stated bound.

    That bound is not a quotation, so it cannot be checked by string
    matching; it is recomputed here from the same tables the sentence
    describes.  Ten rows across three reviews, and the claim is that all of
    them land inside it.
    """
    match = re.search(r"within ([\d.]+) pp of (?:its|their) limit", readme)
    assert match, "the README no longer states a bound on the rebuilt index"
    bound = float(match.group(1))
    deviations = rebuild_deviations(reconciliation)

    assert len(deviations) == 10, deviations
    assert max(deviations) <= bound
    # And the bound is not vacuous: a README that inflated it to "within
    # 5 pp" would be true and useless.
    assert bound <= 2 * max(deviations)


# --------------------------------------------------------------------------
# The claims that were wrong before
# --------------------------------------------------------------------------


def test_no_section_is_advertised_as_unbuilt(readme: str) -> None:
    """Rule 4.2, the golden fixture and the reconciliation all exist now."""
    for phrase in ("not yet built", "no measured reconciliation number"):
        assert phrase not in readme.lower(), phrase


def test_idempotence_is_not_claimed_for_the_engine_that_lacks_it(
    readme: str,
) -> None:
    """DECISIONS.md §12: rule 4.5's output need not be a fixpoint of rule 4.5.

    The README claimed idempotence "live for all three engines" for four
    tasks after that was measured false.  Any sentence here that mentions
    idempotence has to name the exception, and the property suite has to
    agree that the exception is real: the three-level properties assert
    constraint preservation across a re-run, not equality.
    """
    assert "idempot" in readme.lower(), "the README no longer discusses idempotence"
    for paragraph in readme.split("\n\n"):
        if "idempot" in paragraph.lower():
            assert "4.5" in paragraph, paragraph

    properties = (TESTS / "test_three_level_properties.py").read_text(encoding="utf-8")
    assert "def test_re_running_preserves_both_published_constraints" in properties
    assert "def test_capping_is_idempotent" not in properties


def test_every_decisions_entry_is_pinned(readme: str) -> None:
    """The README says every judgement call carries a test. It has to.

    Both halves are checked: no entry left pending, and the count the
    README quotes is the number of entries the ledger actually holds.
    """
    decisions = DECISIONS.read_text(encoding="utf-8")
    entries = re.findall(r"^## (\d+)\. ", decisions, re.MULTILINE)

    assert "*pending*" not in decisions
    assert [int(number) for number in entries] == list(range(1, len(entries) + 1))

    match = re.search(r"(\w+|\d+) entries in\s*\n?\s*\[`DECISIONS", readme)
    assert match, "the README no longer states how many decisions are recorded"
    assert match.group(1) == str(len(entries))


# --------------------------------------------------------------------------
# The engine table
# --------------------------------------------------------------------------


def test_the_engine_table_names_every_engine_module(readme: str) -> None:
    """A seventh engine, or a deleted one, must not leave the table alone."""
    modules = {
        path.stem
        for path in SOURCE.glob("*.py")
        if not path.stem.startswith("_")
        and re.search(r"^def cap_", path.read_text(encoding="utf-8"), re.MULTILINE)
    }
    named = set(re.findall(r"src/capstan/(\w+)\.py", readme))

    assert modules <= named, modules - named


def test_the_registry_keys_the_readme_shows_exist(readme: str) -> None:
    """The quickstart calls a scheme by name; the name has to resolve."""
    shown = set(re.findall(r'scheme\("([A-Z0-9_]+)"\)', readme))

    assert shown, "the README no longer shows a registry lookup"
    assert shown <= set(registry()), shown - set(registry())


def test_the_golden_fixture_size_the_readme_quotes_is_the_fixtures_size(
    readme: str,
) -> None:
    """21 rows and 3 published columns, counted from the fixture itself.

    Read out of the test module's source rather than imported from it: the
    fixture is a literal table and `tests/` is not an importable package,
    so parsing it keeps this file from needing either to be true.
    """
    body = (TESTS / "test_msci_10_40.py").read_text(encoding="utf-8")
    opening = body.index("GOLDEN_TABLE = (")
    table = body[opening : body.index("\n)", opening)]
    rows = re.findall(r"\(([\d.,\s]+)\)", table)

    assert len(rows) == 21, len(rows)
    # Four columns are printed; the first is the appendix's input, so three
    # of them are results this engine has to reproduce.
    cells = len(rows) * (len(rows[0].split(",")) - 1)
    match = re.search(r"(\d+) cells", readme)
    assert match, "the README no longer states the golden fixture's size"
    assert int(match.group(1)) == cells

    scalars = re.search(r"(\d+) (?:published )?scalars", readme)
    assert scalars, "the README no longer states a published-scalar count"
    start = body.index("def test_the_worked_example_reproduces_every_published_scalar")
    end = body.index("\ndef ", start + 1)
    asserted = len(re.findall(r"^    assert ", body[start:end], re.MULTILINE))
    assert asserted >= int(scalars.group(1))


def test_the_frequencies_the_readme_quotes_are_the_ledgers(readme: str) -> None:
    """The two "how often does this happen" claims come from DECISIONS.md.

    They sit in prose rather than in a sourced table, so they are checked
    here instead: §25's breach census for rule 4.2 and §12's for rule 4.5.
    A figure the README states and the ledger does not is either a typo or
    a measurement nobody recorded, and both should turn CI red.
    """
    decisions = DECISIONS.read_text(encoding="utf-8")
    for figure in ("32,000", "191", "3,803", "3.8e-3"):
        assert figure in decisions, figure
        assert figure in readme, figure


def test_the_iteration_bound_the_limitations_quote_is_the_measured_one(
    readme: str,
) -> None:
    """The parked MAX_ITERATIONS finding, quoted from DECISIONS.md §3."""
    decisions = DECISIONS.read_text(encoding="utf-8")
    quoted = re.search(
        r"\*\*(\d+)\*\* rounds at\s*\n?\s*n=(\d+) and \*\*(\d+)\*\* at n=(\d+)",
        decisions,
    )
    assert quoted, "DECISIONS.md §3 no longer states the measured headroom"

    for value in quoted.groups():
        assert value in readme, value
