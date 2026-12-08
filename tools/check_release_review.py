"""Run what the release-check review's cited 1.4 pages claim, on a real SQLAlchemy.

    uv run --no-project --with 'sqlalchemy==2.0.51' python -I tools/check_release_review.py
    uv run --no-project --with 'sqlalchemy==1.4.52' python -I tools/check_release_review.py

`deliverables/RELEASE-CHECK-REVIEW.md` rules on 37 warnings that an answer cited a
1.4 page. REAL there means the cited 1.4 text is wrong or misleading on 2.0.51, and
reading alone cannot settle that for a page whose code may or may not still run.
This runs the code each verdict leans on, tagged with the item ids that use it, on
an in-memory SQLite database. Run it on both versions: a line that fails on 1.4.52
as well is a mistake in the docs, not something that changed in 2.0.

Two lines decide verdicts on their own:
- `select(User, Address).join('addresses')`, from the 1.4 "Querying (2.0 style)"
  page, raises on 2.0.51 (and on 1.4.52).
- a `server_default` column IS in `__dict__` after flush on 2.0.51 and is NOT on
  1.4.52: 2.0 fetches it during the INSERT, which the 1.4 page says does not happen.

It imports nothing from this repo, so it runs in an environment holding only the
SQLAlchemy version under test.
"""

import contextlib
import warnings

import sqlalchemy as sa
from sqlalchemy import Column, DateTime, ForeignKey, Integer, MetaData, String, Table, create_engine, func, select, text
from sqlalchemy.orm import (
    Load,
    Session,
    aliased,
    declarative_base,
    joinedload,
    object_session,
    relationship,
    sessionmaker,
    with_polymorphic,
)

warnings.simplefilter("ignore")
print("version", sa.__version__)


def chk(name, fn):
    try:
        print(f"{name}: OK -> {fn()!r}")
    except Exception as e:
        print(f"{name}: RAISES {type(e).__name__}: {str(e).splitlines()[0][:110]}")


Base = declarative_base()


class User(Base):
    __tablename__ = "user_account"
    id = Column(Integer, primary_key=True)
    name = Column(String)
    addresses = relationship("Address", back_populates="user")
    created = Column(DateTime, server_default=func.now())


class Address(Base):
    __tablename__ = "address"
    id = Column(Integer, primary_key=True)
    email = Column(String)
    user_id = Column(ForeignKey("user_account.id"))
    user = relationship("User", back_populates="addresses")


class Employee(Base):
    __tablename__ = "employee"
    id = Column(Integer, primary_key=True)
    type = Column(String)
    company_id = Column(ForeignKey("company.id"))
    __mapper_args__ = {"polymorphic_on": type, "polymorphic_identity": "employee"}


class Engineer(Employee):
    __tablename__ = "engineer"
    id = Column(ForeignKey("employee.id"), primary_key=True)
    info = Column(String)
    __mapper_args__ = {"polymorphic_identity": "engineer"}


class Manager(Employee):
    __tablename__ = "manager"
    id = Column(ForeignKey("employee.id"), primary_key=True)
    data = Column(String)
    __mapper_args__ = {"polymorphic_identity": "manager"}


class Company(Base):
    __tablename__ = "company"
    id = Column(Integer, primary_key=True)
    employees = relationship(Employee)


e = create_engine("sqlite://")
chk("create_all(engine) [g007]", lambda: Base.metadata.create_all(e))
with e.connect() as c:
    chk("scalar_one on text('select 1') [g022]", lambda: c.execute(text("select 1")).scalar_one())
chk(
    "create_engine(future=True) [g026 g110 g085 glossary]",
    lambda: type(create_engine("sqlite://", future=True)).__name__,
)
chk("sessionmaker(future=True) [g026 g085]", lambda: sessionmaker(e, future=True)() is not None)
chk("Session(engine, future=True) [c01180]", lambda: Session(e, future=True) is not None)
chk("select(User, Address).join('addresses') [c01180]", lambda: str(select(User, Address).join("addresses")))
chk("engine.execute [c00032]", lambda: e.execute)


def bound_select():
    m = MetaData()
    t = Table("t", m, Column("a", Integer))
    m.bind = e
    m.create_all(e)
    return t.select().execute().all()


chk("metadata_obj.bind = engine then table.select().execute() [c00032]", bound_select)
with Session(e) as s:
    u = User(name="a", addresses=[Address(email="x"), Address(email="y")])
    s.add(u)
    s.commit()
with Session(e) as s:
    chk(
        "Query+joinedload collection uniques [g017 g040 g106]",
        lambda: len(s.query(User).options(joinedload(User.addresses)).all()),
    )
    chk(
        "select()+joinedload collection without unique()",
        lambda: len(s.execute(select(User).options(joinedload(User.addresses))).scalars().all()),
    )
    chk("Query.get [c01279]", lambda: s.query(User).get(1).name)
    chk("Query.count [g112]", lambda: s.query(User).filter(User.name.like("%a")).count())
    chk(
        "Load(User).load_only multi-entity Query [g080]",
        lambda: len(s.query(User, Address).join(User.addresses).options(Load(User).load_only(User.name)).all()),
    )
    a1, a2 = aliased(Address), aliased(Address)
    chk(
        "Query of_type aliased twice [g118]",
        lambda: (
            s.query(User.name, a1.email, a2.email)
            .join(User.addresses.of_type(a1))
            .join(User.addresses.of_type(a2))
            .all()
        ),
    )
    chk(
        "select of_type aliased [g011 c01114]",
        lambda: (
            s.execute(select(User).join(User.addresses.of_type(a1)).join(User.addresses.of_type(a2))).scalars().all()
            and "rows"
        ),
    )
    chk(
        "object_session().query().with_parent() [g056]",
        lambda: len(object_session(s.get(User, 1)).query(Address).with_parent(s.get(User, 1)).all()),
    )
    chk(
        "yield_per + unique [g109]",
        lambda: list(s.execute(select(User).execution_options(yield_per=1)).unique().scalars()),
    )
    chk("bulk_save_objects exists [g100]", lambda: hasattr(s, "bulk_save_objects"))
    chk("with_polymorphic Query [g120]", lambda: len(s.query(with_polymorphic(Employee, [Engineer, Manager])).all()))
    wp = with_polymorphic(Employee, [Engineer, Manager])
    chk(
        "joinedload of_type(non-aliased with_polymorphic) [c00903]",
        lambda: str(s.query(Company).options(joinedload(Company.employees.of_type(wp))).statement)[:40],
    )


@contextlib.contextmanager
def transaction(session):
    if not session.in_transaction():
        with session.begin():
            yield
    else:
        yield


def method_b(s):
    with transaction(s):
        s.add(User(name="b"))


def method_a(s):
    with transaction(s):
        method_b(s)


with Session(e) as s:
    chk("subtransaction recipe [c01281/2]", lambda: (method_a(s), s.query(User).filter_by(name="b").count())[1])
with Session(e) as s:
    u = User(name="srv")
    s.add(u)
    s.flush()
    chk("server_default in __dict__ after flush [c01063 g087]", lambda: "created" in u.__dict__)
chk("relationship(cascade_backrefs=False) [g098]", lambda: relationship("X", cascade_backrefs=False) is not None)
