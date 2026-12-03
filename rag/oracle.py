"""What generation delivers when the right page is guaranteed to be in the prompt.

Every end-to-end figure in this repo mixes two losses: search not finding the page,
and the model not using a page it was given. This separates them the way the
counterfactual does: answer each question twice, in one sitting, on the shipped
prompt and the local generator (`ask.MODEL`).

- **control**: the five pages search actually returned. Read from the saved page ids
  in `nemotron-all-phase6.json` rather than retrieved again: retrieval has reproduced
  exactly across machines and days, and not loading the embedder and reranker keeps
  the run within the Mac's memory.
- **oracle**: the same five, except that when none of them is a verified answer page,
  the last slot (rank 5) is replaced by one. Rank 5, so the oracle does not also get
  the advantage of a top position: in the control, a found page can sit anywhere in
  the five.

Where search already found an answer page, the two prompts are byte-identical, so
those items are generated once and copied: re-asking an identical prompt in the same
sitting measures nothing. Only the page-absent items get a second generation.

PREDICTION AND READING RULE, WRITTEN BEFORE THE FIRST RUN (2026-12-02):
- Paired over the page-absent items, `fixed` = the oracle delivers and the control
  did not; `broken` = the reverse.
- fixed - broken >= 10 with exact McNemar p < 0.05: search is the main limit on what
  the user gets.
- fixed - broken < 5: the generator is the main limit, even with the right page.
- In between: no reading; say so.
- Prediction: about 15 of the ~33 page-absent items delivered under the oracle, so
  search is the main limit.
- Control check: the control's delivered count should land within 5 of 47/91, the
  Mac's last measurement of the shipped prompt. If it does not, record it and read
  nothing else first.
This is a Mac run, so the result is a Mac screen; a figure to quote needs the lab too.

    uv run python -m rag.oracle            # run (resumable), then report
    uv run python -m rag.oracle --report   # report from the saved rows only
"""

from __future__ import annotations

import json
import pathlib
import sys
import time

from rag import ask, faithful, score
from rag.screen import Page

DELIVERABLES = pathlib.Path(__file__).resolve().parent.parent / "deliverables"
PAGES = DELIVERABLES / "nemotron-all-phase6.json"
CONTROL_DELIVERED_REFERENCE = 47  # the Mac's last end to end on the shipped prompt, of 91
CONTROL_TOLERANCE = 5
SEARCH_LIMIT_GAIN = 10
GENERATOR_LIMIT_GAIN = 5


def rows_path(machine: str | None = None) -> pathlib.Path:
    return DELIVERABLES / f"oracle.{machine or faithful.machine()}.json"


def oracle_ids(hit_ids: list[str], answer_chunks: list[str], chunks: dict) -> list[str]:
    """The saved five, with rank 5 swapped for an answer page if none is present.

    The answer page put in prefers the 2.0 copy: answer_chunks often lists a page and
    its 1.4 twin, either counts as found, and the 2.0 one is what a 2.0 question needs.
    """
    if any(c in answer_chunks for c in hit_ids):
        return list(hit_ids)
    pick = sorted(answer_chunks, key=lambda c: not chunks[c]["sqlalchemy_version"].startswith("2."))[0]
    return list(hit_ids[: ask.DEFAULT_K - 1]) + [pick]


def plan(items: list[dict], pages: dict[str, list[str]], chunks: dict) -> list[dict]:
    """One entry per answerable item: both arms' page ids and whether they differ."""
    out = []
    for it in items:
        if not it.get("answerable") or not it.get("answer_chunks"):
            continue
        control = list(pages[it["id"]])[: ask.DEFAULT_K]
        oracle = oracle_ids(control, it["answer_chunks"], chunks)
        out.append(
            {
                "id": it["id"],
                "question": it["question"],
                "control": control,
                "oracle": oracle,
                "page_absent": oracle != control,
            }
        )
    return out


def prompt(question: str, ids: list[str], chunks: dict) -> str:
    return ask.build_prompt(question, [Page(chunks[c]) for c in ids])


