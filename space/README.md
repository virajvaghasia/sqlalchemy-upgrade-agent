# SQLAlchemy 1.4 → 2.0 upgrade assistant

Ask about 1.4 code that broke on SQLAlchemy 2.0. The answer cites numbered documentation pages, and
every page it was given is shown beside it (below it on a phone).

**How it works.** Hybrid search (dense BGE-M3 + BM25, cross-encoder at the fifth seat) over 3284
chunks of the SQLAlchemy 1.4 and 2.0 documentation finds five pages; a language model answers
from those pages only, citing them, and says so when they do not answer.

**What is measured, and what is not.** Retrieval puts the verified answer page in the top five for
68% of the 91 answerable questions in a hand-verified 100-question golden set (64% when the answers below were measured). End to end, with
`qwen2.5-coder:7b`, 42% of those questions got an answer with the right page in hand (lab machine).
**This page uses a different generator** (`nvidia/nemotron-3.5-super-vl-120b-a12b`, thinking off), because this
hosting cannot run the local model. On the same 100 questions (2026-12-27) it gave an answer, with the right
page in hand, on **52 of 91**, and answered 1 of the 9 the docs cannot answer. Run on
SQLAlchemy 2.0.51, the main claim held in 48 of the 50 answers that could be checked.

Source, measurements and every decision behind them: https://github.com/virajvaghasia/sqlalchemy-upgrade-agent

**Run it locally.** From a checkout of the repository: `docker compose --profile demo up --build demo`,
or `sqla-upgrade serve`. From this bundle: `pip install -r requirements.txt && python web.py`. Either
way, open http://127.0.0.1:7860.
On a server set `HOST=0.0.0.0` and `PORT`, and the secret `NVIDIA_API_KEY`; without the key the
page says it is missing. `DEMO_GENERATOR=ollama` uses a local `qwen2.5-coder:7b` instead, the
measured generator, and then the page's notice says so.

**Public demo (Modal):** https://virajvaghasia--sqlalchemy-upgrade-agent.modal.run — same page,
NVIDIA generator, in-memory search. Redeploy from the repo:

```bash
uv run python space/build.py
uv run --with modal modal deploy space/modal_app.py
```
