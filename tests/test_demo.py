"""Phase 6 Step 4 — the public demo's logic. No network, no model."""

import contextlib
import io
import json
import pathlib
import types
import urllib.error
from unittest import mock

from rag import ask, demo

# a realistic question: short placeholders are refused by the lookup guard, correctly
Q = "Session(autocommit=True) is gone, what replaces it?"


def hit(cid="c1"):
    return types.SimpleNamespace(
        score=1.0,
        payload={
            "chunk_id": cid,
            "text": "body text",
            "heading_path": ["Migration"],
            "sqlalchemy_version": "2.0.51",
            "source_path": "changelog/migration_20.rst",
        },
    )


def reply(text):
    return {"choices": [{"message": {"content": text}}]}


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_the_demo_sends_the_shipped_prompt_not_a_rewrite():
    """The page claims to run the shipped prompt; this is what makes that true."""
    seen = {}
    demo.answer(
        "how do I migrate?",
        key="k",
        session="s",
        limiter=demo.RateLimiter(),
        retrieve=lambda q: [hit()],
        post=lambda m, k: seen.setdefault("m", m) and reply("x [1]"),
    )
    assert seen["m"][0] == {"role": "system", "content": ask.SYSTEM}
    assert seen["m"][1]["content"] == ask.build_prompt("how do I migrate?", [hit()])


def test_a_missing_key_is_an_error_on_the_page_not_a_crash():
    out = demo.answer(
        Q, key=None, session="s", limiter=demo.RateLimiter(), retrieve=lambda q: [hit()], post=lambda m, k: reply("x")
    )
    assert "NVIDIA_API_KEY" in out["error"]


def test_rate_limit_per_session_and_per_hour():
    clock = Clock()
    lim = demo.RateLimiter(per_hour=2, gap=20, clock=clock)
    assert lim.check("a") is None
    assert "wait" in lim.check("a")  # same session too soon
    assert lim.check("b") is None  # another visitor is fine
    clock.t = 30
    assert "hourly" in lim.check("a")  # global cap of 2 reached
    clock.t = 3700
    assert lim.check("a") is None  # the hour rolled over


def test_a_rate_limited_visitor_still_sees_the_sources():
    """Retrieval costs nothing; only generation spends credits."""
    lim = demo.RateLimiter(per_hour=0)
    out = demo.answer(Q, key="k", session="s", limiter=lim, retrieve=lambda q: [hit()], post=lambda m, k: reply("x"))
    assert "hourly" in out["error"] and out["sources"][0]["path"] == "changelog/migration_20.rst"


def test_a_remote_failure_keeps_the_sources_and_does_not_raise():
    def boom(m, k):
        raise urllib.error.URLError("down")

    out = demo.answer(Q, key="k", session="s", limiter=demo.RateLimiter(), retrieve=lambda q: [hit()], post=boom)
    assert out["error"] and out["sources"]


def test_overlong_and_empty_questions_are_refused_before_any_work():
    calls = []
    for q in ("", "x" * (demo.MAX_QUESTION_CHARS + 1)):
        out = demo.answer(
            q,
            key="k",
            session="s",
            limiter=demo.RateLimiter(),
            retrieve=lambda q: calls.append(q) or [hit()],
            post=lambda m, k: reply("x"),
        )
        assert out["error"]
    assert calls == []


def test_the_hosted_page_quotes_its_own_models_numbers_and_names_whose_the_042_is():
    """A number quoted next to a model that did not produce it is the
    error this project exists to avoid. The hosted page names the model that wrote
    the answer, gives that model's own measured figure, and still says the 0.42
    belongs to qwen2.5-coder:7b."""
    page = demo.render({"answer": "a [1]", "sources": [], "error": None})
    assert demo.MODEL in page and "qwen2.5-coder:7b" in page and "0.42" in page


