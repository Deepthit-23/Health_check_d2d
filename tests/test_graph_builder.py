"""Tests for knowledge graph node/edge upsert logic."""

import tempfile
from pathlib import Path

import pytest

from repo_health.db.connection import init_db, transaction
from repo_health.graph.builder import upsert_file, upsert_node, upsert_edge, get_node_id_by_name
from repo_health.parsers.base import ParsedNode


SHA1 = "aaaa0000000000000000000000000000000000a1"
SHA2 = "bbbb0000000000000000000000000000000000b2"


@pytest.fixture
def db():
    with tempfile.TemporaryDirectory() as tmpdir:
        conn = init_db(Path(tmpdir) / "test.db")
        # Insert stub commits to satisfy FK constraints
        conn.execute(
            "INSERT INTO commits (sha, author_name, author_email, authored_at, message) VALUES (?,?,?,?,?)",
            (SHA1, "Alice", "a@x.com", "2024-01-01T00:00:00Z", "c1"),
        )
        conn.execute(
            "INSERT INTO commits (sha, author_name, author_email, authored_at, message) VALUES (?,?,?,?,?)",
            (SHA2, "Bob", "b@x.com", "2024-01-02T00:00:00Z", "c2"),
        )
        conn.commit()
        yield conn
        conn.close()


def _make_node(name="my_func", qname=None, ntype="function"):
    return ParsedNode(
        name=name,
        qualified_name=qname or f"mymodule::{name}",
        node_type=ntype,
        start_line=1,
        end_line=20,
        loc=15,
        cyclomatic_complexity=3.0,
        nesting_depth=2,
        param_count=1,
    )


def test_upsert_file_creates_row(db):
    with transaction(db):
        fid = upsert_file(db, "src/auth.py", "python", SHA1)
    assert fid is not None
    row = db.execute("SELECT * FROM files WHERE id = ?", (fid,)).fetchone()
    assert row["repo_path"] == "src/auth.py"
    assert row["language"] == "python"


def test_upsert_file_idempotent(db):
    with transaction(db):
        id1 = upsert_file(db, "src/auth.py", "python", SHA1)
        id2 = upsert_file(db, "src/auth.py", "python", SHA2)
    assert id1 == id2


def test_upsert_node_creates_row(db):
    with transaction(db):
        fid  = upsert_file(db, "src/auth.py", "python", SHA1)
        node = _make_node()
        nid  = upsert_node(db, fid, SHA1, "python", node)
    assert nid is not None
    row = db.execute("SELECT * FROM nodes WHERE id = ?", (nid,)).fetchone()
    assert row["qualified_name"] == "mymodule::my_func"
    assert row["node_type"] == "function"


def test_upsert_node_idempotent_different_commits(db):
    with transaction(db):
        fid  = upsert_file(db, "src/auth.py", "python", SHA1)
        node = _make_node()
        id1  = upsert_node(db, fid, SHA1, "python", node)
        id2  = upsert_node(db, fid, SHA2, "python", node)
    assert id1 == id2


def test_node_snapshot_created_per_commit(db):
    with transaction(db):
        fid  = upsert_file(db, "src/auth.py", "python", SHA1)
        node = _make_node()
        nid  = upsert_node(db, fid, SHA1, "python", node)
        upsert_node(db, fid, SHA2, "python", node)
    snapshots = db.execute(
        "SELECT * FROM node_snapshots WHERE node_id = ?", (nid,)
    ).fetchall()
    assert len(snapshots) == 2


def test_upsert_edge(db):
    with transaction(db):
        fid  = upsert_file(db, "src/auth.py", "python", SHA1)
        n1   = upsert_node(db, fid, SHA1, "python", _make_node("caller", "mod::caller"))
        n2   = upsert_node(db, fid, SHA1, "python", _make_node("callee", "mod::callee"))
        eid  = upsert_edge(db, n1, n2, "CALLS", SHA1)
    assert eid is not None
    row = db.execute("SELECT * FROM edges WHERE id = ?", (eid,)).fetchone()
    assert row["edge_type"] == "CALLS"


def test_upsert_edge_idempotent(db):
    with transaction(db):
        fid  = upsert_file(db, "src/auth.py", "python", SHA1)
        n1   = upsert_node(db, fid, SHA1, "python", _make_node("caller", "mod::caller"))
        n2   = upsert_node(db, fid, SHA1, "python", _make_node("callee", "mod::callee"))
        e1   = upsert_edge(db, n1, n2, "CALLS", SHA1)
        e2   = upsert_edge(db, n1, n2, "CALLS", SHA2)
    assert e1 == e2


def test_get_node_id_by_name(db):
    with transaction(db):
        fid  = upsert_file(db, "src/auth.py", "python", SHA1)
        node = _make_node()
        nid  = upsert_node(db, fid, SHA1, "python", node)
    found = get_node_id_by_name(db, "mymodule::my_func")
    assert found == nid


def test_get_node_id_nonexistent(db):
    assert get_node_id_by_name(db, "doesnt::exist") is None
