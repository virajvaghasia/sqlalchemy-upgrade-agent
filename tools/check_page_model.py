"""Are the page model's 52 delivered answers CORRECT? Each main claim, run on 2.0.51.

    uv run --no-project --with 'sqlalchemy==2.0.51' --with aiosqlite --with greenlet python tools/check_page_model.py

WHAT IT CHECKS

The answers `nemotron-3.5-super-vl-120b` (thinking off) gave in the round-2 screen
(`deliverables/model-screen.json`) that count toward its 52 of 91: the docs can answer
the question, the answer page was in the prompt, and it did not decline.

HOW

- An AI assistant (Claude) read all 52 answers and compared each one's main claim with the
  claim `check_nemotron_all.py` runs for the same question. Where they are the same, that
  check is reused (`REUSED`). Where they differ, a new one is written here.
- Every verdict comes from running code, but which claim is the main one is that reading's
  choice, made knowing how the earlier model's checks had come out. **No person has
  reviewed it.**
- A slip outside the main claim is listed in `SLIPS`, so a pass does not hide it.
- `NOT_CHECKABLE` never counts as correct. A crash in a check is `ERROR`, not a verdict.
"""

import json
import pathlib
import sys
import warnings

import check_nemotron_all as earlier
import sqlalchemy as sa
from sqlalchemy import exc, orm
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Several reused checks throw away a class `models()` returns; if it is garbage-collected
# before SQLAlchemy resolves relationship("Address"), the check crashes (g088 and g098 did, on
# this file's first run). Keep every set alive for the whole run.
_KEEP: list = []
_models = earlier.models


def _models_kept():
    _KEEP.append(_models())
    return _KEEP[-1]


earlier.models = _models_kept
MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b (thinking off)"
N = earlier.NOT_CHECKABLE

REUSED = (
    "g002 g004 g006 g008 g013 g015 g017 g018 g019 g021 g024 g025 g026 g027 g029 g031 g032 g033 g034 g035 "
    "g038 g041 g043 g044 g045 g046 g048 g049 g050 g051 g055 g062 g080 g081 g088 g095 g098 g106 g109 g111 "
    "g115 g118 g121"
).split()

SLIPS = {
    "g004": "says writes need connection.begin(); conn.commit() works too, and its first example never commits",
    "g015": "the code imports sqlalchemy.future.orm, which does not exist (the docs' misprint; the page corrects it)",
    "g030": "calls the old import 'not correct'; on 2.0 it still works, with a warning that it moved",
    "g062": "the code uses Literal without importing it",
    "g121": "the code imports sqlalchemy.future.orm, which does not exist (the docs' misprint; the page corrects it)",
}


def g030():
    CLAIM = "declarative_base and declared_attr are imported from sqlalchemy.orm in 2.0"
    from sqlalchemy.orm import declarative_base, declared_attr

    return CLAIM, callable(declarative_base) and declared_attr is not None


def g047():
    CLAIM = "begin_nested() is a SAVEPOINT: rolling it back keeps the outer work, and session.commit() inside commits it all"
    Base, User, Address, _ = earlier.models()
    engine = earlier.savepoint_engine()
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(User(name="kept"))
        nested = s.begin_nested()
        s.add(User(name="dropped"))
        s.flush()
        nested.rollback()
        s.begin_nested()
        s.add(User(name="inner"))
        s.commit()
        outermost = not s.in_transaction()
    with Session(engine) as s:
        names = sorted(s.scalars(sa.select(User.name)))
    return CLAIM, outermost and names == ["inner", "kept"]


def g053():
    CLAIM = "session.get(User, 1) returns the row by primary key"
    _, User, Address, engine = earlier.models()
    with Session(engine) as s:
        s.add(User(id=1, name="a"))
        s.commit()
        return CLAIM, s.get(User, 1).name == "a"


def g078():
    return "the answer only says the sources do not cover suppressing the warnings", N


def g079():
    return "session.get(), and select().options() through execute().unique(); the rest is 'not covered'", N


def g083():
    CLAIM = "Engine has no execute(); Connection.execute runs the statement"
    engine = sa.create_engine("sqlite://")
    with engine.connect() as conn:
        works = conn.execute(sa.select(sa.literal(1))).scalar() == 1
    return CLAIM, not hasattr(engine, "execute") and works