def test_every_figure_in_the_hosted_notice_is_attributed_to_the_model_that_produced_it():
    """The invariant, which outlives any particular model: a figure and the model
    that earned it travel together. The notice states the page
    model's own numbers, and 0.42 still has to say qwen2.5-coder:7b next to it."""
    notice = demo.HOSTED_NOTICE
    assert demo.MODEL in notice
    assert demo.MODEL != "openai/gpt-oss-20b", "the judge must not also be the generator"
    assert "0.42" in notice and "qwen2.5-coder:7b" in notice
    assert "0.58" not in notice and "91%" not in notice, "those belong to a model the page lost"
    assert "48 of 50 held" in notice  # tools/check_page_model.py, run on 2.0.51
    # the model that is gone must not be quoted as if it were serving
    assert demo.PREVIOUS_MODEL not in notice


def test_the_hosted_notices_numbers_are_derived_from_the_saved_rows():
    """52 of 91 and 1 of 9 must be what the screen's rows compute, not literals typed once."""
    import pytest

    from rag import escalate, route, score, screen

    if not score.CHUNKS_PATH.exists():
        pytest.skip("corpus/chunks.jsonl is generated and gitignored")
    golden = {i["id"]: i for i in score.load_golden()}
    name = demo.MODEL + (screen.NO_THINKING if demo.MODEL in demo.THINKING_OFF else "")
    outs = escalate.outcome_rows(json.loads(screen.ROWS.read_text())[name], golden, score.load_chunks())
    can = [r for r in outs if r["answerable"]]
    cannot = [r for r in outs if not r["answerable"]]
    assert f"on {sum(route.delivered(r) for r in can)} of the {len(can)} the docs can answer" in demo.HOSTED_NOTICE
    assert f"{sum(not r['refused'] for r in cannot)} of the {len(cannot)} they cannot" in demo.HOSTED_NOTICE


def test_the_page_asks_its_model_the_way_the_screen_measured_it():
    """Thinking off is part of what was measured: the fallback, asked that way, loses 34 answers."""
    from rag import screen

    sent = []

    def fake_urlopen(request, timeout=None):
        sent.append((json.loads(request.data), timeout))
        raise urllib.error.URLError("down")

    with mock.patch("urllib.request.urlopen", fake_urlopen), mock.patch("rag.usage.record"):
        with contextlib.suppress(urllib.error.URLError):
            demo.nvidia_post([{"role": "user", "content": "q"}], key="k")
    (first, wait), (second, _) = sent
    measured = screen.request_body(demo.MODEL + screen.NO_THINKING, "q", [])
    assert first["model"] == measured["model"]
    assert first["chat_template_kwargs"] == measured["chat_template_kwargs"] == {"enable_thinking": False}
    assert "chat_template_kwargs" not in second
    assert wait == demo.FIRST_TIMEOUT


def test_the_local_backend_needs_no_key_and_names_the_measured_model():
    """Run locally, the demo uses qwen2.5-coder:7b -- the generator the 0.42 was
    measured on -- and the page says that instead of the hosted disclaimer."""
    out = demo.answer(
        Q,
        key=None,
        session="s",
        limiter=demo.RateLimiter(),
        backend="ollama",
        retrieve=lambda q: [hit()],
        post=lambda m, k: reply("an answer [1]"),
    )
    assert out["error"] is None and out["answer"] == "an answer [1]"
    page = demo.render(out, "ollama")
    assert "the generator the project measured" in page and "has not been measured" not in page


def test_ollama_down_is_a_page_error_not_a_dead_server():
    """ask.generate calls sys.exit when Ollama is unreachable; SystemExit is not an
    Exception, so a plain except would let it kill the web server."""

    def down(m, k):
        raise SystemExit("cannot reach Ollama")

    out = demo.answer(
        Q, key=None, session="s", limiter=demo.RateLimiter(), backend="ollama", retrieve=lambda q: [hit()], post=down
    )
    assert "Ollama" in out["error"] and out["sources"]


def test_status_separates_answered_declined_and_error():
    assert demo.status({"answer": "a [1]", "refused": False, "error": None}) == "answered"
    assert demo.status({"answer": ask.REFUSAL_OPENING + " this.", "refused": True, "error": None}) == "declined"
    assert demo.status({"error": "no key"}) == "error"


