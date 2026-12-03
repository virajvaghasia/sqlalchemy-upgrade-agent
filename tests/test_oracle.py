"""The correct-page run: both arms must differ in exactly one page, and only where
search missed. Runs on hand-made chunks with an injected generator; no Ollama."""

from rag import ask, oracle


def _chunks():
    c = {}
    for i in range(1, 9):
        c[f"c{i}"] = {
            "id": f"c{i}",
            "sqlalchemy_version": "2.0.51",
            "source_path": f"p{i}.rst",
            "heading_path": [f"H{i}"],
            "text": f"text {i}",
        }
    c["c7"]["sqlalchemy_version"] = "1.4.52"
    return c


HITS = ["c1", "c2", "c3", "c4", "c5"]


def test_a_found_page_leaves_the_five_untouched():
    assert oracle.oracle_ids(HITS, ["c3"], _chunks()) == HITS


def test_a_missing_page_replaces_rank_five_and_nothing_else():
    ids = oracle.oracle_ids(HITS, ["c8"], _chunks())
    assert ids == ["c1", "c2", "c3", "c4", "c8"]
    assert len(ids) == ask.DEFAULT_K


def test_the_2_0_copy_of_an_answer_page_is_preferred_over_its_1_4_twin():
    assert oracle.oracle_ids(HITS, ["c7", "c8"], _chunks())[-1] == "c8"


def test_unanswerable_items_are_not_planned():
    items = [
        {"id": "g1", "question": "q", "answerable": False, "answer_chunks": []},
        {"id": "g2", "question": "q", "answerable": True, "answer_chunks": ["c8"]},
    ]
    planned = oracle.plan(items, {"g1": HITS, "g2": HITS}, _chunks())
    assert [p["id"] for p in planned] == ["g2"]
    assert planned[0]["page_absent"]


def test_the_control_prompt_is_the_shipped_prompt_unchanged():
    from rag.screen import Page

    c = _chunks()
    assert oracle.prompt("q", HITS, c) == ask.build_prompt("q", [Page(c[i]) for i in HITS])


def _items():
    return [
        {"id": "found", "question": "q1", "answerable": True, "answer_chunks": ["c2"]},
        {"id": "missed", "question": "q2", "answerable": True, "answer_chunks": ["c8"]},
    ]


def test_found_items_are_generated_once_and_missed_items_twice():
    c = _chunks()
    planned = oracle.plan(_items(), {"found": HITS, "missed": HITS}, c)
    prompts = []

    def gen(p):
        prompts.append(p)
        return ("an answer [1]", {})

    rows = oracle.run(planned, c, generate=gen, log=lambda *_: None)
    assert len(prompts) == 3
    assert rows["oracle"]["found"]["copied_from_control"]
    assert "text 8" in prompts[-1] and "text 8" not in prompts[-2]


def test_a_timeout_is_a_failed_row_not_a_crash_and_not_a_decline():
    c = _chunks()
    planned = oracle.plan(_items()[:1], {"found": HITS}, c)

    def gen(p):
        raise TimeoutError

    rows = oracle.run(planned, c, generate=gen, log=lambda *_: None)
    r = rows["control"]["found"]
    assert r["failed"] and not r["refused"]
    assert not oracle.delivered(r)


def test_the_report_counts_fixed_only_on_page_absent_items():
    c = _chunks()
    planned = oracle.plan(_items(), {"found": HITS, "missed": HITS}, c)
    answers = iter(["answered [1]", "The sources do not answer this.", "answered [5]"])
    rows = oracle.run(planned, c, generate=lambda p: (next(answers), {}), log=lambda *_: None)
    got = oracle.report(planned, rows, out=lambda *_: None)
    assert got["fixed"] == ["missed"] and got["broken"] == []
    assert (got["control"], got["oracle"]) == (1, 2)


# Found by the first run, all three. Each is pinned here before the fix.


def test_an_answer_written_without_the_answer_page_is_not_delivered():
    """End to end in this repo is: the answer page was in the prompt AND the model
    answered. The first run counted any answer, so the control read 59 against a
    reference of 47 that was measured the other way."""
    c = _chunks()
    planned = oracle.plan(_items()[1:], {"missed": HITS}, c)
    answers = iter(["answered anyway [1]", "answered [5]"])
    rows = oracle.run(planned, c, generate=lambda p: (next(answers), {}), log=lambda *_: None)
    got = oracle.report(planned, rows, out=lambda *_: None)
    assert got["control"] == 0 and got["oracle"] == 1 and got["fixed"] == ["missed"]


def test_a_failed_call_is_left_out_of_the_pairing_not_counted_as_broken():
    c = _chunks()
    planned = oracle.plan(_items()[1:], {"missed": HITS}, c)
    calls = iter([("answered [1]", {}), TimeoutError()])

    def gen(p):
        r = next(calls)
        if isinstance(r, Exception):
            raise r
        return r

    rows = oracle.run(planned, c, generate=gen, log=lambda *_: None)
    got = oracle.report(planned, rows, out=lambda *_: None)
    assert got["broken"] == [] and got["fixed"] == [] and got["paired"] == 0


def test_the_saved_rows_hold_the_copy_for_the_last_found_item():
    c = _chunks()
    planned = oracle.plan(_items()[:1], {"found": HITS}, c)
    saved = {}
    oracle.run(
        planned,
        c,
        generate=lambda p: ("a [1]", {}),
        save=lambda r: saved.update(json_copy=__import__("json").loads(__import__("json").dumps(r))),
        log=lambda *_: None,
    )
    assert "found" in saved["json_copy"]["oracle"]
