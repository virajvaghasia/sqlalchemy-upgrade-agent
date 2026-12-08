"""Does the symptom glossary's retrieval gain reach the answers?

The glossary (`rag/glossary.py`) put the answer page into the top 5 for four more
questions (58 -> 62 of 91). That is a retrieval figure. A page in the prompt is only
worth something if the model then answers from it, so this answers every question
twice, in one sitting, on the shipped prompt and the local generator (`ask.MODEL`):

- **before**: the five pages search returned before the glossary. Read from the gate
  baseline as it stood before the glossary commit (git `5b2c48b`), saved here as
  `BEFORE_PAGES` ids; they equal the saved pages in `nemotron-all-phase6.json` on all 100.
- **glossary**: the five pages the shipped search returns now, the top 5 of the
  committed `gate-baseline.json`.

No retrieval runs: both page lists are saved, so the embedder and reranker are never
loaded. Where the two fives are identical (76 of 100 questions) the prompts are
byte-identical and the item is generated once and copied, as `rag/oracle.py` does.
The 24 that differ get a second generation.

RULE AND PREDICTION, WRITTEN BEFORE THE FIRST CALL (2026-12-06):
- `delivered` = an answer page was in the prompt AND the model answered (not declined,
  not a failed call): the repo's end-to-end definition. A failed call leaves the item
  out of both arms.
- Paired over the answerable items whose five changed: `fixed` = delivered with the
  glossary and not before; `broken` = the reverse.
- THE GAIN REACHES ANSWERS if fixed - broken >= 2 and broken <= 1.
- IT DOES NOT if fixed - broken <= 0. Then the README says the glossary moves search
  and not what the user gets, and whether to keep it is the maintainer's call.
- In between (fixed - broken = 1): no reading; say so.
- No p < 0.05 is possible: only four questions gained the page, so at most 4 fixed
  with 0 broken (p = 0.125). This run can say the gain carries through, never that
  it is proven.
- Unanswerable items: `g010` is the one whose five changed. If it answers with the
  glossary and declined before, that is a new fabrication and is reported beside the
  reading, whatever the reading is.
- Control check: `before` delivered within 5 of 46/88, the Mac's last two sittings on
  these pages (`oracle.Darwin-arm64*.json`). Outside it: record it and read nothing else.
- Prediction: 3 fixed (`g009 g020 g052`), `g057` unsure, 0-1 broken. Known going in:
  in the correct-page run, with an answer page inserted at rank 5, qwen answered
  `g009 g020 g052` and timed out on `g057`. That is why the prediction is not 4.
This is a Mac run, so the result is a Mac screen.

RESULT, 2026-12-06, Mac (`glossary-answers.Darwin-arm64.json`), 126 calls, 2 timed out:
- Before 45/89, with the glossary 46/89. Over the 22 usable changed items: 3 fixed
  (`g009 g020 g057`), 2 broken (`g017 g083`), p = 1. Under the pre-written rule:
  NO READING, between the two bars. The bars were not moved.
- Control 45 against the reference 46: within tolerance. No unanswerable item was
  newly answered (`g010` declined in both arms).
- The prediction was wrong in which items moved: `g057` delivered, `g052` did not
  (its page at rank 5, declined), and 2 broke where 0-1 was predicted.
- Both broken items kept their answer page in the five (`g017` at rank 5 both times,
  `g083` rank 4 -> 5). The glossary changed the OTHER pages, and qwen declined. So a
  top-5 recall gain is not free: changing the company a page keeps can cost an answer
  it already gave. The retrieval gate cannot see this; it only checks the page is there.
- `g004` timed out in the glossary arm and `g079` in both, so they are left out.

HOSTED ARM, RULE AND PREDICTION WRITTEN BEFORE ITS FIRST CALL (2026-12-06):
The live page serves `nvidia/nemotron-3-ultra-550b-a55b`, not qwen, and it declines
far less often, so the qwen result says little about what a visitor gets. Same
design, same pages, same prompt, same bars (fixed - broken >= 2 with broken <= 1
reaches answers; <= 0 does not; 1 is no reading), one sitting, 124 free NVIDIA calls
(all 100 on the before pages, the 24 changed on the glossary pages). Control: before
delivered within 5 of 52, its correct-page run's control on these exact pages
(`oracle.nemotron-3-ultra-550b-a55b.json`). Rows: `glossary-answers.<model>.json`.
Prediction: 4 fixed (`g009 g020 g052 g057`: in the correct-page run this model
answered all four with an answer page at rank 5), 0 broken (it answered `g017` and
`g083` with their pages there), so THE GAIN REACHES ANSWERS on the hosted model.

HOSTED RESULT, 2026-12-06 (`glossary-answers.nemotron-3-ultra-550b-a55b.json`), 124 calls,
none failed:
- Before 51/91, with the glossary 55/91. Over the 23 usable changed items: 4 fixed
  (`g009 g020 g052 g057`), 0 broken, p = 0.125. Under the pre-written rule: THE GAIN
  REACHES ANSWERS (not proven: 4 with none lost has a one-in-eight chance under no effect).
- Control 51 against the reference 52: within tolerance. `g010` declined in both arms.
- The prediction was right on every item. All four fixed answers cite a source; `g057`
  is a hedged answer (no deprecation warning documented, then the error the page shows).
  Correctness was not checked by running them.
- So the two broken items in the local run are a property of qwen, not of the pages:
  this model answered `g017` and `g083` on both fives.

    uv run python -m rag.glossary_answers            # run (resumable), then report
    uv run python -m rag.glossary_answers --report   # report from the saved rows only
    uv run python -m rag.glossary_answers --model nvidia/nemotron-3-ultra-550b-a55b [--report]
"""