def test_source_cards_escape_markup_from_the_docs():
    """SQLAlchemy's pages contain literal <...>; unescaped, they become markup."""
    page = demo.render_sources(
        {
            "sources": [
                {
                    "n": 1,
                    "version": "2.0.51",
                    "path": "a.rst",
                    "heading": "H <b>",
                    "text": "<script>x</script> <User id=1>",
                }
            ]
        }
    )
    assert "<script>" not in page and "&lt;script&gt;" in page and "&lt;User id=1&gt;" in page


def test_the_answer_panel_keeps_the_generator_notice():
    """The split page must not drop the generator notice."""
    # the hosted path carries the hosted notice, whichever model it currently names
    assert demo.MODEL in demo.render_answer({"answer": "a", "refused": False, "error": None})
    assert "the generator the project measured" in demo.render_answer(
        {"answer": "a", "refused": False, "error": None}, "ollama"
    )


def test_sphinx_roles_become_readable_names():
    assert demo.readable("use :meth:`_orm.Query.get` or :class:`~sqlalchemy.engine.Row`") == "use `Query.get` or `Row`"
    assert demo.readable(":ref:`the guide <migration_20>`") == "`the guide`"


def test_citations_link_to_cards_but_never_inside_code_or_out_of_range():
    answer = "Use it [2].\n```python\nrow[1]\nx = [1]\n```\nSee `a[1]` and [9]."
    out = demo.link_citations(answer, n_sources=5)
    assert "[[2]](#src-2)" in out
    assert "row[1]" in out and "x = [1]" in out and "`a[1]`" in out  # code untouched
    assert "[9]" in out and "#src-9" not in out  # no card 9


def test_cards_are_anchored_and_mark_what_the_answer_cited():
    result = {
        "answer": "It is [2].",
        "sources": [
            {"n": n, "version": "2.0.51", "path": "p.rst", "heading": "H", "text": ":meth:`_orm.Query.get`"}
            for n in (1, 2)
        ],
    }
    page = demo.render_sources(result)
    assert 'id="src-1"' in page and 'id="src-2"' in page
    assert page.count(">cited<") == 1 and page.index(">cited<") > page.index('id="src-2"')
    assert "Query.get" in page and ":meth:" not in page


def test_a_role_and_a_citation_in_one_sentence_both_render():
    """The bug seen in the browser: the role's backticks were taken for inline
    code, so ':meth:' stayed on the page. The earlier tests never combined them."""
    out = demo.link_citations("The :meth:`_orm.Query.get` method moves to :meth:`_orm.Session.get` [1].", 5)
    assert out == "The `Query.get` method moves to `Session.get` [[1]](#src-1)."
    assert ":meth:" not in out


def test_payload_carries_linked_answer_marked_sources_and_the_notice():
    """The custom page reads only this; it must never have to re-derive a rule."""
    result = {
        "answer": "Use :meth:`_orm.Session.get` [2].",
        "refused": False,
        "error": None,
        "sources": [
            {"n": n, "version": "2.0.51", "path": "p.rst", "heading": "H", "text": ":class:`~sqlalchemy.engine.Row`"}
            for n in (1, 2)
        ],
    }
    p = demo.payload(result, "ollama", 12.34)
    assert p["status"] == "answered" and p["answer_md"] == "Use `Session.get` [[2]](#src-2)."
    assert [s["cited"] for s in p["sources"]] == [False, True] and p["sources"][0]["text"] == "Row"
    assert "the generator the project measured" in p["notice"] and p["seconds"] == 12.3
    assert demo.payload(result, "nvidia", 1)["notice"] == demo.HOSTED_NOTICE


# --- tracing (Langfuse), 2026-09-14 ----------------------------------------------


class FakeTracer:
    """Records observations the way the Langfuse client's context managers are used."""

    def __init__(self):
        self.obs, self.flushed = [], 0

    def start_as_current_observation(self, *, as_type, name, **kw):
        tracer = self

        class Obs:
            def __enter__(self_):
                self_.rec = {"type": as_type, "name": name, **kw}
                tracer.obs.append(self_.rec)
                return self_

            def __exit__(self_, *a):
                return False

            def update(self_, **kw2):
                self_.rec.update(kw2)

        return Obs()

    def flush(self):
        self.flushed += 1


