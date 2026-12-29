import sys

import pytest

from studio import db


class FakeRaw:
    def __init__(self):
        self.calls = []

    def commit(self):
        self.calls.append("commit")

    def rollback(self):
        self.calls.append("rollback")

    def close(self):
        self.calls.append("close")


def wrapped():
    conn = db._PurePython.__new__(db._PurePython)
    conn._conn = FakeRaw()
    return conn


def test_falls_back_when_psycopg_is_blocked(monkeypatch):
    monkeypatch.setitem(sys.modules, "psycopg", None)
    monkeypatch.setattr(db, "_PurePython", lambda url, timeout: ("pure", url, timeout))
    assert db.connect("postgresql://u:p@h/d", 5) == ("pure", "postgresql://u:p@h/d", 5)


def test_commits_on_success_and_rolls_back_on_error():
    conn = wrapped()
    with conn:
        pass
    assert conn._conn.calls == ["commit", "close"]

    conn = wrapped()
    with pytest.raises(ValueError), conn:
        raise ValueError
    assert conn._conn.calls == ["rollback", "close"]


def test_recognises_missing_schema_from_both_drivers():
    psycopg_error = Exception("missing")
    psycopg_error.sqlstate = "42P01"
    assert db.is_missing_schema(psycopg_error)
    assert db.is_missing_schema(Exception({"C": "42703"}))
    assert not db.is_missing_schema(Exception({"C": "23505"}))
    assert not db.is_missing_schema(Exception("other"))
