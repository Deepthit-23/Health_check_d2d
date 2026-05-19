"""Tests for bus factor calculation."""

import tempfile
from pathlib import Path

import pytest

from repo_health.db.connection import init_db, transaction
from repo_health.graph.bus_factor import compute_bus_factor, store_blame_entries
from repo_health.ingestion.git_reader import BlameEntry

SHA = "cccc0000000000000000000000000000000000c1"


@pytest.fixture
def db():
    with tempfile.TemporaryDirectory() as tmpdir:
        conn = init_db(Path(tmpdir) / "test.db")
        conn.execute(
            "INSERT INTO commits (sha, author_name, author_email, authored_at, message) VALUES (?,?,?,?,?)",
            (SHA, "Alice", "a@x.com", "2024-01-01T00:00:00Z", "init"),
        )
        conn.execute(
            "INSERT INTO files (repo_path, language, first_seen_sha, last_seen_sha) VALUES (?,?,?,?)",
            ("src/main.py", "python", SHA, SHA),
        )
        conn.commit()
        yield conn
        conn.close()


def _file_id(db):
    return db.execute("SELECT id FROM files WHERE repo_path = 'src/main.py'").fetchone()["id"]


def test_single_author_bus_factor_1(db):
    entries = [BlameEntry(SHA, "alice@x.com", 100)]
    with transaction(db):
        store_blame_entries(db, _file_id(db), SHA, entries)
    result = compute_bus_factor(db, SHA)
    assert result["bus_factor"] == 1.0
    assert result["max_single_author_pct"] == pytest.approx(100.0)


def test_two_authors_equal_split(db):
    entries = [
        BlameEntry(SHA, "alice@x.com", 50),
        BlameEntry(SHA, "bob@x.com",   50),
    ]
    with transaction(db):
        store_blame_entries(db, _file_id(db), SHA, entries)
    result = compute_bus_factor(db, SHA)
    # 1 author (alice) covers 50% exactly → bus factor = 1
    assert result["bus_factor"] == 1.0


def test_three_authors_bus_factor_2(db):
    entries = [
        BlameEntry(SHA, "alice@x.com", 40),
        BlameEntry(SHA, "bob@x.com",   30),
        BlameEntry(SHA, "carol@x.com", 30),
    ]
    with transaction(db):
        store_blame_entries(db, _file_id(db), SHA, entries)
    result = compute_bus_factor(db, SHA)
    # Alice (40%) alone < 50%, need alice+bob (70%) → bus factor = 2
    assert result["bus_factor"] == 2.0


def test_no_blame_data_returns_defaults(db):
    result = compute_bus_factor(db, SHA)
    assert result["bus_factor"] == 1.0
    assert result["max_single_author_pct"] == 100.0


def test_max_single_author_pct(db):
    entries = [
        BlameEntry(SHA, "alice@x.com", 80),
        BlameEntry(SHA, "bob@x.com",   20),
    ]
    with transaction(db):
        store_blame_entries(db, _file_id(db), SHA, entries)
    result = compute_bus_factor(db, SHA)
    assert result["max_single_author_pct"] == pytest.approx(80.0)