def test_one_question_is_one_trace_with_search_and_the_model_call_inside():
    t = FakeTracer()
    out = demo.answer(
        Q,
        key="k",
        session="s",
        limiter=demo.RateLimiter(),
        tracer=t,
        retrieve=lambda q: [hit()],
        post=lambda m, k: {**reply("an answer [1]"), "usage": {"prompt_tokens": 10, "completion_tokens": 3}},
    )
    assert out["answer"] == "an answer [1]"
    assert [o["name"] for o in t.obs] == ["demo.answer", "retrieve", "generate"]
    gen = t.obs[2]
    assert gen["type"] == "generation" and gen["output"] == "an answer [1]"
    assert gen["usage_details"] == {"prompt_tokens": 10, "completion_tokens": 3}
    assert t.obs[0]["output"]["refused"] is False and t.flushed == 1


def test_a_rate_limited_question_is_traced_without_a_model_call():
    t = FakeTracer()
    lim = demo.RateLimiter(per_hour=0)
    demo.answer(
        Q,
        key="k",
        session="s",
        limiter=lim,
        tracer=t,
        retrieve=lambda q: [hit()],
        post=lambda m, k: (_ for _ in ()).throw(AssertionError("must not call the model")),
    )
    assert [o["name"] for o in t.obs] == ["demo.answer", "retrieve"] and t.obs[0]["level"] == "WARNING"


def test_no_langfuse_keys_means_no_tracing(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    assert demo.langfuse_client() is None


def test_a_failed_generation_names_the_http_status(monkeypatch):
    """ "HTTPError" alone cannot tell 429 (rate limited) from 404 (this account
    cannot call this model). On 2026-09-16 that ambiguity cost an afternoon."""
    import urllib.error

    from rag import demo

    def boom(*a, **k):
        raise urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)

    monkeypatch.setattr(demo.urllib.request, "urlopen", boom)
    out = demo.answer(Q, key="k", session="s", limiter=demo.RateLimiter(per_hour=9, gap=0), retrieve=lambda q: [])
    assert "HTTP 429" in out["error"]
    assert "sources are listed" in out["error"]


def test_the_hosted_call_falls_back_to_the_next_model_when_one_is_gone():
    """2026-09-21: a pinned model left the NVIDIA catalog and the demo simply stopped
    answering. The call now walks MODELS and answers with the first that responds."""
    import urllib.error

    tried = []

    def fake_urlopen(request, timeout=None):
        body = json.loads(request.data)
        tried.append(body["model"])
        if body["model"] != demo.MODELS[-1]:
            raise urllib.error.HTTPError(demo.NVIDIA_URL, 410, "Gone", {}, None)
        return contextlib.nullcontext(
            io.BytesIO(json.dumps({"choices": [{"message": {"content": "ok"}}], "usage": {}}).encode())
        )

    with mock.patch("urllib.request.urlopen", fake_urlopen), mock.patch("rag.usage.record"):
        data = demo.nvidia_post([{"role": "user", "content": "q"}], key="k")
    assert tried == demo.MODELS, "every model is tried, in order"
    assert data["_model"] == demo.MODELS[-1], "the reply says which model produced it"


def test_a_200_with_no_choices_counts_as_that_model_failing():
    """Seen live on a catalog model: HTTP 200, no `choices`. Indistinguishable from
    success unless it is checked, and it would crash the page one line later."""
    tried = []

    def fake_urlopen(request, timeout=None):
        body = json.loads(request.data)
        tried.append(body["model"])
        payload = (
            {"choices": []}
            if body["model"] == demo.MODELS[0]
            else {"choices": [{"message": {"content": "ok"}}], "usage": {}}
        )
        return contextlib.nullcontext(io.BytesIO(json.dumps(payload).encode()))

    with mock.patch("urllib.request.urlopen", fake_urlopen), mock.patch("rag.usage.record"):
        data = demo.nvidia_post([{"role": "user", "content": "q"}], key="k")
    assert tried[:2] == demo.MODELS[:2] and data["_model"] == demo.MODELS[1]


