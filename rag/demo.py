"""Phase 6, Step 4 — the public demo's logic: one question in, a cited answer out.

The server (`space/web.py`) is a thin wrapper around `answer()`. The logic
lives here, inside the tested package, so the demo is covered by the same suite
as everything it reuses.

WHAT THE DEMO RUNS, AND WHAT IT DOES NOT

- **Retrieval is exactly the graded path**: `index.retrieve` with hybrid BM25,
  twin collapse and the seat-5 reranker. The only change is where dense search
  runs: `RAG_DENSE=memory` instead of Qdrant, and that was gated against the
  golden baseline before it was allowed here (broken 0, moved 0).
- **The prompt is the shipped one**: `ask.SYSTEM` and `ask.build_prompt`.
- **The generator depends on where it runs, and the page says which.**
  `backend="ollama"` (a local run) uses `qwen2.5-coder:7b` through `ask.generate`,
  the generator the 0.42 was measured on. `backend="nvidia"` (a hosted page) uses
  `nvidia/nemotron-3-ultra-550b-a55b`, because NVIDIA's API serves no qwen; that
  model was measured on all 100 golden questions in Step 4d, and the page
  quotes those numbers, not the 0.42.

RATE LIMITS ARE A CHOICE, NOT A MEASUREMENT

A public page spends the maintainer's free NVIDIA credits. The two numbers below bound
that spend; they were picked, not derived, and changing them changes nothing
this repo has measured.
"""

from __future__ import annotations

import ast
import contextlib
import html
import json
import math
import os
import queue
import re
import threading
import time
import urllib.error
import urllib.request

from rag import ask

# The page's generator. NOT the judge: `openai/gpt-oss-20b` grades Phase 6's
# answers, and a page that writes with its own grader is the self-scoring shape
# the local judge was chosen from a different family to avoid.
#
# Repointed 2026-09-16. The previous model, nvidia/nemotron-3-ultra-550b-a55b,
# began returning HTTP 404 "Specified function ... not found for account" on this
# key -- while still being listed by GET /v1/models. Measured that day: three
# models answered on the same key in the same minute and five 404'd, so it is
# per-model entitlement, not credits and not an outage.
# The sentence, on a second provider: a pinned id is a promise about a name,
# not a service.
# 2026-09-21: `deepseek-v4-flash-0731` left the NVIDIA catalog entirely -- `/v1/models` no longer
# lists it and the endpoint answers 410 Gone -- so the live demo stopped answering. Repointed to
# the model this project actually MEASURED (0.58 end to end, 91% faithful on all 100), which was dropped
# on 2026-09-16 only because it was briefly uncallable on this key and answers in ~1.3s again.
# The sentence, for the third time: a pinned id is a promise about a name, not a service.
# ORDERED FALLBACK. Two hosted models have now disappeared under this page (one to 404
# entitlement, one out of the catalog entirely), and each time the demo simply stopped
# answering until a human noticed. The page now walks this list and answers with the first
# model that responds, and SAYS WHICH ONE DID -- a fallback that quietly swaps the model
# behind an unchanged notice would be the measurement rule broken where a stranger reads.
#
# THE LIST WAS SCREENED ON 2026-11-15 (`rag/screen.py`, rows in deliverables/model-screen.json):
# the 100 test questions, the same five pages and the shipped prompt for every model.
#   - nemotron-3-super-120b was the second entry. It returns 404 on this key now and is gone.
#   - No newer free model earned the first place. glm-5.3-flash delivered more answers
#     (58 of 91 against 52) by almost never declining: it also answered 5 of the 9
#     questions the pages cannot answer, against 2, at a median of 61 seconds an answer.
#     laguna-xs-2.1 lost 17 questions and gained none. mistral-large-4 never answered a
#     real question. minimax-m3.1-flash got through 42 questions in two hours.
#   - nemotron-3.5-lightning is level with the first model where it answers (3 questions
#     gained, 2 lost), but 6 of its 100 replies were empty, one more than the screen's
#     limit of 5, so the screen does NOT endorse it. It stays because it was already
#     here and the alternative is no fallback at all: with it, a visitor gets an answer
#     most of the time when the first model is down; without it, never. An empty reply
#     now counts as the model failing (see `nvidia_post`), so the page shows its error
#     state instead of an empty answer.
#
# 2026-12-27, ROUND 2 (`rag.screen --run --round2`): the measured default, nemotron-3-ultra-550b,
# had returned 404 on this key since at least 12-26, and lightning took one to two minutes an
# answer, nearly all of it thinking. nemotron-3.5-super-vl-120b with thinking OFF delivered the
# same 52 of 91 as the lost model's saved run, answered 1 of the 9 unanswerable questions
# against 2, and took a median of 3.1 s. Lightning with thinking off is fast and useless here:
# 14 of 91. So lightning keeps thinking, and stays only as the last resort described above.
MODELS = [
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",  # no figure quoted: 6 of 100 replies empty
]
MODEL = MODELS[0]
# Asked with thinking switched off, which is how the screen measured them.
THINKING_OFF = {"nvidia/nemotron-3.5-super-vl-120b-a12b"}
# The default's slowest tenth took 7 s or more in the screen; past this it is stuck, not slow.
FIRST_TIMEOUT = 45
# 97 of the screen's 100 replies arrived within this; the other three took 14.6, 16.0 and 50.5 s.
SECOND_TRY_AFTER = 12
PREVIOUS_MODEL = "deepseek-ai/deepseek-v4-flash-0731"
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
KEY_VAR = "NVIDIA_API_KEY"

