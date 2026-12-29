"""A symptom -> cause glossary for the keyword half of search.

THE PROBLEM IT IS AIMED AT

A developer types the symptom; the docs are written in the words of the cause.

    question:  "cascade_backrefs feels broken, object on many-to-one side never gets inserted"
    the page:  "...the backref cascade ... save-update cascade ... session.add()..."

Keyword search (BM25) can only match words that are in both. So the entries in
deliverables/BREAKAGES.md became 18 rows here (the 23 it had when this was written;
entries that share a cause share a row), each one a pattern for what
the developer sees (the 2.0 error text, the 1.4 call, the symptom) and the words
the docs use for the cause. When a question matches, those words are appended to
the BM25 query.

WHAT IT DOES NOT DO

- With one exception (below), it does not touch the meaning half of search. The
  embedded question is the question as typed. Sending the extra words to both halves was measured as the
  other arm and broke 4 questions (g017, g041, g047, g051) while fixing 8.
- It does not touch the reranker: it re-scores against the question as typed.
- It does not call a model. It is a list of regexes.
- It is not a general synonym list. Every row is one known 1.4 -> 2.0 break.

HOW IT WAS MEASURED (2026-12-04, Mac, dense in memory)

The rule was written before scoring: ship only if no answerable golden question
loses its answer page from the top 5 (broken 0) and at least one gains it; call it
an improvement only if the exact McNemar p < 0.05. The rows were written from
BREAKAGES.md without opening the golden questions; two of them (g042 and g087)
were known beforehand from earlier work, and nothing here covers g087.

    control (no glossary)        58 of 91 answerable questions with the page in the top 5
    BM25 query only (shipped)    62 of 91   fixed g009 g020 g052 g057, broken 0, p = 0.125
    BM25 and embedded query      62 of 91   fixed 8, broken 4 -> rejected

The control's top 5 matched the committed gate baseline on every question.

THE ONE CASE THAT REACHES BOTH HALVES (2026-12-28)

"My inserts are not saved, do I need to commit?" was declined on the page, and the
glossary was part of the cause: "not saved" matched the backref row and pulled in
the wrong pages. A write lost for want of a commit (entry 24 in BREAKAGES.md) now
has its own rule. It replaces the other rows' words, and it adds one sentence to
the embedded query too, because the keyword half alone could not lift the right
page: on ten phrasings written for this, nine matched, and the page explaining that
2.0 stopped committing for you reached the top five for all nine (three before, and
only six with the keyword half alone). The tenth names no symptom the pattern knows.

It matches none of the 100 golden questions, so it cannot have broken one, and the
golden score says nothing about whether it helps. The ten phrasings were written
here, by the person writing the pattern, so nine of nine flatters it.

So the 18 rows pass the shipping rule and are NOT a proven improvement: four with none
lost has a one-in-eight chance under no effect. It fires on 32 of the 91
answerable questions. Two of the four fixes (g052, g057) are real Stack Overflow
questions; the other two were written in this repo from the same BREAKAGES.md the
glossary comes from, so they flatter it.
"""

from __future__ import annotations

import re