def test_a_reply_with_no_text_counts_as_that_model_failing():
    """Measured 2026-11-15 on a fallback model: 5 of 99 real questions came back HTTP 200
    with a choice whose text was empty (a reasoning model that spent its whole budget
    thinking). The page would have shown "Answered" above nothing."""
    tried = []

    def fake_urlopen(request, timeout=None):
        body = json.loads(request.data)
        tried.append(body["model"])
        text = "" if body["model"] == demo.MODELS[0] else "ok"
        payload = {"choices": [{"message": {"content": text}}], "usage": {}}
        return contextlib.nullcontext(io.BytesIO(json.dumps(payload).encode()))

    with mock.patch("urllib.request.urlopen", fake_urlopen), mock.patch("rag.usage.record"):
        data = demo.nvidia_post([{"role": "user", "content": "q"}], key="k")
    assert tried[:2] == demo.MODELS[:2] and data["_model"] == demo.MODELS[1]


def test_every_model_answering_with_nothing_is_a_page_error_not_a_crash():
    """When the LAST model tried returns no choices or no text, what is raised is not a
    network error, and the page's handler only caught network errors."""

    def fake_urlopen(request, timeout=None):
        return contextlib.nullcontext(io.BytesIO(json.dumps({"choices": []}).encode()))

    with mock.patch("urllib.request.urlopen", fake_urlopen), mock.patch("rag.usage.record"):
        out = demo.answer(
            "what replaces Query.get in 2.0",
            key="k",
            session="s",
            limiter=demo.RateLimiter(),
            retrieve=lambda q: [hit()],
        )
    assert out["code"] == "generator_unavailable" and out["sources"]
    assert "did not respond" in out["error"]


def test_a_fallback_model_is_never_described_by_the_measured_models_numbers():
    """The whole point of naming the model that answered: 52 of 91 belongs to the first
    model in the list, and a fallback must not inherit it."""
    primary, fallback = demo.MODELS[0], demo.MODELS[1]
    assert demo.hosted_notice(primary) == demo.HOSTED_NOTICE
    note = demo.hosted_notice(fallback)
    assert fallback in note and "quotes no score for that model" in note
    rows = json.loads(pathlib.Path("deliverables/model-screen.json").read_text())[fallback]
    empty = sum(not row["answer"].strip() for row in rows)
    assert f"{empty} of its {len(rows)} replies" in note.replace("\n", " "), "the count comes from the saved rows"
    assert "0.42" in note and "qwen2.5-coder:7b" in note


def test_the_payload_names_the_model_that_actually_answered():
    result = {"answer": "a [1]", "sources": [], "refused": False, "error": None, "model": demo.MODELS[1]}
    p = demo.payload(result, "nvidia", 1.0)
    assert p["generator"] == demo.MODELS[1]
    assert demo.MODELS[1] in p["notice"] and "quotes no score for that model" in p["notice"]


def test_a_declined_answer_carries_no_link_code():
    """The page shows a decline as a plain quote, so a Markdown link in it is printed
    as raw text. Seen live on 2026-12-26: "the provided sources ([[1]](#src-1)..."."""
    result = {
        "answer": "The sources do not answer this. None of [1] or [2, 3] says so.",
        "sources": [{"n": n, "version": "2.0.51", "path": "p.rst", "heading": "H", "text": "t"} for n in (1, 2, 3)],
        "refused": True,
        "error": None,
    }
    p = demo.payload(result, "nvidia", 1.0)
    assert p["status"] == "declined"
    assert "#src-" not in p["answer_md"] and "[1]" in p["answer_md"]


def test_no_notice_says_the_search_is_unchanged():
    """The symptom glossary changed what search returns after every score quoted here."""
    for model in demo.MODELS:
        assert "unchanged" not in demo.hosted_notice(model)


