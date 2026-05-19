"""Tests for database schema initialization and basic operations."""

import sqlite3
import tempfile
from pathlib import Path

import pytest

from repo_health.db.connection import init_db, transaction, fetchone, fetchall


@pytest.fixture
def db():
    with tempfile.TemporaryDirectory() as tmpdir:
        conn = init_db(Path(tmpdir) / "test.db")
        yield conn
        conn.close()


def test_schema_creates_all_tables(db):
    tables = {r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    expected = {
        "commits", "files", "file_snapshots", "nodes",
        "node_snapshots", "edges", "authorship",
        "commit_metrics", "health_alerts",
    }
    assert expected.issubset(tables), f"Missing: {expected - tables}"


def test_can_insert_commit(db):
    with transaction(db):
        db.execute(
            "INSERT INTO commits (sha, author_name, author_email, authored_at, message) "
            "VALUES (?,?,?,?,?)",
            ("abc123def456abc123def456abc123def456abc1", "Alice", "alice@example.com",
             "2024-01-01T00:00:00Z", "Initial commit"),
        )
    row = fetchone(db, "SELECT * FROM commits WHERE sha = ?",
                   ("abc123def456abc123def456abc123def456abc1",))
    assert row is not None
    assert row["author_name"] == "Alice"


def test_idempotent_schema(db):
    """Calling init_db twice should not raise."""
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "idempotent.db"
        c1 = init_db(path)
        c2 = init_db(path)
        c1.close()
        c2.close()


def test_transaction_rollback_on_error(db):
    with transaction(db):
        db.execute(
            "INSERT INTO commits (sha, author_name, author_email, authored_at, message) "
            "VALUES (?,?,?,?,?)",
            ("rollbacksha0000000000000000000000000000001", "Bob", "b@x.com",
             "2024-01-02T00:00:00Z", "Rollback test"),
        )

    with pytest.raises(sqlite3.IntegrityError):
        with transaction(db):
            # Duplicate sha should fail
            db.execute(
                "INSERT INTO commits (sha, author_name, author_email, authored_at, message) "
                "VALUES (?,?,?,?,?)",
                ("rollbacksha0000000000000000000000000000001", "Bob", "b@x.com",
                 "2024-01-02T00:00:00Z", "Dup"),
            )

    # Original row should still exist (first transaction committed)
    row = fetchone(db, "SELECT sha FROM commits WHERE sha = ?",
                   ("rollbacksha0000000000000000000000000000001",))
    assert row is not None