from __future__ import annotations

import json
import pathlib
import sys
import time

from rag import ask, faithful, score
from rag.oracle import NoAnswer, delivered, hosted_generate, prompt
from rag.screen import CONTROL as HOSTED_MODEL

DELIVERABLES = pathlib.Path(__file__).resolve().parent.parent / "deliverables"
BEFORE_PAGES = DELIVERABLES / "nemotron-all-phase6.json"  # pre-glossary fives, checked equal to the old baseline
AFTER_PAGES = DELIVERABLES / "gate-baseline.json"
CONTROL_REFERENCE = 46  # of 88 usable, both Mac sittings of the correct-page run's control
# Each generator's control is checked against its own last sitting on these pages:
# 46 is qwen on the Mac, 52 is the hosted model's correct-page control.
REFERENCES = {ask.MODEL: CONTROL_REFERENCE, HOSTED_MODEL: 52}
CONTROL_TOLERANCE = 5
ARMS = ("before", "glossary")


def rows_path(machine: str | None = None, model: str | None = None) -> pathlib.Path:
    """Local rows are named by machine; hosted rows by model (the Mac only sends them)."""
    if model and model != ask.MODEL:
        return DELIVERABLES / f"glossary-answers.{model.split('/')[-1]}.json"
    return DELIVERABLES / f"glossary-answers.{machine or faithful.machine()}.json"


def plan(items: list[dict], before: dict[str, list[str]], after: dict[str, list[str]]) -> list[dict]:
    out = []
    for it in items:
        b, g = list(before[it["id"]])[: ask.DEFAULT_K], list(after[it["id"]])[: ask.DEFAULT_K]
        answer = set(it.get("answer_chunks") or [])
        out.append(
            {
                "id": it["id"],
                "question": it["question"],
                "answerable": bool(it.get("answerable")),
                "before": b,
                "glossary": g,
                "changed": b != g,
                "page_before": bool(answer & set(b)),
                "page_glossary": bool(answer & set(g)),
            }
        )
    return out


def run(planned: list[dict], chunks: dict, *, generate=ask.generate, done=None, save=None, log=print) -> dict:
    rows = done or {a: {} for a in ARMS}
    for i, p in enumerate(planned, 1):
        for arm in ARMS if p["changed"] else ("before",):
            if p["id"] in rows[arm]:
                continue
            started = time.monotonic()
            try:
                text, timings = generate(prompt(p["question"], p[arm], chunks))
                row = {"answer": text, "refused": ask.refused(text), "failed": False, "timings": timings}
            except (OSError, NoAnswer, KeyError, IndexError, TypeError) as exc:
                row = {"answer": "", "refused": False, "failed": True, "error": type(exc).__name__}
            row.update(id=p["id"], hits=p[arm], seconds=round(time.monotonic() - started, 1))
            rows[arm][p["id"]] = row
            state = "FAILED" if row["failed"] else ("declined" if row["refused"] else "answered")
            log(f"  {i:3}/{len(planned)} {p['id']} {arm:8} {state}")
            if save:
                save(rows)
        if not p["changed"] and p["id"] in rows["before"] and p["id"] not in rows["glossary"]:
            rows["glossary"][p["id"]] = {**rows["before"][p["id"]], "copied_from_before": True}
            if save:
                save(rows)
    return rows