def test_every_golden_question_survives_the_lookup_guard():
    """The guard exists to catch "Hello", not to reject real questions. The 100
    hand-verified questions are the control: if any of them were blocked, the guard
    would be costing answers, and only four of them are even under 40 characters."""
    import json
    import pathlib

    items = json.loads((pathlib.Path(__file__).resolve().parent.parent / "deliverables" / "golden.json").read_text())[
        "items"
    ]
    blocked = [i["question"] for i in items if not demo.looks_like_a_lookup(i["question"])]
    assert not blocked, f"the guard would have refused real questions: {blocked}"


def test_greetings_and_noise_do_not_reach_the_model():
    for junk in ("Hello", "hi", "hey there", "thanks!", "asdf", "ok", "?"):
        assert not demo.looks_like_a_lookup(junk), junk


def test_a_greeting_costs_no_retrieval_no_model_call_and_shows_no_decline_note():
    """What "Hello" used to do: 48 seconds, five unrelated pages, and the decline note
    -- which quotes a statistic about over-refusal on REAL questions, so attaching it
    to a greeting implies the docs might have covered it."""
    called = []
    result = demo.answer(
        "Hello",
        key="k",
        session="s",
        limiter=demo.RateLimiter(),
        retrieve=lambda q: called.append("retrieve") or [],
        post=lambda m, k: called.append("post") or reply("x"),
    )
    assert called == [], "neither retrieval nor the model should run"
    assert result["error"] == demo.NOT_A_LOOKUP
    assert not result.get("sources"), "nothing was searched, so nothing is listed"
    p = demo.payload(result, "nvidia", 0.1)
    assert p["status"] == "error" and p["sources"] == []


def test_the_wait_message_counts_up_and_agrees_in_number():
    """Seen live on 2026-09-22: "Please wait 1 seconds before asking again." Rounding to the
    nearest second also meant 0.4 s left read as "wait 0 seconds", which is a refusal that
    tells you to wait for nothing. Round UP, and say "second" for one."""
    t = [0.0]
    lim = demo.RateLimiter(gap=20, clock=lambda: t[0])
    assert lim.check("s") is None
    t[0] = 19.0
    assert lim.check("s") == "Please wait 1 second before asking again."
    t[0] = 19.6
    assert lim.check("s") == "Please wait 1 second before asking again."
    t[0] = 7.7
    assert lim.check("s") == "Please wait 13 seconds before asking again."


def test_the_notice_does_not_say_the_sources_are_below():
    """On a wide screen the sources sit beside the answer, not below it."""
    for text in (demo.HOSTED_NOTICE, demo.hosted_notice("some/fallback-model")):
        assert "sources below" not in text


def test_a_grouped_citation_links_each_source_and_marks_each_one_cited():
    """The hosted model wrote `[4, 5]` in 8 of 100 answers (the model screen, 2026-11-15).
    The page linked only the `[n]` form, so the group stayed dead text and sources 4 and 5
    were listed as not cited by an answer that cited them."""
    answer = "They discuss warnings [4, 5]. Not code: `row[1, 2]`.\n```python\nm[1, 2]\n```\nAlso x[3, 4] and [2,9]."
    out = demo.link_citations(answer, n_sources=5)
    assert "[[4]](#src-4)" in out and "[[5]](#src-5)" in out
    assert "`row[1, 2]`" in out and "m[1, 2]" in out and "x[3, 4]" in out  # code and subscripts untouched
    assert "[[2]](#src-2)" in out and "#src-9" not in out  # in range linked, out of range left
    assert demo.cited({"answer": answer}) == {2, 4, 5, 9}


# The four kinds of messy answer seen on the live page on 2026-12-27, in the model's own words.


def test_neighbouring_citations_are_all_linked_and_marked_cited():
    answer = "Obtain a Connection [3][4]. Not code: `row[1][2]`, nor x[3][4]."
    out = demo.link_citations(answer, n_sources=5)
    assert "[[3]](#src-3) [[4]](#src-4)" in out
    assert "`row[1][2]`" in out and "x[3][4]" in out
    assert demo.cited({"answer": answer}) == {3, 4}


