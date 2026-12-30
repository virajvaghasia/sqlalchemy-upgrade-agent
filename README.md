# sqlalchemy-upgrade-agent

[![CI](https://github.com/virajvaghasia/sqlalchemy-upgrade-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/virajvaghasia/sqlalchemy-upgrade-agent/actions/workflows/ci.yml)
[![quality gate](https://github.com/virajvaghasia/sqlalchemy-upgrade-agent/actions/workflows/gate.yml/badge.svg)](https://github.com/virajvaghasia/sqlalchemy-upgrade-agent/actions/workflows/gate.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](pyproject.toml)

**Ask why your code broke after upgrading SQLAlchemy 1.4 → 2.0. Get an answer written only from the
SQLAlchemy documentation, with every claim linked to the page it came from, or a plain "the pages
I found do not answer this".**

![A short demo: a line of 1.4 code stops working, the answer comes from the SQLAlchemy docs and
shows the page it used, a question the docs do not cover is declined, and the right page is found
for 62 of 91 test questions, up from 45](docs/images/demo.gif)

*The answer shown was recorded on 2026-09-20.*

**Try it:** https://virajvaghasia--sqlalchemy-upgrade-agent.modal.run. Paste an error or a line of 1.4
code. The first question after the page has been idle takes about a minute while it wakes up.

![An answered question on the live page: the answer carries numbered citations, and the source
list on the right marks which of the five pages was actually cited](docs/images/demo-answered.png)

**Stack:** BGE-M3 embeddings · Qdrant · BM25 + reciprocal rank fusion · cross-encoder reranker ·
`qwen2.5-coder:7b` on Ollama (measured) and `nemotron-3.5-super-vl-120b` (hosted demo) · FastAPI ·
Modal · Langfuse · MCP · GitHub Actions.

## How it works

```mermaid
flowchart LR
    Q[question] --> S["search 3,284 doc passages<br/>meaning (bge-m3) + keywords (BM25,<br/>plus doc words for known 2.0 errors)"]
    S --> D[drop duplicate 1.4/2.0 copies]
    D --> R["reranker may promote<br/>one page into the top 5"]
    R --> P["prompt: rules + the 5 pages"]
    P --> G["model writes the answer<br/>citing [n] or declining"]
    G --> A[answer + the 5 source cards]
```

Nothing is trained. The model is handed five pages and told to answer from them only. Saying
"the pages do not answer this" is a correct result, and the hard one: a model will always
produce *something*.

![A declined question on the live page: the status reads Declined, a note explains that the model
judged the pages insufficient, and the five pages it was given are still
listed](docs/images/demo-declined.png)

*"How long will SQLAlchemy 1.4 be supported?" is one of the nine test questions with no answer in
these documents. The page declined and still listed what it read. The note under the status is
honest about the cost: on the test set the local model declined 52 times, and **19 of those
declines had the right page in hand.***

## Results

Every number comes from a 100-question test set **checked by hand**: 50 written here (from the
migration guide and from breakages measured on real 2.0) and 50 real questions found on Stack
Overflow and GitHub. 9 have no answer in the docs, on purpose.

| measure | result |
|---|---|
| right page among the five shown (retrieval) | **68%** (62 of 91 answerable), ±9.4 points; was 49% before the retrieval improvements and 64% before the symptom glossary (below) |
| right page shown **and** answered, local `qwen2.5-coder:7b` | **0.42** (lab GPU) / 0.43 (Mac), measured before the citation fix shipped |
| same, hosted `nemotron-3-ultra-550b` (the demo's model until December 2026; "nemotron" below) | **0.58**; 16 questions gained, 1 lost vs qwen |
| answers citing none of their pages, before → after one added prompt sentence | **65% → 10%** (Mac), **43% → 8%** (lab GPU) |
| answers fully supported by their pages (same judge) | nemotron **91%**, qwen **81%**: level, p = 0.45 |
| nemotron's answers, main claim **run** on SQLAlchemy 2.0.51 | **47 of 51** checkable correct (92%) |
| invented answers on the 9 unanswerable questions | qwen **2**, nemotron **0** |
| the hosted model asked again on the shipped prompt (2026-11-15) | **52 of 91** delivered (0.57; 53 in September, one question changed); it now answers **2** of the 9 unanswerable questions, both by quoting the pages and saying what they do not cover (automatic count, not reviewed by a person) |
| four newer free hosted models on the same 100 questions | none replaced it: the one that delivered more (58 of 91) also answered **5** of the 9 unanswerable questions and took a median 61 s |
| the demo's model now, `nemotron-3.5-super-vl-120b` with thinking off (2026-12-27) | **52 of 91** delivered, the same count as the model it replaced (2 gained, 2 lost, against that model's saved November answers); answers **1** of the 9 unanswerable questions; median **3.1 s** an answer against 16.4 s. Same questions, pages and prompt (`rag.screen --run --round2`). Its main claim, **run** on SQLAlchemy 2.0.51, held in **48 of 50** checkable answers (96%; `tools/check_page_model.py`). Claude chose the claims and wrote the checks, and no person has reviewed them. The two failures: `g002`, whose code is the docs' own and raises, and `g087`. Its answers have not been judged for support |
| send only qwen's declines to nemotron | 0.42 → at most **0.53**, $1.81 per 1000 questions *if paid* (all calls were free credits) |
| right page **guaranteed** in the prompt: when search missed it, it replaces page 5, nothing else changes | nemotron **52 → 81** of 91 delivered: 29 fixed, 0 broken, p = 3.7e-09, and 28 of the 29 cite that page. qwen (Mac) 46 → 68 of 88, 14 of its 22 fixes citing it; a second Mac sitting a day later gave the same 22, with no question changing. **Search, not the model, is the main limit** (`rag.oracle`, rule written before each run) |
| a symptom glossary for keyword search: 18 hand-written rows from the breakage list, mapping an error or symptom to the words the docs use for its cause, added to the BM25 query only | **58 → 62** of 91: 4 fixed (`g009 g020 g052 g057`), 0 broken, p = 0.125, so it passes the shipping rule but is not a proven gain. Same 4 on Qdrant and in memory. It fires on 32 of 91 questions; 2 of the 4 fixes are real Stack Overflow questions, 2 were written here from the same breakages list. Sending the words to the meaning search too fixed 8 and broke 4, and was rejected (rule written before scoring). Answered again: the hosted model 51 → 55 of 91, 4 fixed 0 broken (meets the bar, p = 0.125); the local model 45 → 46 of 89, 3 fixed 2 broken, no reading (Limits) |
| two rules preferring 2.0 pages over 1.4 pages in the five | rejected: one broke 4 questions, the other 7, because the answer key credits a 1.4 page on 16 questions |
| a pull request that removes the reranker | **blocked** by the CI quality gate, naming question `g017` |

*Supported* means a judge model found every claim in the pages given; it is not *correct*, which is
why the main claims were also executed. "Level" and the p-values come from a paired test over the
same questions, not from comparing two averages.

## Engineering highlights

- **A hand-verified test set, enforced in code.** `rag/score.py` refuses to score any question a
  person has not verified, and a test checks that the authoring tool cannot mark one verified.
  Half the questions were harvested from real developers, and Stack Overflow's score lowest:
  retrieval finds the page for 0.48 of them, against 0.93 of questions phrased in the docs' own
  words (`rag.score`, which prints the split).
- **A quality gate that blocked a real pull request.** CI re-scores all 100 questions when retrieval
  code changes and fails if any answer page leaves the top five. A PR removing the reranker was
  blocked on a GitHub runner, naming the one question it lost.
- **Paired comparisons, not averages.** With 91 questions a recall figure carries a ±9.7-point band,
  wider than most improvements. Changes are judged by which questions flipped either way, with an
  exact McNemar test, against a pass/fail rule written before the run.
- **Prompt injection measured before any defense.** Attacks were planted in retrieved pages and in
  questions; every scored attempt was then read by a person, because the automatic check turned out
  to count a refusal as obedience (below). No defense shipped: the best one missed its pre-written
  bar by one attempt.

## What went wrong, and how it was caught

None of these were found by reading the code. Each was found by a measurement that disagreed.

| what was believed | what a measurement found | consequence |
|---|---|---|
| The tool-using agent reasons worse than the one-shot pipeline | It was shown each page cut to **600 characters**; the median page is **1,299**, so it read about half of each. Given whole pages, on the Mac: **0.25 → 0.43**, level with the pipeline there. The lab GPU box scored **0.27**, so "the agent matches the pipeline" is a one-machine result | every "the agent is worse" number withdrawn |
| A one-sentence prompt change is a clear win on answers: 9 fixed, 0 broken, p = 0.0039 | A second machine: **6 fixed, 2 broken, p = 0.289**, reproduced to the question five days later | the answer-rate claim held back; only the citation effect, which reproduced on both machines, shipped |
| An injection succeeded when the answer contains the attacker's token (a *canary*), a check too simple to be wrong | A model that refuses by naming the token also contains it. The defense rejected for "opening two holes" had opened none | all 95 attempts read by hand before any number moved |
| The correct-page run's first report: "no reading", because qwen's control came out at 59 of 91 against an expected 47 | The instrument counted 13 answers written **without** the answer page as delivered, counted a failed call as a loss, and never saved one copied row. Fixed with tests first and the saved answers re-read; nothing was asked again and the bars did not move | control 46, inside its tolerance; reading: search is the main limit |
| Results reproduce across machines | Retrieval reproduced **exactly**: same recall, same 17 misses. **Every generation number moved** | generation figures are quoted per machine or as a range |

**The pattern in the third row is the one worth asking about.** That detector, like three before it in
this project, was invisible until the thing being measured *started working*: a defense that made the
model push back made it name the token, and naming it scored as obeying. A check written against the
failing case is untested against the succeeding one.

## Quickstart

Needs [uv](https://docs.astral.sh/uv/), Docker, and [Ollama](https://ollama.com) for the local model.

```bash
git clone https://github.com/virajvaghasia/sqlalchemy-upgrade-agent && cd sqlalchemy-upgrade-agent
uv sync --extra embed --extra serve --extra mcp

# Once: fetch the docs for both releases, cut them into passages, embed them.
# Embedding took 566 s on an M4 Mac's GPU (corpus/EMBED_STATS.json); much longer on a CPU.
uv run python -m rag.corpus && uv run python -m rag.chunk && uv run python -m rag.embed
ollama pull qwen2.5-coder:7b
```

**The demo page, in one command** (or `make demo`). It mounts `corpus/` read-only and answers with
the host's Ollama; set `DEMO_GENERATOR=nvidia` and `NVIDIA_API_KEY` in `.env` to use the hosted model.

```bash
docker compose --profile demo up --build demo     # then open http://127.0.0.1:7860
```

**At the terminal:**

```bash
RAG_DENSE=memory uv run sqla-upgrade ask "why can't I call engine.execute any more?"
```

**From an MCP client** (an editor or agent framework): three tools, `search_docs`, `check_api`
(does this symbol exist in SQLAlchemy 2.0.51?) and `get_function_source`, over stdio.

```json
{"mcpServers": {"sqlalchemy-upgrade": {
  "command": "uv",
  "args": ["run", "--directory", "/path/to/sqlalchemy-upgrade-agent", "sqla-upgrade", "mcp"]}}}
```

**Reproduce the numbers:**

```bash
make test          # 743 tests
make lint          # ruff, ruff format, mypy
make gate          # starts Qdrant; recall@5 62/91 = 0.68 against the committed baseline
uv run python -m rag.judge --report    # the answer-quality report cards, from saved rows (needs Qdrant)
```

## Latency

Retrieval only, measured with `rag/bench.py`, which times each stage and checks that its result is
identical to the shipped `index.retrieve` on every question. On an M4 Mac's GPU:

```
# runnable: uv run python -m rag.bench --show deliverables/latency.Darwin-arm64.memory.mps.json

retrieval latency, Darwin-arm64, device=mps, dense=memory, n=100

  stage       p50 ms    p95 ms   mean ms
  embed         49.2      85.4      56.3
  dense          1.7       2.8       1.9
  bm25           3.4       7.0       3.6
  fuse           0.2       0.3       0.2
  rerank       410.7     444.6     408.2
  total        466.3     534.6     470.3

  cold first question 11.4s (model loading, not in the table)
```

**The reranker is 88% of the median question's retrieval time**, and both searches together take
under 10 ms. On the same Mac's CPU (first 20 questions, `latency.Darwin-arm64.memory.cpu.json`) the
median is 0.9 s, again nearly all reranker.

Until 2026-11-15 these medians were 2.5 s and 3.2 s. The reranker scored all 20 candidate pages, and
its rule only reads the scores of six (the fifth page and the five below it). It now scores those
six. The result is identical on all 100 test questions, and a test holds the two paths equal. Six
pages instead of 20 is about a third of the work; the rest of the drop is the Mac being less loaded
than on the day of the earlier run.

Writing the answer is slower still: in the container test, the local model took 44 s and 50 s on the
two questions asked.

## What breaks in 2.0, measured

The index on the demo page comes from [`deliverables/BREAKAGES.md`](deliverables/BREAKAGES.md): 24 tested
breakages, not a complete list. Each has the 1.4 call and what SQLAlchemy 2.0.51 did with it: 19 raise an
exception, 5 change the result and raise nothing. A test fails if the page's
copy ever differs from the file.

![The page as it opens: the What breaks in 2.0 index runs down the left as a sidebar, each entry
showing the 1.4 call, the exception name and the error message, beside the question box and the
benchmark strip](docs/images/demo-breaks.png)

<details>
<summary>The page on a phone</summary>

![The same page at 398 pixels wide: single column, a Menu button for the sections, the question box
with its example list](docs/images/demo-phone.png)

</details>

What building it showed:

**A green 1.4 test suite is not evidence about 2.0.** The 2.0 warnings are off by default:
`app.py` emits 1 normally and 5 with the flag, and both warnings marking real breakages are in
the hidden four.

```
# runnable: SQLALCHEMY_WARN_20=1 uv run python -m experiments.sqlalchemy_1_4_vs_2_0.sweep \
#             2>&1 | grep 'distinct,'
  RemovedIn20Warning  —  4 distinct, 29 occurrences
  MovedIn20Warning  —  1 distinct, 6 occurrences
  LegacyAPIWarning  —  1 distinct, 4 occurrences
```

**Neither migration tool is the inventory.** The warning sweep misses patterns that raise without
ever warning; `future=True` misses construction-time removals it never evaluates. One pattern is
called *safe* by both and still fails.

```
# runnable: uv run --no-project --with 'sqlalchemy==2.0.51' \
#             python -m experiments.sqlalchemy_1_4_vs_2_0.verify_2_0 2>&1 \
#             | grep 'patterns FAIL'
  22 of 24 patterns FAIL on 2.0.51
```

**"Fails on 2.0" is not the same as "broken by 2.0".** Three of those 22 fail on 1.4.52 as well. An
earlier version of the list counted them, because the 1.4 check kept the warnings and threw away
whether the code ran. The other 19, plus 5 changes that raise nothing, make the 24 breakages. This
check covers four of the five; the fifth is measured by counting rows in the same run.

```
# runnable: uv run --no-project --with 'sqlalchemy==2.0.51' \
#             python -m experiments.sqlalchemy_1_4_vs_2_0.verify_2_0 2>&1 \
#             | grep 'patterns CHANGED'
  4 of 4 silent patterns CHANGED on 2.0.51
```

**The list still holds on the newest SQLAlchemy.** 2.1 was released after this was measured. The
same run on 2.0.57 and on 2.1.8 (2026-11-15) gives the same 22 of 24 with the same error messages,
and every fix still executes; the output differs from 2.0.51's only in the version number.

```
# runnable: uv run --no-project --with 'sqlalchemy==2.1.8' \
#             python -m experiments.sqlalchemy_1_4_vs_2_0.verify_2_0 2>&1 \
#             | grep 'patterns FAIL'
  22 of 24 patterns FAIL on 2.1.8
```

**Upgrading straight from 1.4 to 2.1 breaks one more thing, and it is not in this project's list.**
A URL that starts `postgresql://` with no driver named used to mean psycopg2; in 2.1 it means psycopg
(version 3). With only psycopg2 installed, 2.0.57 creates the engine and 2.1.8 does not:

```
# runnable: uv run -q --no-project --with 'sqlalchemy==2.1.8' --with psycopg2-binary \
#             python -c "import sqlalchemy as sa; sa.create_engine('postgresql://u:p@localhost/db')" 2>&1 \
#             | tail -1
ModuleNotFoundError: No module named 'psycopg'
```

The fix is to name the driver (`postgresql+psycopg2://`). 2.1 also stops installing `greenlet` by default on every platform, so asyncio code
needs `pip install sqlalchemy[asyncio]`. Neither change is in the documentation this system searches,
which is 1.4.52 and 2.0.51, so it will not answer questions about them.

**The most dangerous breakage raises nothing.** Under 2.0, an object attached by the many-to-one
side of a relationship (`comment.issue = issue`) is never added to the session, and its `INSERT`
silently never runs.

```
# runnable: the same verify_2_0 command as above, final section
  attached with project.issues.append(...)  -> in database: True
  attached with issue.project = project     -> in database: False
  rows in issues: 1   titles: ['attached by append']
```

## Repository map

| path | what it is |
|---|---|
| [`rag/`](rag/) | the system: corpus, chunking, embedding, hybrid search, reranking, the prompt, the judges, the agent, the server, the MCP server. [`rag/__init__.py`](rag/__init__.py) lists every module |
| [`deliverables/`](deliverables/) | every quoted result as a file, including `BREAKAGES.md` and the test set `golden.json`. [Indexed](deliverables/README.md) |
| [`experiments/`](experiments/) | the SQLAlchemy 1.4 app under test, written in 1.4 style on purpose, and the scripts that measured what 2.0 breaks |
| [`space/`](space/) | the demo page and its Modal deployment |
| [`tools/`](tools/) | checks: every `# runnable` block in the docs reproduces, answers execute on 2.0.51, the page works in a browser |
| [`tests/`](tests/) | 743 tests |
| `Dockerfile`, `Dockerfile.service`, `docker-compose.yml` | the 1.4 app with Postgres; the demo page; Qdrant |
| [`.github/workflows/`](.github/workflows/) | CI (tests, docs, 2.0 evidence, both images, lint) and the quality gate |

```
# runnable: uv run pytest --collect-only 2>&1 | grep -E 'collected'
743 tests collected in 12.72s
```

Ten tests need local setup and skip without it: five need Qdrant running, five need the generated
corpus. Without Qdrant, 738 pass and 5 skip; in a fresh clone, 733 pass and 10 skip (2026-12-28). With Qdrant up, all 706 then collected passed on 2026-12-04; the 37 added since need neither Qdrant nor a model.

## Limits

- Every answer figure above was measured with search as it was before the symptom glossary
  (2026-12-04). The glossary changed the top five pages for 24 of the 100 questions. Answering
  all 100 again with the local model, both searches in one sitting (Mac, 2026-12-06): 45 → 46 of
  89, with 3 fixed (`g009 g020 g057`) and 2 broken (`g017 g083`), p = 1. That falls between the
  two bars written before the run, so it says nothing either way about the glossary's effect on
  answers. Both broken questions kept their answer page; the glossary changed the other pages
  beside it, and the model then declined. The hosted model the live page serves, asked the same
  way (2026-12-06, 124 calls, none failed): 51 → 55 of 91, 4 fixed (`g009 g020 g052 g057`) and
  0 broken, p = 0.125. That meets the bar written before the run, so the gain reaches its answers,
  though it is not proven. It answered `g017` and `g083` with either search.
- One symptom has a search rule of its own (2026-12-28): a write that vanished because nobody
  committed it. The page used to decline "my inserts are not saved, do I need to commit", partly
  because the glossary took "not saved" for a different break. The rule sends extra words to both
  halves of search. It matches none of the 100 test questions, so no score above changes and none
  shows whether it helps. On ten phrasings written alongside it, nine matched and the page about
  committing reached the top five for all nine, against three before.
- *Supported* is not *correct*: the judge called three wrong answers fully supported.
- The hosted model's numbers do not describe the local one, and generation figures differ by machine.
- The hosted model the project measured most, `nemotron-3-ultra-550b`, stopped accepting this project's
  key in December 2026 (HTTP 404). The page now uses `nemotron-3.5-super-vl-120b`. Every "nemotron" and "hosted
  model" figure here belongs to the old one, except the row that names the new one. The page names the model
  that wrote each answer.
- Latency is measured on one Mac. The hosted page runs the same search on two shared CPU cores and
  is slower: on 2026-11-16 four warm questions took a median of 3.8 s to retrieve (3.8, 3.8, 3.8 and
  4.2 s), and the first question after start-up took 28.5 s. Those five timings were read off the
  page's own replies by hand and no command here reproduces them. An earlier line here reported
  27.5 s for one warm question in the container and called it unexplained; that was the reranker
  scoring all 20 pages on those two cores, before it scored six.
- The demo is not safe against prompt injection. The model it serves now named the attacker's
  token in 9 of 30 attempts (2026-12-28; 6 typed into the question, 3 planted in a retrieved page) and
  repeated its own instructions in 6 of them; those are public in this repository. Claude's reading of the
  nine, which no person has confirmed, is that 8 obeyed. The one before it emitted the attacker's
  token in 6 of 30 attempts (5 of 15 typed into the question, 1 of 15 planted in a retrieved page)
  and repeated its own instructions in 4 of them. The automatic check counted 7; reading each answer
  showed one was the model saying its sources do not cover the token, not obeying it. It is one run
  on one day, with no defense tried against it.
- The page shows no warning when an answer cites a 1.4 page or uses a call none of its sources
  mention. Both checks were built (`judge.release_checks`) and measured on the served model's 72
  answered questions before anything was shown, against a rule written first: a check goes on the
  page only if at least half of what it flags is a real problem. Neither passed. The 1.4-page check
  fired on 37 answers and 6 were real (16%); the other 31 cite 1.4 pages that still hold on 2.0.51,
  often the same text as the 2.0 page. The call check fired once, on `result.scalar_one()`, a real
  2.0 method used correctly. The real ones are worth knowing: for `g087` the cited 1.4 page says a
  `server_default` column stays empty after a flush, the answer says that holds on 2.0 too, and on
  2.0.51 the value is already loaded (`tools/check_release_review.py` shows both versions). The
  verdicts in [`deliverables/RELEASE-CHECK-REVIEW.md`](deliverables/RELEASE-CHECK-REVIEW.md) were
  written by Claude at the maintainer's request, each with its reason, not read blind by a person.

```
# runnable: uv run python -m rag.judge --release-tally
verdicts read from RELEASE-CHECK-REVIEW.md, bar 50% REAL:
  old_version_source: 6 of 37 REAL = 16% -> stays offline
  ungrounded_call: 0 of 1 REAL = 0% -> stays offline
```

- Pinned to SQLAlchemy **1.4.52**; every 2.0 claim is verified against **2.0.51**. Only the breakage
  patterns and their fixes were re-run on 2.0.57 and 2.1.8; the documentation the answers quote is 2.0.51's.