def run(planned: list[dict], chunks: dict, *, generate=ask.generate, done=None, save=None, log=print) -> dict:
    """Generate whatever is missing. A call that times out is recorded as failed and
    the run goes on: a failed row is neither an answer nor a refusal."""
    rows = done or {"control": {}, "oracle": {}}
    for i, p in enumerate(planned, 1):
        arms = ["control"] + (["oracle"] if p["page_absent"] else [])
        for arm in arms:
            if p["id"] in rows[arm]:
                continue
            started = time.monotonic()
            try:
                text, timings = generate(prompt(p["question"], p[arm], chunks))
                row = {"answer": text, "refused": ask.refused(text), "failed": False, "timings": timings}
            except TimeoutError as exc:
                row = {"answer": "", "refused": False, "failed": True, "error": type(exc).__name__}
            row.update(id=p["id"], hits=p[arm], seconds=round(time.monotonic() - started, 1))
            rows[arm][p["id"]] = row
            log(
                f"  {i:3}/{len(planned)} {p['id']} {arm:7} {'FAILED' if row['failed'] else ('declined' if row['refused'] else 'answered')}"
            )
            if save:
                save(rows)
        if not p["page_absent"] and p["id"] in rows["control"]:
            rows["oracle"][p["id"]] = {**rows["control"][p["id"]], "copied_from_control": True}
    return rows


def delivered(row: dict | None) -> bool:
    return bool(row) and not row["failed"] and not row["refused"]


def report(planned: list[dict], rows: dict, out=print) -> dict:
    n = len(planned)
    c_del = sum(delivered(rows["control"].get(p["id"])) for p in planned)
    o_del = sum(delivered(rows["oracle"].get(p["id"])) for p in planned)
    absent = [p for p in planned if p["page_absent"]]
    complete = all(p["id"] in rows["control"] and p["id"] in rows["oracle"] for p in planned)
    failed = sum(r["failed"] for arm in rows.values() for r in arm.values() if not r.get("copied_from_control"))
    fixed = [
        p["id"]
        for p in absent
        if delivered(rows["oracle"].get(p["id"])) and not delivered(rows["control"].get(p["id"]))
    ]
    broken = [
        p["id"]
        for p in absent
        if delivered(rows["control"].get(p["id"])) and not delivered(rows["oracle"].get(p["id"]))
    ]
    p_value = score.mcnemar_exact(len(fixed), len(broken))
    out(f"ORACLE RUN, {ask.MODEL}, shipped prompt{'' if complete else '  -- INCOMPLETE'}")
    out(f"  answerable items: {n}; page absent from the shipped five: {len(absent)}; failed calls: {failed}")
    out(f"  control (pages search returned): delivered {c_del}/{n} = {c_del / n:.2f}")
    out(f"  oracle  (answer page guaranteed): delivered {o_del}/{n} = {o_del / n:.2f}")
    out(
        f"  paired over the {len(absent)} page-absent items: {len(fixed)} fixed, {len(broken)} broken, exact McNemar p = {p_value:.4f}"
    )
    out(f"    fixed:  {' '.join(fixed) or '-'}")
    out(f"    broken: {' '.join(broken) or '-'}")
    drift = abs(c_del - CONTROL_DELIVERED_REFERENCE)
    out(
        f"  control check: {c_del} vs the reference {CONTROL_DELIVERED_REFERENCE} "
        f"-> {'within' if drift <= CONTROL_TOLERANCE else 'OUTSIDE'} {CONTROL_TOLERANCE}"
    )
    gain = len(fixed) - len(broken)
    if not complete:
        verdict = "no reading: the run is incomplete"
    elif drift > CONTROL_TOLERANCE:
        verdict = "no reading: the control moved outside its tolerance"
    elif gain >= SEARCH_LIMIT_GAIN and p_value < 0.05:
        verdict = "SEARCH IS THE MAIN LIMIT"
    elif gain < GENERATOR_LIMIT_GAIN:
        verdict = "THE GENERATOR IS THE MAIN LIMIT"
    else:
        verdict = "no reading: between the two pre-written bars"
    out(f"  reading (rule written before the run): {verdict}")
    return {"control": c_del, "oracle": o_del, "fixed": fixed, "broken": broken, "p": p_value, "verdict": verdict}


def main() -> None:
    argv = sys.argv[1:]
    items = [i for i in score.load_golden() if i.get("verified_by") == "human"]
    chunks = score.load_chunks()
    pages = {r["id"]: r["hits"] for r in json.loads(PAGES.read_text())["rows"]}
    planned = plan(items, pages, chunks)
    path = rows_path()
    saved = json.loads(path.read_text()) if path.exists() else None
    rows = saved["rows"] if saved else None
    if "--report" not in argv:

        def save(r):
            path.write_text(json.dumps({"model": ask.MODEL, "machine": faithful.machine(), "rows": r}, indent=1))

        rows = run(planned, chunks, done=rows, save=save)
    if rows is None:
        sys.exit(f"no saved rows at {path}")
    report(planned, rows)


if __name__ == "__main__":
    main()