# (pattern over the lower-cased question, words the docs use for the cause).
# One row per BREAKAGES.md entry or group of entries; the comment names them.
GLOSSARY: list[tuple[str, str]] = [
    # 1-2 engine.execute / engine.scalar
    (
        r"no attribute '(execute|scalar)'|engine\.(execute|scalar)\b|connectionless",
        "connectionless execution engine.connect Connection.execute implicit execution",
    ),
    # 3-4, 11 bare SQL strings
    (
        r"not an executable object|objectnotexecutable|explicitly declared as text|textual sql|raw (sql )?string",
        "text() textual SQL coercion Connection.execute string",
    ),
    # 5-6 schema helpers moved to the inspector
    (r"table_names|has_table", "Inspector inspect get_table_names has_table reflection"),
    # 7 bound metadata
    (
        r"unexpected keyword argument 'bind'|metadata\(bind|bound metadata|bind=engine",
        "bound metadata implicit execution removed MetaData bind",
    ),
    # 8 select([...])
    (r"select\(\[|columns clause element expected", "select() positional arguments list legacy calling style"),
    # 9 case([...])
    (r"case\(\[|\"whens\"|whens argument", "case() whens positional arguments"),
    # 10 orm.relation
    (r"\borm\.relation\b|no attribute 'relation'|\brelation\(", "relationship relation legacy synonym"),
    # 12 Query.from_self
    (r"from_self", "from_self subquery aliased select"),
    # 13 Query.join(aliased=True)
    (r"aliased=true|unexpected keyword argument 'aliased'", "aliased join explicit alias Query.join"),
    # 14-15 loader options given strings
    (
        r"strings are not accepted|(joinedload|subqueryload|selectinload|load_only)\(\s*['\"]",
        "loader options class-bound attribute string attribute names",
    ),
    # 16 Row where an object was expected
    (
        r"\bscalars\b|returns? (a )?row|tuple instead of|row object",
        "Result.scalars ORM entities Row tuples session.execute",
    ),
    # 17 row["col"]
    (r"tuple indices must be integers|row\[\s*['\"]", "Row._mapping mapping access named tuple"),
    # 18 row.keys()
    (r"row\.keys|could not locate column in row", "Row._mapping keys Row named tuple"),
    # 19 joined eager load without .unique()
    (
        r"unique\(\) method must be invoked|\.unique\(\)|duplicate (rows|objects|parents)",
        "Result.unique joined eager loading collections uniquing",
    ),
    # 20 Session(autocommit=True)
    (r"autocommit", "autocommit autobegin commit as you go library level"),
    # 21 session.begin(subtransactions=True)
    (r"subtransactions", "subtransactions begin_nested savepoint nested transaction"),
    # 22 session.transaction
    (r"session\.transaction|no attribute 'transaction'", "get_transaction in_transaction Session transaction"),
    # 23 cascade_backrefs: silent, so the symptom is all there is
    (
        r"never (got )?insert|not (being )?(saved|inserted|persisted|added)|isn'?t (saved|inserted)|backref",
        "cascade_backrefs backref cascade save-update session.add",
    ),
]

_COMPILED = [(re.compile(pattern), words) for pattern, words in GLOSSARY]


# 24 a write through a Connection that nobody committed: silent, so again only symptoms.
LOST_WRITE = re.compile(
    r"(need|have|forg[eo]t|should|must|supposed) (i )?(to )?(call |run )?(a )?commit"
    r"|(inserts?|updates?|deletes?|writes?|rows?|data|changes)\b.*\b"
    r"(disappear\w*|lost|gone|vanish\w*|not (being )?(saved|persisted|committed|written))"
    r"|without (a |calling )?commit"
    r"|(isn'?t|aren'?t|not) (being )?(saved|persisted|committed)"
)
# The same symptom with one of these words is the backref break, row 23.
NOT_LOST_WRITE = re.compile(r"backref|relationship|cascade|many-to-one|\bappend")
LOST_WRITE_WORDS = "commit as you go Connection.commit engine.begin library level autocommit removed"
LOST_WRITE_MEANING = "Connection does not autocommit in 2.0, call commit() after execute insert"


def is_lost_write(question: str) -> bool:
    q = question.lower()
    return bool(LOST_WRITE.search(q)) and not NOT_LOST_WRITE.search(q)


def meaning(question: str) -> str:
    """What the embedded half of search is given: the question as typed, except for a
    lost write (see the module docstring)."""
    return f"{question} {LOST_WRITE_MEANING}" if is_lost_write(question) else question


def expansion(question: str) -> str:
    """The doc words for every row the question matches, or '' if none."""
    if is_lost_write(question):
        return LOST_WRITE_WORDS
    q = question.lower()
    return " ".join(words for rx, words in _COMPILED if rx.search(q))


def expand(question: str) -> str:
    """The question with its glossary words appended; unchanged if none match."""
    extra = expansion(question)
    return f"{question} {extra}" if extra else question