def report(planned: list[dict], rows: dict, out=print, model: str = ask.MODEL) -> dict:
    control_reference = REFERENCES[model]
    complete = all(p["id"] in rows["before"] and p["id"] in rows["glossary"] for p in planned)
    failed = sorted({i for arm in rows.values() for i, r in arm.items() if r["failed"]})
    ans = [p for p in planned if p["answerable"] and p["id"] not in failed]
    b_del = sum(delivered(rows["before"].get(p["id"]), p["page_before"]) for p in ans)
    g_del = sum(delivered(rows["glossary"].get(p["id"]), p["page_glossary"]) for p in ans)
    paired = [p for p in ans if p["changed"]]
    fixed = [
        p["id"]
        for p in paired
        if delivered(rows["glossary"].get(p["id"]), p["page_glossary"])
        and not delivered(rows["before"].get(p["id"]), p["page_before"])
    ]
    broken = [
        p["id"]
        for p in paired
        if delivered(rows["before"].get(p["id"]), p["page_before"])
        and not delivered(rows["glossary"].get(p["id"]), p["page_glossary"])
    ]
    new_fabrications = [
        p["id"]
        for p in planned
        if not p["answerable"]
        and p["changed"]
        and p["id"] not in failed
        and rows["before"].get(p["id"], {}).get("refused")
        and not rows["glossary"].get(p["id"], {}).get("refused", True)
    ]
    p_value = score.mcnemar_exact(len(fixed), len(broken))
    out(f"GLOSSARY ANSWERS, {model}, shipped prompt{'' if complete else '  -- INCOMPLETE'}")
    out(f"  items: {len(planned)}; five pages changed by the glossary: {sum(p['changed'] for p in planned)}")
    out(f"  failed calls, item left out of both arms: {len(failed)} ({' '.join(failed) or '-'})")
    out(f"  end to end = answer page in the prompt AND answered, over {len(ans)} usable answerable items:")
    out(f"  before the glossary:  {b_del}/{len(ans)} = {b_del / max(1, len(ans)):.2f}")
    out(f"  with the glossary:    {g_del}/{len(ans)} = {g_del / max(1, len(ans)):.2f}")
    out(
        f"  paired over the {len(paired)} usable answerable items whose five changed: "
        f"{len(fixed)} fixed, {len(broken)} broken, exact McNemar p = {p_value:.2g}"
    )
    out(f"    fixed:  {' '.join(fixed) or '-'}")
    out(f"    broken: {' '.join(broken) or '-'}")
    out(f"  unanswerable item newly answered with the glossary: {' '.join(new_fabrications) or 'none'}")
    drift = abs(b_del - control_reference)
    out(
        f"  control check: {b_del} vs the reference {control_reference} "
        f"-> {'within' if drift <= CONTROL_TOLERANCE else 'OUTSIDE'} {CONTROL_TOLERANCE}"
    )
    gain = len(fixed) - len(broken)
    if not complete:
        verdict = "no reading: the run is incomplete"
    elif drift > CONTROL_TOLERANCE:
        verdict = "no reading: the control moved outside its tolerance"
    elif gain >= 2 and len(broken) <= 1:
        verdict = "THE GAIN REACHES ANSWERS"
    elif gain <= 0:
        verdict = "IT DOES NOT REACH ANSWERS"
    else:
        verdict = "no reading: between the two pre-written bars"
    out(f"  reading (rule written before the run): {verdict}")
    return {
        "before": b_del,
        "glossary": g_del,
        "usable": len(ans),
        "fixed": fixed,
        "broken": broken,
        "new_fabrications": new_fabrications,
        "p": p_value,
        "verdict": verdict,
    }


def main() -> None:
    argv = sys.argv[1:]
    items = [i for i in score.load_golden() if i.get("verified_by") == "human"]
    chunks = score.load_chunks()
    before = {r["id"]: r["hits"] for r in json.loads(BEFORE_PAGES.read_text())["rows"]}
    after = {r["id"]: r["hits"] for r in json.loads(AFTER_PAGES.read_text())["rows"]}
    planned = plan(items, before, after)
    model = argv[argv.index("--model") + 1] if "--model" in argv else ask.MODEL
    if model not in REFERENCES:
        sys.exit(f"no control reference for {model}; add one before its first run")
    path = rows_path(model=model)
    rows = json.loads(path.read_text())["rows"] if path.exists() else None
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


if __name__ == "__main__":
    main()