GLOBAL_PER_HOUR = 60  # chosen: every visitor together, per rolling hour
SESSION_MIN_SECONDS = 20  # chosen: one visitor cannot fire questions back to back
MAX_QUESTION_CHARS = 500  # the longest golden question is well under this

# Internal decision ids never appear in the notice a visitor reads. A visitor does
# not know what they are and never will, so a notice that cites one is showing its
# working to the wrong reader.
# WHETHER A QUESTION IS EVEN LOOKUP-SHAPED, decided before a model is called.
#
# Typing "Hello" used to cost 48 seconds, return five unrelated pages, and print the decline
# note -- which quotes a statistic about over-refusal ON REAL QUESTIONS. Attaching that to a
# greeting implies the documentation might have covered it. Three wrongs in one reply.
#
# The rule is deliberately dumb: a long sentence gets the benefit of the doubt, so does anything
# with code in it, and so does anything naming something in the library's vocabulary. A test
# asserts all 100 golden questions pass it, which is what makes the list defensible rather than
# invented -- only four of them are under 40 characters, and each names a term.
CODE_SHAPE = re.compile(r"[._()\[\]=]|\b\d+\.\d+\b")
TERMS = re.compile(
    r"sqlalchemy|session|query|engine|orm|relationship|backref|back_populates|select|insert|"
    r"update|delete|commit|rollback|flush|declarative|mapper|mapped|column|table|connection|"
    r"execute|autocommit|autobegin|autoflush|lazy|eager|joinedload|selectinload|subquery|join|"
    r"alembic|migrat|deprecat|warning|legacy|cursor|scalar|row|bind|metadata|schema|transaction|"
    r"yield_per|from_self|baked|hybrid|association|cascade|identity|detach|expire|pool|dialect|"
    r"psycopg|sqlite|postgres|mysql|python|import|attributeerror|typeerror|removedin|1\.4|2\.0",
    re.I,
)
MIN_SENTENCE = 40  # only 4 of the 100 golden questions are shorter, and all four name a term


def looks_like_a_lookup(question: str) -> bool:
    """Does this even name something the documentation could be searched for?"""
    q = (question or "").strip()
    return len(q) >= MIN_SENTENCE or bool(CODE_SHAPE.search(q)) or bool(TERMS.search(q))


NOT_A_LOOKUP = (
    "That does not look like a question about SQLAlchemy. Paste the error you got, or the 1.4 "
    "code that stopped working, and this will search the documentation for the page that covers "
    "it. The examples under the box are real questions it has been tested on."
)

MEASURED_MODEL_NOTICE = (
    "Answers here are written by `qwen2.5-coder:7b` on Ollama, the generator the project measured: "
    "0.42 end to end on the lab machine and 0.43 on the Mac, with the same retrieval and prompt."
)

