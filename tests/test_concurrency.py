"""Concurrency (§7c): real threads, separate sessions, file-backed SQLite. DB constraints decide."""
import threading

import pytest
from sqlalchemy import func, select

from app import auth, db, ledger, models, schemas, seed
from tests.conftest import entry


@pytest.fixture
def factory(db_url):
    engine = db.make_engine(db_url)
    models.Base.metadata.create_all(engine)
    Session = db.make_session_factory(engine)
    with Session() as s:
        seed.seed(s)
        s.commit()
    yield Session
    engine.dispose()


@pytest.fixture
def principal(factory):
    with factory() as s:
        return auth.principal_for_key(s, "alice-write")


def _run_concurrently(n, fn):
    barrier = threading.Barrier(n)
    results, errors = [], []
    lock = threading.Lock()

    def worker():
        try:
            barrier.wait(timeout=10)
            out = fn()
            with lock:
                results.append(out)
        except Exception as exc:  # noqa: BLE001 - we want every failure mode
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "thread hung (deadlock / lock wait?)"
    return results, errors


def _count(factory, *where):
    with factory() as s:
        return s.scalar(select(func.count()).select_from(models.Entry).where(*where))


def test_ten_threads_same_external_id_one_row(factory, principal):
    payload = entry(external_id="RACE-1")

    def record():
        with factory() as s:
            res = ledger.record_entry(s, principal, schemas.EntryIn(**payload))
            s.commit()
            return res.entry.id

    results, errors = _run_concurrently(10, record)
    assert _count(factory, models.Entry.external_id == "RACE-1") == 1
    # losers either got the existing entry back (idempotent) or a clean error — never a second row
    # Losers must get the existing entry back, not crash (e.g. "database is locked").
    assert errors == [], f"unexpected errors: {errors!r}"
    assert len(results) == 10
    assert len(set(results)) == 1


def test_two_threads_reverse_same_entry_one_wins(factory, principal):
    with factory() as s:
        res = ledger.record_entry(s, principal, schemas.EntryIn(**entry(external_id="REV-1")))
        s.commit()
        entry_id = res.entry.id

    def reverse():
        with factory() as s:
            rev = ledger.reverse_entry(s, principal, entry_id, "dup")
            s.commit()
            return rev.id

    results, errors = _run_concurrently(2, reverse)
    assert len(results) == 1, f"results={results} errors={errors!r}"
    assert len(errors) == 1
    assert isinstance(errors[0], ledger.Conflict), repr(errors[0])
    # ledger.Conflict expected; any exception is acceptable as long as no second reversal row exists
    assert _count(factory, models.Entry.reverses_id == entry_id) == 1
