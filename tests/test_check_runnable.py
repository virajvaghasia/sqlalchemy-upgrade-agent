"""How tools/check_runnable.py decides whether a doc block is run or set aside."""

import pathlib

from tools.check_runnable import Block


def _kind(command: str) -> str:
    return Block(pathlib.Path("README.md"), 1, command, "").kind


def test_a_judge_run_is_set_aside_because_it_needs_a_model():
    assert _kind("uv run python -m rag.judge --citations") == "ENV"


def test_the_release_tally_is_run_because_it_reads_only_a_committed_sheet():
    """It is a rag.judge command, but it reads deliverables/ and nothing else, so a
    README block quoting it must be checked rather than excused."""
    assert _kind("uv run python -m rag.judge --release-tally") == "RUN"