# The page model's figures come from the round-2 screen. A test re-derives them from
# deliverables/model-screen.json, so they cannot drift from the rows.
HOSTED_NOTICE = (
    f"Answers here are written by `{MODEL}`. On the project's 100 test questions it gave an answer, with the "
    f"right page in front of it, on 52 of the 91 the docs can answer (2026-12-27), and it answered "
    f"1 of the 9 they cannot. The main claim of each of those 52 answers was run on SQLAlchemy 2.0.51 where "
    f"that was possible, and 48 of 50 held; the checks were written with AI help. "
    f"The system of record is `qwen2.5-coder:7b`, which scores 0.42 end to end, and that is the model the "
    f"answer figures on this page describe. The search has been improved since those scores."
)


def hosted_notice(model: str | None = None) -> str:
    """The notice for whichever hosted model actually produced the answer.

    The first model in `MODELS` has measured figures and the notice quotes them.
    A fallback has no score worth quoting, and the notice says so plainly rather than leaving the
    reader to assume the numbers above describe it.
    """
    model = model or MODEL
    if model == MODEL:
        return HOSTED_NOTICE
    return (
        f"Answers here are written by `{model}`, and **this page quotes no score for that "
        f"model**: on the project's test questions, 6 of its 100 replies came back empty. It answered "
        f"because `{MODEL}`, which was tested (52 of 91), did not respond. The system of record is `qwen2.5-coder:7b` at 0.42 end to end, and "
        f"that is the model the answer figures on this page describe. The prompt and the search have "
        f"both been improved since those scores."
    )


def langfuse_client():
    """The Langfuse client when its keys are in the environment, else None.

    Tracing is optional by design: tests, the lab and a local run have no keys and
    behave exactly as before. On Modal the keys come from the `langfuse` secret.
    Langfuse reads LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY and LANGFUSE_BASE_URL itself.
    """
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return None
    try:
        from langfuse import get_client
    except ImportError:
        return None
    return get_client()


def _observe(tracer, **kw):
    """A Langfuse observation, or a do-nothing stand-in when tracing is off."""
    return tracer.start_as_current_observation(**kw) if tracer else contextlib.nullcontext(None)


# What can go wrong, as a name a program can branch on. `answer()` puts one of
# these in `code` beside the sentence in `error`; `rag/server.py` maps each to an
# HTTP status. A declined answer is not here: declining is a correct result.
ERROR_CODES = (
    "empty_question",
    "question_too_long",
    "not_a_lookup",
    "not_configured",
    "rate_limited",
    "generator_unavailable",
)


class RateLimiter:
    """A rolling-hour global cap plus a minimum gap per session. `clock` is
    injectable so the tests need no sleeping."""

    def __init__(self, per_hour: int = GLOBAL_PER_HOUR, gap: float = SESSION_MIN_SECONDS, clock=time.monotonic):
        self.per_hour, self.gap, self.clock = per_hour, gap, clock
        self.calls: list[float] = []
        self.last: dict[str, float] = {}
        self.lock = threading.Lock()

    def check(self, session: str) -> str | None:
        """None if allowed (and the call is recorded), else the reason it is not."""
        return self.check_detail(session)[0]

    def check_detail(self, session: str) -> tuple[str | None, int | None]:
        """`(None, None)` if allowed (and the call is recorded), else the reason and
        the whole seconds until asking again can succeed. The server sends that
        number as `Retry-After`, so a client can wait instead of guessing."""
        with self.lock:
            now = self.clock()
            self.calls = [t for t in self.calls if now - t < 3600]
            if len(self.calls) >= self.per_hour:
                # The window reopens when its oldest call turns an hour old.
                wait = math.ceil(3600 - (now - self.calls[0])) if self.calls else 3600
                return ("The demo's hourly question limit is reached. Please try again later.", max(1, wait))
            last = self.last.get(session)
            if last is not None and now - last < self.gap:
                # Round UP: rounding to nearest told a visitor with 0.4 s left to "wait 0 seconds".
                wait = max(1, math.ceil(self.gap - (now - last)))
                return (f"Please wait {wait} second{'' if wait == 1 else 's'} before asking again.", wait)
            self.calls.append(now)
            self.last[session] = now
            return None, None