def g087():
    CLAIM = "on 2.0 a server_default is missing right after flush unless the mapper sets eager_defaults=True"

    class Base(DeclarativeBase):
        pass

    class D(Base):
        __tablename__ = "d"
        id: Mapped[int] = mapped_column(primary_key=True)
        v: Mapped[str] = mapped_column(server_default="x")

    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        d = D()
        s.add(d)
        s.flush()
        return CLAIM, "v" not in d.__dict__


def g103():
    CLAIM = (
        "deferred_raiseload raises InvalidRequestError on access; undefer() loads it; a deferred_group loads together"
    )

    class Base(DeclarativeBase):
        pass

    class D(Base):
        __tablename__ = "d"
        id: Mapped[int] = mapped_column(primary_key=True)
        v: Mapped[str] = mapped_column(deferred=True, deferred_raiseload=True)
        a: Mapped[str] = mapped_column(deferred=True, deferred_group="g")
        b: Mapped[str] = mapped_column(deferred=True, deferred_group="g")

    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(D(v="x", a="1", b="2"))
        s.commit()
        d = s.scalars(sa.select(D)).one()
        refused = earlier.raises(lambda: d.v, exc.InvalidRequestError)
        d.a  # noqa: B018 -- the access is what loads the group
        together = "b" in d.__dict__
        s.expunge_all()
        loaded = s.scalars(sa.select(D).options(orm.undefer(D.v))).one().v == "x"
    return CLAIM, refused and together and loaded


def g110():
    CLAIM = "on 1.4, create_engine(future=True) needs text(), has no engine.execute() and does not autocommit"
    out = earlier.on_14(
        "import sqlalchemy as sa\n"
        "from sqlalchemy.pool import StaticPool\n"
        "e = sa.create_engine('sqlite://', future=True, poolclass=StaticPool)\n"
        "def bad(f):\n"
        "    try:\n        f()\n    except Exception:\n        return True\n    return False\n"
        "with e.begin() as c:\n    c.execute(sa.text('create table t (x int)'))\n"
        "with e.connect() as c:\n"
        "    s = bad(lambda: c.execute('select 1'))\n"
        "    c.execute(sa.text('insert into t values (1)'))\n"
        "with e.connect() as c:\n    n = c.execute(sa.text('select count(*) from t')).scalar()\n"
        "print(s, bad(lambda: e.execute(sa.text('select 1'))), n)\n",
        warn20=False,
    )
    return CLAIM, out.strip().endswith("True True 0")


OWN = {k: v for k, v in globals().items() if k.startswith("g") and k[1:].isdigit()}
CHECKS = {**{i: earlier.CHECKS[i] for i in REUSED}, **OWN}


def delivered() -> list[str]:
    golden = {i["id"]: i for i in json.loads((ROOT / "deliverables/golden.json").read_text())["items"]}
    rows = json.loads((ROOT / "deliverables/model-screen.json").read_text())[MODEL]
    return sorted(
        r["id"]
        for r in rows
        if golden[r["id"]]["answerable"]
        and not r["refused"]
        and not r["empty"]
        and set(golden[r["id"]].get("answer_chunk_ids", golden[r["id"]].get("answer_chunks", []))) & set(r["hits"])
    )


def main() -> None:
    if sa.__version__ != earlier.PIN:
        sys.exit(f"these checks are about {earlier.PIN}; this environment has {sa.__version__}")
    warnings.simplefilter("ignore")
    ids = delivered()
    print(f"THE PAGE MODEL'S {len(ids)} DELIVERED ANSWERS, MAIN CLAIMS RUN: sqlalchemy {sa.__version__}\n")
    tally: dict[str, list[str]] = {"PASS": [], "FAIL": [], N: [], "ERROR": []}
    for i in ids:
        try:
            claim, ok = CHECKS[i]()
            verdict = N if ok == N else ("PASS" if ok else "FAIL")
        except Exception as e:  # a bug in the check, not a verdict on the answer
            claim, verdict = f"{type(e).__name__}: {str(e)[:90]}", "ERROR"
        tally[verdict].append(i)
        print(f"  {i}  {verdict:<14} {claim}")
        if i in SLIPS:
            print(f"        slip:          {SLIPS[i]}")
    done = len(tally["PASS"]) + len(tally["FAIL"])
    print("\n  " + "  ".join(f"{k} {len(v)}" for k, v in tally.items()))
    if done:
        print(f"  {len(tally['PASS'])} of {done} checkable main claims hold ({len(tally['PASS']) / done:.0%})")
    for k in ("FAIL", N, "ERROR"):
        if tally[k]:
            print(f"  {k:<14} {' '.join(tally[k])}")


if __name__ == "__main__":
    main()