def test_a_leading_answer_label_is_not_shown_and_cannot_hide_a_decline():
    assert demo.link_citations("ANSWER:\n- Use a Connection [2].", 5).startswith("- Use a Connection")
    result = demo.answer(
        Q,
        key="k",
        session="s",
        limiter=demo.RateLimiter(),
        retrieve=lambda q: [hit()],
        post=lambda m, k: reply("ANSWER: The sources do not answer this."),
    )
    assert result["refused"] and result["answer"].startswith("ANSWER:")  # the raw text is kept


def test_a_citation_on_the_first_line_of_a_code_block_moves_above_it():
    """Left inside, the code a visitor copies starts with `[5]`."""
    out = demo.link_citations("Autobegin: [5]\n```python\n[5]\nwith engine.connect() as conn:\n    pass\n```", 5)
    assert "```python\nwith engine.connect()" in out and "[[5]](#src-5)\n\n```python" in out


def test_code_written_without_a_fence_is_shown_as_code():
    """`# use generative methods` was drawn as a page heading."""
    answer = (
        "Constructor arguments are removed [1].\n\n[1]\n# use generative methods\n"
        "stmt = insert(table).values(x=10).inline()\n\n[1]\nstmt = (\n    table.update()\n    .where(table.c.x < 15)\n)\n\n"
        "The sources cover this."
    )
    out = demo.link_citations(answer, 5)
    assert "```python\n# use generative methods\nstmt = insert(table).values(x=10).inline()\n```" in out
    assert "```python\nstmt = (\n    table.update()\n    .where(table.c.x < 15)\n)\n```" in out
    assert out.count("```") == 4 and out.endswith("The sources cover this.")


def test_prose_lists_headings_and_fenced_code_are_not_refenced():
    for text in (
        "Commit.",
        "Use `session.get(User, 5)` instead.",
        "- call session.commit()\n- then close it",
        "# Migrating\n\nUse Session.get.",
        "```python\nx = 1\n\ny = 2\n```",
        "1. commit()\n2. close()",
    ):
        assert demo.tidy(text) == text


def _reply(text="an answer"):
    return {"choices": [{"message": {"content": text}}]}


def test_a_stuck_request_is_asked_again_and_the_first_reply_wins(monkeypatch):
    import threading

    release, calls = threading.Event(), []

    def ask_model(model, messages, key, timeout):
        calls.append(model)
        if len(calls) == 1:
            release.wait(5)
            return _reply("late")
        return _reply("second")

    monkeypatch.setattr(demo, "_ask_model", ask_model)
    monkeypatch.setattr(demo, "SECOND_TRY_AFTER", 0.05)
    data = demo.nvidia_post([], key="k")
    release.set()
    assert data["choices"][0]["message"]["content"] == "second"
    assert calls == [demo.MODEL, demo.MODEL]


def test_a_failed_second_try_still_waits_for_the_first(monkeypatch):
    import threading

    second_failed, calls = threading.Event(), []

    def ask_model(model, messages, key, timeout):
        calls.append(model)
        if len(calls) == 1:
            second_failed.wait(5)
            return _reply("first")
        second_failed.set()
        raise TimeoutError("slow")

    monkeypatch.setattr(demo, "_ask_model", ask_model)
    monkeypatch.setattr(demo, "SECOND_TRY_AFTER", 0.05)
    assert demo.nvidia_post([], key="k")["choices"][0]["message"]["content"] == "first"


def test_a_model_that_never_answers_gives_way_to_the_next(monkeypatch):
    import threading

    release = threading.Event()

    def ask_model(model, messages, key, timeout):
        if model == demo.MODEL:
            release.wait(5)
        return _reply(model)

    monkeypatch.setattr(demo, "_ask_model", ask_model)
    monkeypatch.setattr(demo, "SECOND_TRY_AFTER", 0.02)
    monkeypatch.setattr(demo, "FIRST_TIMEOUT", 0.1)
    data = demo.nvidia_post([], key="k")
    release.set()
    assert data["choices"][0]["message"]["content"] == demo.MODELS[1]


def test_the_docs_broken_import_is_corrected_in_an_answer():
    text = "```python\nfrom sqlalchemy.future.orm import Session\n```"
    assert "from sqlalchemy.orm import Session" in demo.tidy(text)