class EmptyReply(urllib.error.URLError):
    """A hosted model answered HTTP 200 with nothing to show. A `URLError` so that every
    handler written for "the model did not respond" covers it; a bare `ValueError` here
    used to escape those handlers when the last model in the list was the empty one."""


def nvidia_post(messages: list[dict], key: str, timeout: int = 180) -> dict:
    """One hosted call, trying each model in `MODELS` until one answers.

    The reply carries `_model`: which model produced it, so the page can name it.

    Successes AND failures are recorded (`rag/usage.py`): NVIDIA sends no
    rate-limit headers, so a 429 in that file is the only place "the limit was
    reached" is ever visible, and a 404 is how an entitlement disappears.
    """
    last: Exception | None = None
    for model in MODELS:
        try:
            if model == MODEL:
                return _first_of_two(messages, key, min(timeout, FIRST_TIMEOUT))
            return _ask_model(model, messages, key, timeout)
        except (urllib.error.URLError, TimeoutError) as exc:  # HTTPError and EmptyReply are URLErrors
            last = exc
    raise last if last is not None else RuntimeError("no hosted model configured")


def _ask_model(model: str, messages: list[dict], key: str, timeout: float) -> dict:
    """One request to one hosted model. Raises if there is no answer text to show."""
    from rag import usage as usage_mod

    body = {"model": model, "temperature": ask.TEMPERATURE, "max_tokens": 8192, "messages": messages}
    if model in THINKING_OFF:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    request = urllib.request.Request(
        NVIDIA_URL,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        usage_mod.record(model, None, "demo.nvidia_post", status=exc.code)
        raise
    except (urllib.error.URLError, TimeoutError):
        usage_mod.record(model, None, "demo.nvidia_post", status=None)
        raise
    choices = data.get("choices") or []
    if not choices or not ((choices[0].get("message") or {}).get("content") or "").strip():
        # 200 with no choices, or with a choice whose text is empty. Both seen live
        # (the second on 5 of 99 real questions to a reasoning model that spent its
        # whole budget thinking), and both indistinguishable from success unless
        # checked: the page would say "Answered" above nothing. Treat either as
        # this model failing and try the next one.
        usage_mod.record(model, data.get("usage"), "demo.nvidia_post", status=None)
        raise EmptyReply(f"{model} returned no answer text")
    usage_mod.record(model, data.get("usage"), "demo.nvidia_post")
    data["_model"] = model
    return data


def _first_of_two(messages: list[dict], key: str, timeout: float) -> dict:
    """Ask the page's model; if it is still silent after `SECOND_TRY_AFTER`, ask it again
    and use whichever reply comes first. A slow reply is usually one stuck request, not a
    slow model, so waiting it out was costing a visitor up to a minute. A quick failure (a
    404, an empty reply) is not asked again: the next model is tried straight away."""
    replies: queue.Queue = queue.Queue()
    started = time.monotonic()

    def send(wait: float) -> None:
        def work() -> None:
            try:
                replies.put(_ask_model(MODEL, messages, key, wait))
            except Exception as exc:  # carried to the caller's thread, which decides
                replies.put(exc)

        threading.Thread(target=work, daemon=True).start()

    send(timeout)
    waiting = 1
    try:
        reply = replies.get(timeout=min(SECOND_TRY_AFTER, timeout))
    except queue.Empty:
        reply = None
        left = timeout - (time.monotonic() - started)
        if left > 0:
            send(left)
            waiting = 2
    while reply is None or (isinstance(reply, Exception) and waiting > 1):
        if reply is not None:
            waiting -= 1
        try:
            reply = replies.get(timeout=max(0.0, timeout - (time.monotonic() - started)))
        except queue.Empty:
            raise TimeoutError(f"{MODEL} did not answer in {timeout:.0f} s") from None
    if isinstance(reply, Exception):
        raise reply
    return reply


def ollama_post(messages: list[dict], key: str | None) -> dict:
    """The measured generator, through `ask.generate` (same model, temperature and
    Ollama call the 0.42 was measured with), shaped like an OpenAI reply."""
    text, _ = ask.generate(messages[1]["content"])
    return {"choices": [{"message": {"content": text}}]}


def answer(
    question: str,
    *,
    key: str | None,
    session: str,
    limiter: RateLimiter,
    retrieve=None,
    post=nvidia_post,
    backend: str = "nvidia",
    tracer=None,
) -> dict:
    """Question in, {'answer', 'sources', 'refused', 'error'} out. Never raises
    for a visitor's input or a remote failure; the page shows `error` instead.

    An error also carries `code`, one of `ERROR_CODES`: the sentence in `error`
    is for a person, the code is for the server, which maps it to an HTTP status.

    With `tracer` (a Langfuse client, see `langfuse_client`) each question is one
    trace: `retrieve` (the five page ids) and `generate` (answer + token usage)."""
    question = (question or "").strip()
    if not question:
        return {"error": "Ask a question about upgrading SQLAlchemy 1.4 code to 2.0.", "code": "empty_question"}
    if len(question) > MAX_QUESTION_CHARS:
        return {
            "error": f"Please keep the question under {MAX_QUESTION_CHARS} characters.",
            "code": "question_too_long",
        }
    if not looks_like_a_lookup(question):
        # No retrieval, no model call, no decline note: none of those would be true here.
        return {"error": NOT_A_LOOKUP, "code": "not_a_lookup"}
    if backend == "ollama":
        post = ollama_post if post is nvidia_post else post
    elif not key:
        return {"error": f"The demo is not configured: the {KEY_VAR} secret is missing.", "code": "not_configured"}
    if retrieve is None:
        from rag import index

        retrieve = lambda q: index.retrieve(q, limit=ask.DEFAULT_K)

    model = "qwen2.5-coder:7b" if backend == "ollama" else MODEL
    with _observe(tracer, as_type="span", name="demo.answer", input={"question": question, "backend": backend}) as root:
        result = _answer_traced(question, key, session, limiter, retrieve, post, tracer, root, model)
    if tracer:
        tracer.flush()  # a Modal container can stop minutes later; do not lose the trace
    return result


def _answer_traced(question, key, session, limiter, retrieve, post, tracer, root, model) -> dict:
    started = time.perf_counter()
    with _observe(tracer, as_type="retriever", name="retrieve", input=question) as r:
        hits = retrieve(question)
        if r:
            r.update(output=[h.payload.get("chunk_id") for h in hits])
    # Per-stage wall time, so "the page is slow" can be split into search and model.
    timings = {"retrieve_ms": round((time.perf_counter() - started) * 1000)}
    sources = [
        {
            "n": n,
            "version": h.payload["sqlalchemy_version"],
            "path": h.payload["source_path"],
            "heading": " > ".join(h.payload["heading_path"]) or "(no heading)",
            "text": h.payload["text"],
        }
        for n, h in enumerate(hits, 1)
    ]
    blocked, retry_after = limiter.check_detail(session)
    if blocked:
        if root:
            root.update(output={"error": blocked}, level="WARNING")
        return {
            "error": blocked,
            "sources": sources,
            "code": "rate_limited",
            "retry_after": retry_after,
            "timings": timings,
        }
    messages = [
        {"role": "system", "content": ask.SYSTEM},
        {"role": "user", "content": ask.build_prompt(question, hits)},
    ]
    started = time.perf_counter()
    try:
        with _observe(tracer, as_type="generation", name="generate", model=model, input=messages[1]["content"]) as g:
            data = post(messages, key)
            if g:
                usage = data.get("usage") or {}
                g.update(
                    output=(data["choices"][0]["message"].get("content") or "").strip(),
                    usage_details={
                        k: v
                        for k, v in usage.items()
                        if k in ("prompt_tokens", "completion_tokens") and isinstance(v, int)
                    },
                )
    except SystemExit:
        # ask.generate exits when Ollama is unreachable -- right for a CLI,
        # wrong for a web page. SystemExit is not an Exception.
        return {
            "error": "The local answer model (Ollama) is not running. The search still "
            "ran, and its sources are listed with this message.",
            "sources": sources,
            "code": "generator_unavailable",
            "timings": timings,
        }
    except (urllib.error.URLError, TimeoutError) as exc:
        # Name the HTTP status when there is one. "HTTPError" alone cannot tell
        # 429 (rate limited, try later) from 404 (this account cannot call this
        # model) -- and on 2026-09-16 that difference cost an afternoon, because
        # the page said only "HTTPError" while the model had lost entitlement.
        code = getattr(exc, "code", None)
        detail = f"HTTP {code}" if code else type(exc).__name__
        return {
            "error": f"The answer model did not respond ({detail}). The search still ran, and its sources are listed.",
            "sources": sources,
            "code": "generator_unavailable",
            "timings": timings,
        }
    timings["generate_ms"] = round((time.perf_counter() - started) * 1000)
    text = (data["choices"][0]["message"].get("content") or "").strip()
    # A repeated "ANSWER:" in front of the refusal sentence would otherwise show as an answer.
    refused = ask.refused(ANSWER_LABEL.sub("", text))
    if root:
        root.update(output={"refused": refused, "answer": text})
    # `_model` is set by nvidia_post when a fallback answered; the page names it.
    return {
        "answer": text,
        "sources": sources,
        "refused": refused,
        "error": None,
        "model": data.get("_model", model),
        "timings": timings,
    }


def render(result: dict, backend: str = "nvidia") -> str:
    """Markdown for the page: the answer, then every source it could cite."""
    parts = []
    if result.get("error"):
        parts.append(f"**{result['error']}**")
    if result.get("answer"):
        parts.append(result["answer"])
    if result.get("sources"):
        parts.append("---\n\n### Sources\n")
        for s in result["sources"]:
            parts.append(
                f"<details><summary>[{s['n']}] SQLAlchemy {s['version']} — "
                f"{s['path']} — {s['heading']}</summary>\n\n```\n{s['text']}\n```\n\n</details>"
            )
    notice = MEASURED_MODEL_NOTICE if backend == "ollama" else hosted_notice(result.get("model"))
    parts.append(f"\n---\n\n<sub>{notice}</sub>")
    return "\n\n".join(parts)


# --- the page's pieces ------------------------------------------------------
#
# `render` above returns one Markdown string and stays for callers that want
# that. The page shows the answer and the sources apart, so "[2]" in the answer
# is a link to card 2, and the cards the answer actually cited are marked.
# Everything here is DISPLAY ONLY: the measured answer text is never altered
# before `ask.refused` or any score reads it.

STATUS = {
    "answered": ("Answered from the sources", "#1f7a4d"),
    "declined": ("Declined: the sources do not cover this, so it did not guess", "#8a6d1f"),
    "error": ("Not answered", "#a33a3a"),
}

# Sphinx cross-references as the SQLAlchemy docs write them, e.g.
# :meth:`_orm.Query.from_self`, :class:`~sqlalchemy.engine.Row`,
# :paramref:`_orm.relationship.backref`, :ref:`some label <anchor>`.
SPHINX_ROLE = re.compile(r":(?:py:)?[a-z]+:`(~)?([^`<]+?)\s*(?:<[^>`]*>)?`")
FENCE = re.compile(r"(```.*?```)", re.S)
INLINE_CODE = re.compile(r"(`[^`\n]*`)")


def sphinx_name(match: re.Match) -> str:
    tilde, target = match.group(1), match.group(2).strip()
    target = re.sub(r"^_[a-z]+\.", "", target)  # _orm.Query -> Query
    return target.split(".")[-1] if tilde else target  # ~a.b.C -> C


def readable(text: str) -> str:
    """Sphinx roles in answer prose become inline code: :meth:`_orm.Query.get` -> `Query.get`."""
    return SPHINX_ROLE.sub(lambda m: f"`{sphinx_name(m)}`", text)


# `[4, 5]`: several sources in one pair of brackets. The prompt asks for `[2]`, and the
# hosted model still wrote a group in 8 of 100 answers. The same guard as `judge.CITATION`
# keeps subscripts like `x[3, 4]` out. This is the PAGE's reading only: the measured
# citation counts use `judge.CITATION` unchanged.
CITATION_GROUP = re.compile(r"(?<![\w\]\)])\[(\d+(?:\s*,\s*\d+)+)\]")


# `[3][4]`: neighbours. `judge.CITATION` skips the second one, because in code `row[3][4]`
# is a subscript. The guard in front keeps that case out here too.
CITATION_RUN = re.compile(r"(?<![\w\]\)])(?:\[\d+\]){2,}")


def split_citation_groups(text: str) -> str:
    """`[4, 5]` and `[4][5]` -> `[4] [5]`, so each number is linked and counted on its own."""
    text = CITATION_GROUP.sub(lambda m: " ".join(f"[{n.strip()}]" for n in m.group(1).split(",")), text)
    return CITATION_RUN.sub(lambda m: m.group(0).replace("][", "] ["), text)


ANSWER_LABEL = re.compile(r"\A\s*\**ANSWER:\**[ \t]*\n*")  # the prompt ends with it; a model may repeat it
CITED_FENCE = re.compile(r"\A(```[^\n]*\n)[ \t]*((?:\[\d+\][ \t]*)+)\n")
CITATION_LINE = re.compile(r"\A((?:\[\d+\][ \t]*)+)\n(?=.)", re.S)


def is_python(block: str) -> bool:
    """Whether a paragraph is code: it parses, and it does something. One word of prose
    parses too (as a name), so every statement must be one that prose cannot be."""
    try:
        body = ast.parse(block).body
    except (SyntaxError, ValueError):
        return False
    code = (ast.Assign, ast.AnnAssign, ast.Import, ast.ImportFrom, ast.With, ast.FunctionDef, ast.ClassDef, ast.For)
    return bool(body) and all(
        isinstance(s, code) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)) for s in body
    )


