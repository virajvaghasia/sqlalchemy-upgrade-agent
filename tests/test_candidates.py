"""A pattern that already fails on plain 1.4 is not something 2.0 broke.

WHY THIS EXISTS

`candidates.py` ran every pattern on plain 1.4 but kept only the warnings and threw
the outcome away (`warned, _ = run()`). Three patterns that raise on 1.4.52 itself
were therefore reported as "SILENT to the sweep", which reads as "only 2.0 rejects
this", and went into BREAKAGES.md as entries 11, 16 and 19. `verify_2_0.py` could not
catch it: it runs only on 2.0, where they do fail. `migration.py` had the same line.

The expected set is measured here by running each pattern, not typed in.
"""

import os
import pathlib
import re
import subprocess
import sys

import pytest

from experiments.sqlalchemy_1_4_vs_2_0 import patterns

PACKAGE = "experiments.sqlalchemy_1_4_vs_2_0"
ALREADY_BROKEN = "already fails on 1.4"


def fails_on_plain_1_4(case) -> bool:
    engine, session = patterns.fixture()
    try:
        case(engine, session)
        return False
    except Exception:
        return True
    finally:
        session.close()


def report(module: str, **env: str) -> list[str]:
    done = subprocess.run(
        [sys.executable, "-m", f"{PACKAGE}.{module}"],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
        env={**os.environ, **env},
    )
    return done.stdout.splitlines()


def row(lines: list[str], label: str) -> str:
    return next(ln for ln in lines if ln.startswith(f"  {label} "))


@pytest.fixture(scope="module")
def candidates_report() -> list[str]:
    return report("candidates")


@pytest.mark.filterwarnings("ignore")
def test_candidates_labels_exactly_the_patterns_that_fail_on_1_4(candidates_report):
    broken = {label for _g, label, _s, case in patterns.all_cases() if fails_on_plain_1_4(case)}
    assert broken, "no pattern fails on plain 1.4, so this test would prove nothing"
    labelled = {
        label for _g, label, _s, _c in patterns.all_cases() if row(candidates_report, label).endswith(ALREADY_BROKEN)
    }
    assert labelled == broken


@pytest.mark.filterwarnings("ignore")
def test_candidate_count_leaves_out_patterns_that_fail_on_1_4(candidates_report):
    rejected = ("not a breakage (works in 2.0)", ALREADY_BROKEN)
    kept = sum(not row(candidates_report, label).endswith(rejected) for _g, label, _s, _c in patterns.all_cases())
    assert any(ln.startswith(f"  {kept} candidates worth testing") for ln in candidates_report)
    assert not any(
        fails_on_plain_1_4(case)
        for _g, label, _s, case in patterns.all_cases()
        if not row(candidates_report, label).endswith(rejected)
    )


def test_migration_table_shows_what_plain_1_4_does(tmp_path):
    # migration.py reads the seeded database, which a fresh clone does not have
    url = f"sqlite:///{tmp_path / 'issues.db'}"
    report("seed", DATABASE_URL=url)
    lines = report("migration", DATABASE_URL=url)

    def plain_1_4(label: str) -> str:
        _label, _warned, plain, _future = re.split(r"\s{2,}", row(lines, label).strip())
        return plain

    assert plain_1_4("engine.table_names()") == "ok"
    assert plain_1_4("Query.filter('raw string')") == "ArgumentError"
    assert plain_1_4("Row attr access, no .scalars()") == "AttributeError"


@pytest.mark.filterwarnings("ignore")
@pytest.mark.parametrize("change", patterns.SILENT, ids=lambda change: change[0])
def test_silent_changes_give_the_recorded_result_on_1_4(change):
    _label, _source, call, on_1_4, on_2_0, *_rest = change
    assert patterns.run_silent(call) == on_1_4
    assert on_1_4 != on_2_0


def test_breakages_md_keeps_what_2_0_did_not_break_apart():
    """The three that fail on 1.4 sit in their own section, and the counts in the prose are derived."""
    text = (pathlib.Path(__file__).parent.parent / "deliverables" / "BREAKAGES.md").read_text(encoding="utf-8")
    broken_by_2_0, not_caused = text.split("## Not caused by 2.0")
    titles = {t for t in re.findall(r"^### \d+\. (.+)$", not_caused, re.M)}
    assert titles == {label for _g, label, _s, case in patterns.all_cases() if fails_on_plain_1_4(case)}

    entries = len(re.findall(r"^### ", broken_by_2_0, re.M))
    silent = len(re.findall(r"^\*\*2\.0 error\*\* — _none", broken_by_2_0, re.M))
    assert f"**{entries} breakages, and not a complete list.** {entries - silent} raise an error" in text
    assert f"{silent} are silent" in text
