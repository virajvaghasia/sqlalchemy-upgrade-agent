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

RESULT, 2026-12-02, Mac (`oracle.Darwin-arm64.json`), and how it was read:
- The first report said "no reading": control 59 against the reference 47. That was
  the instrument, not the model. `delivered` counted any answer, including 13 written
  WITHOUT the answer page, where the reference counts only answers with it. It also
  counted one failed call as broken, and the last item's oracle copy was never saved.
  All three were fixed after the run, test first, and the saved rows were re-read;
  nothing was generated again. The bars above were not changed.
- Re-read: control 46/88 (within 5 of 47); oracle 68/88; over the 31 usable
  page-absent items, 22 fixed, 0 broken, p = 4.8e-07. Under the pre-written rule:
  SEARCH IS THE MAIN LIMIT. The prediction (about 15) was low.
- What it does not say: with the right page guaranteed, the generator still declines
  or fails on about 23% of items, so generation is a second, smaller limit.
  `delivered` does not check that the answer cites or is right about the inserted page.

THE HOSTED ARM, PREDICTION AND RULE WRITTEN BEFORE ITS FIRST CALL (2026-12-02):
The same two arms with the model the live page serves (`HOSTED_MODEL`, through
NVIDIA's free endpoint), same saved pages, same shipped prompt, same bars as above.
- Control check: within 5 of 52/91, its delivered count on the shipped prompt in
  the model screen of 2026-11-15 (`model-screen.json`), same pages and prompt.
- Prediction: about 26 of the ~31 page-absent items fixed, so search is the main
  limit, more clearly than for qwen: this model declines far less often when the
  page is there (page-present declines 20 -> 5 in its 100-question run).
- An empty reply, a timeout or a network error is a failed row, left out of both
  arms, exactly as a timed-out local call is.
Generation is remote, so the machine does not matter here; the rows are named by
model, not by machine.

HOSTED RESULT, 2026-12-02 (`oracle.nemotron-3-ultra-550b-a55b.json`), 124 calls, none failed:
- Control 52/91, exactly the reference. Oracle 81/91. Over the 33 page-absent
  items: 29 fixed, 0 broken, p = 3.7e-09. Under the pre-written rule: SEARCH IS THE
  MAIN LIMIT. The prediction (about 26) was low, as qwen's was.
- 28 of the 29 fixed answers cite the inserted page (`g060` does not); for qwen it
  is 14 of 22, so "delivered" overstates what qwen did with the page more than it
  does for this model. The report prints both.
- With the right page guaranteed this model still declines or misses on 10 of 91.

A SECOND MAC SITTING, RULE WRITTEN BEFORE IT RAN (2026-12-03):
There is no second machine for the qwen arm, and this Mac's generator is the one
measured to drift between days. So the same run is repeated here, on another day,
into its own file (`--repeat`), with the same bars and the same control check.
- It reproduces if the reading is the same: SEARCH IS THE MAIN LIMIT, with the
  control within 5 of 47.
- Prediction: the same reading, fixed within 4 of the first sitting's 22, and
  fewer than 9 of the 88 items (10%) changing delivered status in either arm.
- Whatever it says, the qwen figure stays labelled as the Mac's: two sittings on
  one box show it repeats, not that another box agrees.

SECOND SITTING RESULT, 2026-12-03 (`oracle.Darwin-arm64.repeat.json`): it reproduces.
- Control 46/88, oracle 68/88, 22 fixed, 0 broken, p = 4.8e-07, the same 22 ids,
  14 of them citing the inserted page: SEARCH IS THE MAIN LIMIT again.
- Delivered status changed on 0 of 88 items in either arm. 90 of 91 control answers
  are byte-identical to the first sitting's; the exception, `g050`, is answered both
  times in different words. The same three items timed out both times.
- The prediction was right on every count. This Mac has drifted between days before,
  and did not here: one pair of sittings, so "repeats on this box", nothing wider.

    uv run python -m rag.oracle            # run (resumable), then report
    uv run python -m rag.oracle --repeat   # the second sitting, then report and compare
    uv run python -m rag.oracle --report   # report from the saved rows only
    uv run python -m rag.oracle --model nvidia/nemotron-3-ultra-550b-a55b [--report]
"""

from __future__ import annotations

import json
import pathlib
import sys
import time

from rag import ask, escalate, faithful, score
from rag.screen import CONTROL as HOSTED_MODEL
from rag.screen import Page

DELIVERABLES = pathlib.Path(__file__).resolve().parent.parent / "deliverables"
PAGES = DELIVERABLES / "nemotron-all-phase6.json"
CONTROL_DELIVERED_REFERENCE = 47  # the Mac's last end to end on the shipped prompt, of 91
# Each generator's control is checked against its own last measurement, same pages
# and prompt: 47 is qwen on the Mac, 52 is the hosted model's screen of 2026-11-15.
REFERENCES = {ask.MODEL: CONTROL_DELIVERED_REFERENCE, HOSTED_MODEL: 52}
CONTROL_TOLERANCE = 5
SEARCH_LIMIT_GAIN = 10
GENERATOR_LIMIT_GAIN = 5


def reference(model: str) -> int:
    return REFERENCES[model]


def rows_path(machine: str | None = None, model: str | None = None, tag: str | None = None) -> pathlib.Path:
    """Local rows are named by machine (generation drifts by box); hosted rows by
    model, since the machine sending the request does not generate anything. A
    `tag` names a second sitting, so it can never overwrite the first."""
    suffix = f".{tag}.json" if tag else ".json"
    if model and model != ask.MODEL:
        return DELIVERABLES / f"oracle.{model.split('/')[-1]}{suffix}"
    return DELIVERABLES / f"oracle.{machine or faithful.machine()}{suffix}"


class NoAnswer(Exception):
    """The endpoint replied with no text: neither an answer nor a decline."""


def hosted_generate(model: str, key: str, post=None):
    """A generator with `ask.generate`'s shape that asks a hosted model instead. The
    request is the shipped chat (`escalate.request_body`) with the model swapped,
    built from the same prompt string the local arm sends."""
    post = post or faithful.retrying(escalate.nvidia_chat)

    def generate(text: str):
        body = {
            "model": model,
            "temperature": ask.TEMPERATURE,
            "max_tokens": 8192,
            "messages": [{"role": "system", "content": ask.SYSTEM}, {"role": "user", "content": text}],
        }
        parsed = escalate.parse(post("chat/completions", body, key))
        if not parsed["answer"]:
            raise NoAnswer
        return parsed["answer"], {"prompt_tokens": parsed["prompt_tokens"], "output_tokens": parsed["output_tokens"]}

    return generate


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
            built = prompt(p["question"], p[arm], chunks)
            try:
                text, timings = generate(built)
                row = {"answer": text, "refused": ask.refused(text), "failed": False, "timings": timings}
            # OSError covers a timeout and a network error; the rest are a malformed
            # or empty reply. None of them is an answer or a decline.
            except (OSError, NoAnswer, KeyError, IndexError, TypeError) as exc:
                row = {"answer": "", "refused": False, "failed": True, "error": type(exc).__name__}
            row.update(id=p["id"], hits=p[arm], seconds=round(time.monotonic() - started, 1))
            rows[arm][p["id"]] = row
            log(
                f"  {i:3}/{len(planned)} {p['id']} {arm:7} {'FAILED' if row['failed'] else ('declined' if row['refused'] else 'answered')}"
            )
            if save:
                save(rows)
        if not p["page_absent"] and p["id"] in rows["control"] and p["id"] not in rows["oracle"]:
            rows["oracle"][p["id"]] = {**rows["control"][p["id"]], "copied_from_control": True}
            if save:  # the first run saved before this copy, and lost it for its last item
                save(rows)
    return rows


def delivered(row: dict | None, page_in_prompt: bool = True) -> bool:
    """End to end as the repo defines it: the answer page was in the prompt AND the
    model answered. An answer written without the page is not delivered, however good
    it reads: nothing tells the reader which of those answers to trust. The first run
    left out `page_in_prompt` and counted them, which put the control at 59 against a
    reference of 47 measured this way."""
    return row is not None and bool(row) and page_in_prompt and not row["failed"] and not row["refused"]


def flips(planned: list[dict], one: dict, two: dict) -> dict:
    """Items whose delivered status differs between two sittings, per arm. An item
    with a failed call in either sitting is left out, as it is from the report."""

    def failed(rows, i):
        return any(r.get(i, {}).get("failed") and not r[i].get("copied_from_control") for r in rows.values())

    def arm_row(rows, arm, i):
        return rows["control"].get(i) if arm == "control" else (rows["oracle"].get(i) or rows["control"].get(i))

    left_out = [p["id"] for p in planned if failed(one, p["id"]) or failed(two, p["id"])]
    out: dict = {"control": [], "oracle": [], "left_out": left_out}
    for p in planned:
        if p["id"] in left_out:
            continue
        for arm in ("control", "oracle"):
            has_page = arm == "oracle" or not p["page_absent"]
            if delivered(arm_row(one, arm, p["id"]), has_page) != delivered(arm_row(two, arm, p["id"]), has_page):
                out[arm].append(p["id"])
    return out


def report(planned: list[dict], rows: dict, out=print, model: str = ask.MODEL) -> dict:
    """Read from saved rows. A page-found item's oracle row is its control row: the
    prompts are byte-identical, so the file may hold it once."""

    def oracle_row(i):
        return rows["oracle"].get(i) or rows["control"].get(i)

    n = len(planned)
    absent = [p for p in planned if p["page_absent"]]
    complete = all(p["id"] in rows["control"] and oracle_row(p["id"]) for p in planned)
    failed_ids = sorted(
        {i for arm in rows.values() for i, r in arm.items() if r["failed"] and not r.get("copied_from_control")}
    )
    # A failed call is neither an answer nor a decline, so an item with one in either arm
    # leaves the comparison entirely; counting it as broken was the first run's other bug.
    usable = [p for p in planned if p["id"] not in failed_ids]
    c_del = sum(delivered(rows["control"].get(p["id"]), not p["page_absent"]) for p in usable)
    o_del = sum(delivered(oracle_row(p["id"])) for p in usable)
    paired = [p for p in absent if p in usable]
    fixed = [
        p["id"] for p in paired if delivered(oracle_row(p["id"])) and not delivered(rows["control"].get(p["id"]), False)
    ]
    broken = [
        p["id"] for p in paired if delivered(rows["control"].get(p["id"]), False) and not delivered(oracle_row(p["id"]))
    ]
    # Delivered does not say the answer USED the inserted page. It always sits at
    # rank DEFAULT_K, so a fixed answer citing that number did.
    from rag import judge
    from rag.demo import split_citation_groups

    fixed_citing = [
        i for i in fixed if ask.DEFAULT_K in judge.citations(split_citation_groups(oracle_row(i)["answer"]))
    ]
    p_value = score.mcnemar_exact(len(fixed), len(broken))
    out(f"ORACLE RUN, {model}, shipped prompt{'' if complete else '  -- INCOMPLETE'}")
    out(f"  answerable items: {n}; page absent from the shipped five: {len(absent)}")
    out(f"  failed calls, item left out of both arms: {len(failed_ids)} ({' '.join(failed_ids) or '-'})")
    out(f"  end to end = answer page in the prompt AND answered, over the {len(usable)} usable items:")
    out(f"  control (pages search returned):  {c_del}/{len(usable)} = {c_del / max(1, len(usable)):.2f}")
    out(f"  oracle  (answer page guaranteed): {o_del}/{len(usable)} = {o_del / max(1, len(usable)):.2f}")
    out(
        f"  paired over the {len(paired)} usable page-absent items: {len(fixed)} fixed, {len(broken)} broken, "
        f"exact McNemar p = {p_value:.2g}"
    )
    out(f"    fixed:  {' '.join(fixed) or '-'}")
    out(f"    broken: {' '.join(broken) or '-'}")
    out(
        f"  fixed answers that cite the inserted page [{ask.DEFAULT_K}]: {len(fixed_citing)} of {len(fixed)}"
        f"{'' if len(fixed_citing) == len(fixed) else ' (not: ' + ' '.join(i for i in fixed if i not in fixed_citing) + ')'}"
    )
    ref = reference(model)
    drift = abs(c_del - ref)
    out(
        f"  control check: {c_del} vs the reference {ref} "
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
    return {
        "control": c_del,
        "oracle": o_del,
        "fixed": fixed,
        "broken": broken,
        "fixed_citing_page": fixed_citing,
        "paired": len(paired),
        "p": p_value,
        "verdict": verdict,
    }


def main() -> None:
    argv = sys.argv[1:]
    items = [i for i in score.load_golden() if i.get("verified_by") == "human"]
    chunks = score.load_chunks()
    pages = {r["id"]: r["hits"] for r in json.loads(PAGES.read_text())["rows"]}
    planned = plan(items, pages, chunks)
    model = argv[argv.index("--model") + 1] if "--model" in argv else ask.MODEL
    if model not in REFERENCES:
        sys.exit(f"no control reference for {model}; add one before its first run")
    tag = "repeat" if "--repeat" in argv else None
    path = rows_path(model=model, tag=tag)
    saved = json.loads(path.read_text()) if path.exists() else None
    rows = saved["rows"] if saved else None
    if "--report" not in argv:
        generate = ask.generate
        if model != ask.MODEL:
            key = faithful.env_key(faithful.NVIDIA_KEY_VAR)
            if not key:
                sys.exit(f"no {faithful.NVIDIA_KEY_VAR} in the environment or .env; nothing called")
            generate = hosted_generate(model, key)

        def save(r):
            path.write_text(json.dumps({"model": model, "machine": faithful.machine(), "rows": r}, indent=1))

        rows = run(planned, chunks, generate=generate, done=rows, save=save, log=lambda *a: print(*a, flush=True))
    if rows is None:
        sys.exit(f"no saved rows at {path}")
    report(planned, rows, model=model)
    if tag:
        first = json.loads(rows_path(model=model).read_text())["rows"]
        f = flips(planned, first, rows)
        print(f"  against the first sitting ({rows_path(model=model).name}), delivered status that changed:")
        for arm in ("control", "oracle"):
            print(f"    {arm:7} {len(f[arm])} of {len(planned) - len(f['left_out'])}: {' '.join(f[arm]) or '-'}")
        print(f"    left out (a failed call in either sitting): {' '.join(f['left_out']) or '-'}")


if __name__ == "__main__":
    main()