# The 2.0 migration guide imports Session from this module. On 2.0.51 there is no such module
# and on 1.4.52 it has no Session, and the model copies the line. Correct it in the answer so the code a visitor pastes will run.
MISPRINT = "sqlalchemy.future.orm"


def tidy(answer: str) -> str:
    """What a model leaves around its answer, cleaned for display: a repeated "ANSWER:"
    label, a citation inside the code a visitor would copy, code with no fence, and the
    docs' one import that cannot run."""
    out = []
    answer = answer.replace(MISPRINT, "sqlalchemy.orm")
    for part in FENCE.split(ANSWER_LABEL.sub("", answer)):
        if FENCE.fullmatch(part):
            out.append(CITED_FENCE.sub(lambda m: f"{m.group(2).strip()}\n\n{m.group(1)}", part))
            continue
        blocks = re.split(r"(\n{2,})", part)
        for i, block in enumerate(blocks):
            cite = CITATION_LINE.match(block)
            code = block[cite.end() :] if cite else block
            if is_python(code):
                fenced = f"```python\n{code.strip(chr(10))}\n```"
                blocks[i] = f"{cite.group(1).strip()}\n\n{fenced}" if cite else fenced
        out.append("".join(blocks))
    return "".join(out)


def link_citations(answer: str, n_sources: int) -> str:
    """[n] -> a link to source card n, outside code only, and only for n that exist.

    Uses `judge.CITATION`, the repo's one citation pattern, which already skips
    subscripts like `row[1]`. Fenced blocks and inline code are left alone.
    """
    from rag import judge

    def link(chunk: str) -> str:
        return judge.CITATION.sub(
            lambda m: f"[[{m.group(1)}]](#src-{m.group(1)})" if 1 <= int(m.group(1)) <= n_sources else m.group(0),
            split_citation_groups(chunk),
        )

    # Order matters, and the first version had it wrong: a role's own backticks
    # (:meth:`_orm.Query.get`) look like an inline code span, so splitting out
    # inline code first hid every role from `readable`. Roles are converted
    # first (outside fenced blocks), then citations are linked outside code.
    out = []
    for part in FENCE.split(tidy(answer)):
        if FENCE.fullmatch(part):
            out.append(part)
            continue
        out.append(
            "".join(bit if INLINE_CODE.fullmatch(bit) else link(bit) for bit in INLINE_CODE.split(readable(part)))
        )
    return "".join(out)


