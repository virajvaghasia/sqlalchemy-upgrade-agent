"""The symptom glossary: what fires, and that only the keyword half of search sees it.
No model, no Qdrant: retrieval's inputs are stubbed."""

from rag import bm25, glossary, index


def test_an_error_message_pulls_in_the_doc_words_for_its_cause():
    q = "MetaData.__init__() got an unexpected keyword argument 'bind'"
    assert "bound metadata" in glossary.expansion(q)


def test_a_silent_break_is_found_by_its_symptom():
    q = "the Comment never got INSERTed after I set comment.issue = issue"
    assert "cascade_backrefs" in glossary.expansion(q)


def test_a_question_about_nothing_known_is_left_alone():
    q = "How do I configure the connection pool size?"
    assert glossary.expansion(q) == ""
    assert glossary.expand(q) == q


def test_expand_keeps_the_question_and_appends():
    q = "case([(cond, val)]) raises after upgrade"
    out = glossary.expand(q)
    assert out.startswith(q + " ") and "whens" in out


def test_every_row_compiles_and_has_words():
    for pattern, words in glossary.GLOSSARY:
        assert words.strip()
        glossary.re.compile(pattern)


def _stub_retrieval(monkeypatch):
    """Two chunks; dense returns nothing; BM25 records the query it was given."""
    chunks = {
        cid: {
            "id": cid,
            "sqlalchemy_version": "2.0.51",
            "source_path": "p.rst",
            "heading_path": ["H"],
            "text": "t",
            "char_start": 0,
            "char_end": 1,
            "n_chars": 1,
            "has_code": False,
        }
        for cid in ("c1", "c2")
    }
    seen = {"dense": [], "bm25": []}
    monkeypatch.setattr(index, "load_inputs", lambda: (None, None, {}, chunks))
    monkeypatch.setattr(index, "query_vector", lambda q: seen["dense"].append(q) or [0.0])
    monkeypatch.setattr(index, "dense_points_fn", lambda *a, **k: [])

    class FakeIndex:
        def search(self, query, limit=10, version=None):
            seen["bm25"].append(query)
            return [bm25.Bm25Hit("c1", 2.0), bm25.Bm25Hit("c2", 1.0)]

    monkeypatch.setattr(bm25, "get_index", lambda: FakeIndex())
    return seen


def test_only_the_keyword_query_is_expanded(monkeypatch):
    """Sending the words to the embedded query too was the rejected arm (4 broken)."""
    seen = _stub_retrieval(monkeypatch)
    q = "Bound metadata RemovedIn20Warning in debug mode"
    index.retrieve(q, limit=2, rerank=False)
    assert seen["dense"] == [q]
    assert seen["bm25"] == [glossary.expand(q)] and seen["bm25"][0] != q


def test_the_glossary_can_be_turned_off_to_re_measure(monkeypatch):
    seen = _stub_retrieval(monkeypatch)
    q = "Bound metadata RemovedIn20Warning in debug mode"
    index.retrieve(q, limit=2, rerank=False, glossary=False)
    assert seen["bm25"] == [q]


def test_the_shipped_glossary_is_the_one_that_was_measured():
    """The scored copy had 18 rows; a row added after scoring is unmeasured."""
    assert len(glossary.GLOSSARY) == 18
