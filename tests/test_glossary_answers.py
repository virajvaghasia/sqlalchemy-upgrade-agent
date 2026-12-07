"""Glossary answers: only questions whose five changed get a second generation, and
delivered needs the answer page in that arm's prompt. Hand-made chunks, no Ollama."""

from rag import ask
from rag import glossary_answers as ga


def _chunks():
    return {
        f"c{i}": {
            "id": f"c{i}",
            "sqlalchemy_version": "2.0.51",
            "source_path": f"p{i}.rst",
            "heading_path": [f"H{i}"],
            "text": f"text {i}",
        }
        for i in range(1, 8)
    }


ITEMS = [
    {"id": "g1", "question": "same five", "answerable": True, "answer_chunks": ["c1"]},
    {"id": "g2", "question": "gains its page", "answerable": True, "answer_chunks": ["c6"]},
    {"id": "g3", "question": "nothing knows", "answerable": False, "answer_chunks": []},
    {"id": "g4", "question": "still missing", "answerable": True, "answer_chunks": ["c5"]},
]
BEFORE = {
    "g1": ["c1", "c2", "c3", "c4", "c5"],
    "g2": ["c1", "c2", "c3", "c4", "c5"],
    "g3": ["c1", "c2", "c3", "c4", "c5"],
    "g4": ["c1", "c2", "c3", "c4", "c7"],
}
AFTER = {
    "g1": BEFORE["g1"],
    "g2": ["c6", "c1", "c2", "c3", "c4"],
    "g3": ["c7", "c1", "c2", "c3", "c4"],
    "g4": ["c6", "c1", "c2", "c3", "c4"],
}


def _planned():
    return ga.plan(ITEMS, BEFORE, AFTER)


def test_identical_fives_are_generated_once_and_copied():
    calls = []

    def gen(text):
        calls.append(text)
        return "an answer [1]", {}

    rows = ga.run(_planned(), _chunks(), generate=gen, log=lambda *a: None)
    assert len(calls) == 1 + 2 + 2 + 2
    assert rows["glossary"]["g1"]["copied_from_before"]
    assert not rows["glossary"]["g2"].get("copied_from_before")


def test_a_page_gained_and_answered_is_fixed_and_counts_only_with_the_page():
    def gen(text):
        return (
            "The sources do not answer this." if "gains its page" in text and "text 6" not in text else "yes [1]"
        ), {}

    out = ga.report(_planned(), ga.run(_planned(), _chunks(), generate=gen, log=lambda *a: None), out=lambda *a: None)
    assert out["fixed"] == ["g2"] and out["broken"] == []
    assert (out["before"], out["glossary"]) == (1, 2)


def test_an_unanswerable_item_answered_only_with_the_glossary_is_reported():
    def gen(text):
        return ("sure [1]" if "nothing knows" in text and "text 7" in text else "The sources do not answer this."), {}

    out = ga.report(_planned(), ga.run(_planned(), _chunks(), generate=gen, log=lambda *a: None), out=lambda *a: None)
    assert out["new_fabrications"] == ["g3"]


def test_a_failed_call_leaves_the_item_out_of_both_arms():
    def gen(text):
        if "gains its page" in text and "text 6" in text:
            raise TimeoutError
        return "yes [1]", {}

    out = ga.report(_planned(), ga.run(_planned(), _chunks(), generate=gen, log=lambda *a: None), out=lambda *a: None)
    assert out["usable"] == 2 and out["broken"] == []


def test_the_shipped_k_is_used():
    assert all(len(p["before"]) <= ask.DEFAULT_K for p in _planned())


def test_hosted_rows_get_their_own_file_and_their_own_control():
    assert ga.rows_path(model=ga.HOSTED_MODEL).name == "glossary-answers.nemotron-3-ultra-550b-a55b.json"
    assert ga.rows_path(machine="M", model=ask.MODEL).name == "glossary-answers.M.json"

    def gen(text):
        return "yes [1]", {}

    lines = []
    ga.report(
        _planned(),
        ga.run(_planned(), _chunks(), generate=gen, log=lambda *a: None),
        out=lines.append,
        model=ga.HOSTED_MODEL,
    )
    assert any("reference 52" in line for line in lines) and ga.HOSTED_MODEL in lines[0]