def status(result: dict) -> str:
    if result.get("error"):
        return "error"
    return "declined" if result.get("refused") else "answered"


def render_answer(result: dict, backend: str = "nvidia") -> str:
    label, colour = STATUS[status(result)]
    parts = [
        f'<span style="display:inline-block;padding:3px 12px;border-radius:999px;'
        f'background:{colour};color:#fff;font-size:0.85em;font-weight:600">{label}</span>'
    ]
    if result.get("error"):
        parts.append(f"**{html.escape(result['error'])}**")
    if result.get("answer"):
        parts.append(link_citations(result["answer"], len(result.get("sources") or [])))
    notice = MEASURED_MODEL_NOTICE if backend == "ollama" else hosted_notice(result.get("model"))
    parts.append(f"<sub>{notice}</sub>")
    return "\n\n".join(parts)


def cited(result: dict) -> set[int]:
    from rag import judge

    return set(judge.citations(split_citation_groups(result.get("answer") or "")))


def render_sources(result: dict) -> str:
    """Numbered cards, anchored as #src-n. Every piece of source text is
    HTML-escaped: SQLAlchemy's docs contain literal `<...>` (doctest reprs,
    placeholders) that would otherwise be parsed as markup on the page."""
    sources = result.get("sources") or []
    if not sources:
        return (
            '<p style="opacity:.7;margin:.5em 0">The five documentation pages the answer is '
            "given will appear here, each one expandable.</p>"
        )
    used = cited(result)
    cards = []
    for s in sources:
        v = html.escape(s["version"])
        badge = "#3b5bdb" if v.startswith("2.") else "#6c757d"
        mark = (
            (
                '<span style="background:#1f7a4d;color:#fff;border-radius:6px;padding:1px 7px;'
                'font-size:.75em;margin-left:6px">cited</span>'
            )
            if s["n"] in used
            else ""
        )
        text = SPHINX_ROLE.sub(sphinx_name, s["text"])
        cards.append(
            f'<details id="src-{s["n"]}" style="border:1px solid rgba(128,128,128,.35);'
            'border-radius:10px;padding:10px 14px;margin:0 0 10px;scroll-margin-top:12px">'
            f'<summary style="cursor:pointer;line-height:1.5"><b>[{s["n"]}]</b> '
            f'<span style="background:{badge};color:#fff;border-radius:6px;padding:1px 7px;'
            f'font-size:.8em">SQLAlchemy {v}</span>{mark} {html.escape(s["heading"])}'
            f'<div style="opacity:.65;font-size:.85em;margin-top:2px">{html.escape(s["path"])}</div>'
            "</summary>"
            f'<pre style="white-space:pre-wrap;font-size:.85em;margin-top:10px">{html.escape(text)}</pre>'
            "</details>"
        )
    return "".join(cards)


