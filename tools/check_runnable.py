"""
Check that every `# runnable` block in the docs actually reproduces.

    uv run python -m tools.check_runnable            # run the checkable ones
    uv run python -m tools.check_runnable --list     # classify, run nothing
    uv run python -m tools.check_runnable --file README.md

The rule: *if a doc shows output, a `# runnable` command must reproduce it
verbatim.* Until this script existed **that rule was enforced by remembering to
check**, which is not enforcement.

It was already broken. A doc quoted `p90=1738` from a run taken before
`LEAD_IN_MAX` was added; the real value is 1740. One stale digit, inside the
block whose entire purpose is being verbatim, sitting there through four
commits.

WHAT IT CAN AND CANNOT CHECK, STATED HONESTLY

Not every block is machine-checkable, and pretending otherwise would produce a
green run that means nothing. Each block is classified:

    RUN        a plain command against this repo — executed and compared
    ENV        needs something not present here: another machine, a GPU, sudo,
               a container that is not running, network to a third party
    MUTATION   "change X, then run Y" — describes output AFTER an edit that
               is deliberately not in the repo
    PROSE      the "command" is an English description, not a shell command
    HISTORY    explicitly labelled as a past state, e.g. "(before the config
               existed)"

Only `RUN` blocks are pass/fail. **The rest are reported and counted**, so the
number of unverifiable blocks is itself visible rather than quietly growing.

THE THREE BLOCK LABELS A READER SEES

    # runnable      paste the named command and you get exactly this text.
                    Folding, wrapping and annotations are the script's job,
                    never a hand edit in the markdown. This tool checks them.
    # summary of    real output from the named command, abridged by hand
                    because the raw form is unreadable: the numbers were
                    measured, the layout is not a paste
    # illustration  a fragment or a sketch, not something to run

KNOWN COVERAGE GAP

Fenced blocks nested inside a blockquote (`> ```` `) are not scanned — the
parser only recognises a fence at the start of a line. Evidence quoted inside
`>` quotes is therefore unchecked. Stated here
rather than left to be discovered, because an unknown gap in a checker is worse
than a known one.

THE ONE NORMALISATION, AND WHY IT IS NOT A LOOPHOLE

pytest prints `114 passed, 1 warning in 1.04s`. The duration is genuinely
nondeterministic, so an exact match would fail forever and the check would be
turned off — which is worse than a narrow, declared exception. Timings of the
form `in <number>s` are normalised on both sides, and so is the
parenthesised `(0:01:02)` pytest appends once a run passes sixty seconds --
without that, the same block passes on an idle machine and fails on a busy one,
which is a check that reports the load average. **Nothing else is normalised.**
Counts, paths, error strings and every other digit must match exactly.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys
import textwrap

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

# Substrings that make a command not runnable *here*. Kept as an explicit list
# with a reason each, so "unverifiable" is a stated category rather than a
# convenient escape.
ENV_MARKERS = {
    "docker compose exec": "needs a running container",
    "docker inspect": "needs a running container",
    "docker run": "builds or runs an image; slow and stateful",
    "docker build": "builds an image",
    "docker history": "needs a built image",
    "docker image": "needs a built image",
    "docker ps": "needs running containers",
    "docker volume": "needs a volume created by a previous compose run",
    "/var/lib/docker": "the Docker VM's filesystem, not the host's",
    "docker compose up": "starts containers; slow and stateful",
    "docker compose -f": "starts containers with an override file",
    "nvidia-smi": "needs the GPU machine",
    "ollama": "needs the model server and is nondeterministic",
    "systemctl": "needs a Linux host",
    "sudo": "needs a password",
    "tailscale": "needs a private network",
    "ssh": "needs a remote machine",
    "nc -z": "needs a remote machine",
    "ip -4": "machine-specific",
    "lsb_release": "needs a Linux host",
    "free -h": "needs a Linux host",
    "uname -a": "machine-specific",
    "sysctl": "machine-specific",
    "gh ": "hits the GitHub API",
    "git log": "changes with every commit",
    "github.com/sqlalchemy": "downloads ~9MB from GitHub",
    "git config": "reads this machine's git identity",
    "git check-ignore": "environment-specific",
    "rag.embed": "loads a 2.2GB model",
    "embeddings.npy": "reads the embedding run's output; CI cannot produce it without the 2.2GB model",
    "rag.ask": "nondeterministic model output",
    "rag.probe": "nondeterministic model output; minutes to run",
    "rag.index": "needs Qdrant running",
    "rag.score": "reads corpus/chunks.jsonl, which is generated and gitignored, and the live path also needs Qdrant",
    "rag.golden": "reads corpus/chunks.jsonl, which is generated and gitignored",
    "rag.escalate --all": "reads corpus/chunks.jsonl (gitignored) to decide whether each answer page was in the prompt",
    "rag.judge": "~100 Ollama generations against a gitignored corpus; ~30 min and nondeterministic",
    "rag.faithful": "needs a judge model (a key, or Ollama) plus Qdrant and the gitignored corpus; ~110 calls",
    "rag.toolcall": "needs the Ollama model server; 20-120 generations",
    "rag.tools": "resolves and downloads a pinned wheel into a throwaway interpreter; CI has no guaranteed network",
    "psql": "needs a running database",
}

# Commands that contain an ENV marker but need none of what it stands for. Kept
# narrow on purpose: each entry is one exact command prefix with its reason, so a
# heavy command cannot slip through by sharing a module name.
RUN_DESPITE_MARKER = {
    "rag.judge --release-tally": "reads only the committed review sheet in deliverables/",
}

# An output that is true of THIS machine and no other — a platform-specific
# filename, a CPU architecture. The command is fine; the output cannot be
# universal, so the doc says so where a reader sees it rather than the tool
# silently exempting it.
MACHINE_MARKER = "machine-specific"

MUTATION_MARKERS = (", then ", "then uv run", "then, ")
HISTORY_MARKERS = ("before ", "first draft", "event only", "old ", "previously")

TIMING = re.compile(r"\bin \d+\.\d+s\b")

# pytest appends a wall-clock suffix -- `317 tests collected in 62.15s
# (0:01:02)` -- ONLY once the run passes sixty seconds. So the same block
# passes on an idle machine and fails on a busy one, which is worse than a
# declared exception: it is a check that reports the load average.
#
# Found 2026-09-03, when collection crossed a minute for the first time
# (317 tests, with a judge run holding the GPU). Same rule as TIMING and the
# same narrow shape -- a parenthesised H:MM:SS at end of line, nothing else.
TIMING_SUFFIX = re.compile(r" \(\d+:\d{2}:\d{2}\)$", re.M)


class Block:
    def __init__(self, path: pathlib.Path, line_no: int, command: str, expected: str, note: str = ""):
        self.path = path
        self.line_no = line_no
        self.command = command
        self.expected = expected
        self.note = note
        self.mode = "exact"
        self.kind, self.reason = self._classify()
        self.actual: str | None = None

    def _classify(self) -> tuple[str, str]:
        c = self.command + " " + self.note
        # HISTORY is decided on the ANNOTATION only. "(before the config
        # existed)" describes when the output was true; the same words inside a
        # command would mean nothing of the kind.
        if MACHINE_MARKER in self.note.lower():
            return "ENV", f"machine-specific output: {self.note}"
        if any(m in self.note.lower() for m in HISTORY_MARKERS):
            return "HISTORY", f"labelled as a past state: {self.note}"
        if self.command.strip().startswith("the same"):
            return "REFERENCE", "points at another block's command rather than restating it"
        if any(m in c for m in HISTORY_MARKERS):
            return "HISTORY", "labelled as a past state"
        if any(m in c for m in MUTATION_MARKERS):
            return "MUTATION", "describes output after an edit not in the repo"
        for marker, why in ENV_MARKERS.items():
            if marker in c and not any(r in c for r in RUN_DESPITE_MARKER):
                return "ENV", why
        # A "command" with no shell-ish token is an English description.
        if not re.search(
            r"(^|\s)(uv|python|grep|find|for|cat|wc|ls|awk|sed|printf|curl|test|git|docker|tar|head|tail|diff)\b", c
        ):
            return "PROSE", "an English description rather than a command"
        return "RUN", ""

    @property
    def where(self) -> str:
        return f"{self.path.relative_to(REPO_ROOT)}:{self.line_no}"


def parse(path: pathlib.Path) -> list[Block]:
    """Extract runnable blocks. The command may span several `#` lines."""
    blocks: list[Block] = []
    lines = path.read_text().split("\n")
    inside = False
    n = 0
    while n < len(lines):
        line = lines[n]
        if line.startswith("```"):
            inside = not inside
            if inside:
                # look ahead for a runnable marker at the top of this block
                start = n + 1
                if start < len(lines) and lines[start].strip().startswith("# runnable"):
                    raw = []
                    m = start
                    while m < len(lines) and lines[m].strip().startswith("#"):
                        raw.append(re.sub(r"^\s*#", "", lines[m]))
                        m += 1
                    end = m
                    while end < len(lines) and not lines[end].startswith("```"):
                        end += 1
                    # The first line carries `runnable:`; continuation lines are
                    # indented to align under it, purely for reading. That
                    # decoration must be removed as a BLOCK (textwrap.dedent
                    # semantics) rather than per line — a `python -c` body has
                    # real indentation of its own, and lstrip()ing each line
                    # would flatten a for-loop into a syntax error.
                    head = re.sub(r"^\s*runnable:?\s*", "", raw[0])
                    head = re.sub(r"^\s*(→|->)\s*", "", head)
                    tail = textwrap.dedent("\n".join(raw[1:])) if len(raw) > 1 else ""
                    command = (head + ("\n" + tail if tail else "")).strip()
                    # A trailing "(note)" on the FIRST line is an annotation for
                    # the reader, not shell. `(before the config existed)` and
                    # `(DATABASE_URL comes from .env)` are both this shape.
                    annotation = re.search(r"\s{2,}\(([^)]*)\)\s*$", command.split("\n")[0])
                    if annotation:
                        first = command.split("\n")[0][: annotation.start()].rstrip()
                        rest = command.split("\n")[1:]
                        command = "\n".join([first] + rest)
                        note = annotation.group(1)
                    else:
                        note = ""
                    expected = "\n".join(lines[m:end])
                    blocks.append(Block(path, start + 1, command, expected, note))
                    n = end
                    inside = False
        n += 1
    return blocks


def normalise(text: str) -> str:
    """
    Trailing whitespace and blank edges only.

    Leading INDENTATION is preserved deliberately: section-mode compares the
    expected text as a substring of the real output, and an excerpt that starts
    two spaces in has to keep those two spaces or it will not be found.
    """
    text = TIMING.sub("in <t>s", text)
    text = TIMING_SUFFIX.sub("", text)
    lines = [l.rstrip() for l in text.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def execute(block: Block) -> bool:
    """
    Exact match, except for one declared case.

    A block annotated `(§N)` shows ONE labelled section of a script that prints
    several. The block is still verbatim — for that section — so it is checked
    as a **contiguous substring** of the real output rather than the whole of
    it. Demanding the whole output would fail every such block and the check
    would be abandoned, which is how measurement rules die.

    Substring is still a real check: it catches any drift inside the section.
    """
    result = subprocess.run(
        block.command,
        shell=True,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    block.actual = result.stdout + result.stderr
    actual, expected = normalise(block.actual), normalise(block.expected)
    if "§" in block.note:
        block.mode = "section"
        return expected in actual
    return actual == expected


def main() -> None:
    argv = sys.argv[1:]
    only_file = argv[argv.index("--file") + 1] if "--file" in argv else None

    # Tracked files only: an untracked note in a working copy is not part of what
    # the repo claims, and scanning it would make a local run disagree with CI.
    tracked = subprocess.run(
        ["git", "ls-files", "*.md"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    paths = sorted(
        REPO_ROOT / name for name in tracked if (REPO_ROOT / name).exists() and (only_file is None or name == only_file)
    )
    blocks = [b for p in paths for b in parse(p)]

    if "--list" in argv:
        for b in blocks:
            note = f"  ({b.reason})" if b.reason else ""
            print(f"{b.kind:9} {b.where:32} {b.command.splitlines()[0][:60]}{note}")

    counts: dict[str, int] = {}
    for b in blocks:
        counts[b.kind] = counts.get(b.kind, 0) + 1

    print(f"\n{len(blocks)} runnable blocks in {len(paths)} files")
    for kind in ("RUN", "ENV", "MUTATION", "PROSE", "HISTORY", "REFERENCE"):
        if counts.get(kind):
            print(f"  {kind:9} {counts[kind]:>3}")

    if "--list" in argv:
        return

    failures = []
    runnable = [b for b in blocks if b.kind == "RUN"]
    for n, b in enumerate(runnable, 1):
        print(f"\r  checking {n}/{len(runnable)}", end="", file=sys.stderr, flush=True)
        try:
            if not execute(b):
                failures.append(b)
        except subprocess.TimeoutExpired:
            b.actual = "<timed out>"
            failures.append(b)
    print(file=sys.stderr)

    print(f"\n  {len(runnable) - len(failures)}/{len(runnable)} RUN blocks reproduce")
    for b in failures:
        print(f"\n{'=' * 78}\nMISMATCH  {b.where}\n$ {b.command}")
        print(f"--- expected ---\n{normalise(b.expected)[:600]}")
        print(f"--- actual ---\n{normalise(b.actual or '')[:600]}")

    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