def payload(result: dict, backend: str, seconds: float) -> dict:
    """What the custom web page (space/static/index.html) receives as JSON.

    Citation links and Sphinx-role cleanup are done HERE, by the tested
    `link_citations`, not re-implemented in JavaScript: one rule, one home.
    The page renders `answer_md` as Markdown and sanitizes it before display.
    """
    sources = result.get("sources") or []
    used = cited(result)
    return {
        "status": status(result),
        "status_label": STATUS[status(result)][0],
        "error": result.get("error"),
        # The page shows a decline as a plain quote, not as Markdown, so it gets no links:
        # n_sources=0 leaves every [n] as the model wrote it.
        "answer_md": link_citations(result["answer"], 0 if status(result) == "declined" else len(sources))
        if result.get("answer")
        else "",
        "sources": [
            {
                "n": s["n"],
                "version": s["version"],
                "path": s["path"],
                "heading": s["heading"],
                "text": SPHINX_ROLE.sub(sphinx_name, s["text"]),
                "cited": s["n"] in used,
            }
            for s in sources
        ],
        "notice": MEASURED_MODEL_NOTICE if backend == "ollama" else hosted_notice(result.get("model")),
        "generator": "qwen2.5-coder:7b" if backend == "ollama" else (result.get("model") or MODEL),
        "seconds": round(seconds, 1),
        "code": result.get("code"),
        "timings": result.get("timings") or {},
    }
