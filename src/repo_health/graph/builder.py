"""
Knowledge graph builder.

Upserts nodes and edges into SQLite, versioned by commit SHA.
Creates node_snapshots and edge presence records for time-travel queries.
"""

from __future__ import annotations

import sqlite3

from ..parsers.base import ParseResult


def upsert_file(conn: sqlite3.Connection, repo_path: str, language: str,
                commit_sha: str) -> int:
    row = conn.execute(
        "SELECT id FROM files WHERE repo_path = ?", (repo_path,)
    ).fetchone()
    if row:
        conn.execute(
            "UPDATE files SET last_seen_sha = ?, language = COALESCE(NULLIF(language,''), ?) WHERE id = ?",
            (commit_sha, language, row["id"]),
        )
        return row["id"]
    cur = conn.execute(
        "INSERT INTO files (repo_path, language, first_seen_sha, last_seen_sha) VALUES (?,?,?,?)",
        (repo_path, language, commit_sha, commit_sha),
    )
    return cur.lastrowid


def record_file_snapshot(conn: sqlite3.Connection, file_id: int, commit_sha: str,
                          status: str, loc: int, raw_lines: int) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO file_snapshots
           (file_id, commit_sha, status, loc, raw_lines) VALUES (?,?,?,?,?)""",
        (file_id, commit_sha, status, loc, raw_lines),
    )


def upsert_node(conn: sqlite3.Connection, file_id: int, commit_sha: str,
                language: str, node) -> int:
    """
    node: ParsedNode dataclass.
    Returns the stable node.id from the nodes table.
    """
    row = conn.execute(
        "SELECT id FROM nodes WHERE qualified_name = ? AND file_id = ?",
        (node.qualified_name, file_id),
    ).fetchone()

    if row:
        node_id = row["id"]
        conn.execute(
            "UPDATE nodes SET last_seen_sha = ? WHERE id = ?",
            (commit_sha, node_id),
        )
    else:
        cur = conn.execute(
            """INSERT INTO nodes
               (qualified_name, node_type, name, file_id, language, first_seen_sha, last_seen_sha)
               VALUES (?,?,?,?,?,?,?)""",
            (node.qualified_name, node.node_type, node.name,
             file_id, language, commit_sha, commit_sha),
        )
        node_id = cur.lastrowid

    conn.execute(
        """INSERT OR REPLACE INTO node_snapshots
           (node_id, commit_sha, is_present, loc, cyclomatic_complexity,
            nesting_depth, param_count, start_line, end_line)
           VALUES (?,?,1,?,?,?,?,?,?)""",
        (node_id, commit_sha, node.loc, node.cyclomatic_complexity,
         node.nesting_depth, node.param_count, node.start_line, node.end_line),
    )
    return node_id


def mark_node_deleted(conn: sqlite3.Connection, node_id: int, commit_sha: str) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO node_snapshots
           (node_id, commit_sha, is_present, loc, cyclomatic_complexity, nesting_depth)
           VALUES (?,?,0,0,0,0)""",
        (node_id, commit_sha),
    )


def upsert_edge(conn: sqlite3.Connection, source_id: int, target_id: int,
                edge_type: str, commit_sha: str) -> int:
    row = conn.execute(
        "SELECT id FROM edges WHERE source_id=? AND target_id=? AND edge_type=?",
        (source_id, target_id, edge_type),
    ).fetchone()
    if row:
        conn.execute(
            "UPDATE edges SET last_seen_sha=? WHERE id=?",
            (commit_sha, row["id"]),
        )
        return row["id"]
    cur = conn.execute(
        """INSERT INTO edges (source_id, target_id, edge_type, first_seen_sha, last_seen_sha)
           VALUES (?,?,?,?,?)""",
        (source_id, target_id, edge_type, commit_sha, commit_sha),
    )
    return cur.lastrowid


def get_node_id_by_name(conn: sqlite3.Connection, qualified_name: str) -> int | None:
    row = conn.execute(
        "SELECT id FROM nodes WHERE qualified_name = ?", (qualified_name,)
    ).fetchone()
    return row["id"] if row else None


def get_nodes_for_file(conn: sqlite3.Connection, file_id: int,
                       commit_sha: str) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT n.id, n.qualified_name, ns.cyclomatic_complexity, ns.nesting_depth
           FROM nodes n
           JOIN node_snapshots ns ON ns.node_id = n.id AND ns.commit_sha = ?
           WHERE n.file_id = ? AND ns.is_present = 1""",
        (commit_sha, file_id),
    ).fetchall()


def ingest_parse_result(
    conn: sqlite3.Connection,
    result: ParseResult,
    commit_sha: str,
    file_status: str,
) -> dict[str, int]:
    """
    Persist a ParseResult into the graph database.
    Returns a mapping of qualified_name → node_id for edge resolution.
    """
    from ..ingestion.git_reader import _run_safe  # avoid circular at module level

    language = result.language
    file_id = upsert_file(conn, result.file_path, language, commit_sha)
    record_file_snapshot(conn, file_id, commit_sha, file_status, result.loc, result.raw_lines)

    qname_to_id: dict[str, int] = {}
    for node in result.nodes:
        nid = upsert_node(conn, file_id, commit_sha, language, node)
        qname_to_id[node.qualified_name] = nid

    # Resolve edges where both endpoints are known in this file
    for edge in result.edges:
        src_id = qname_to_id.get(edge.source_qualified)
        if src_id is None:
            src_id = get_node_id_by_name(conn, edge.source_qualified)
        tgt_id = qname_to_id.get(edge.target_qualified)
        if tgt_id is None:
            tgt_id = get_node_id_by_name(conn, edge.target_qualified)

        if src_id and tgt_id and src_id != tgt_id:
            upsert_edge(conn, src_id, tgt_id, edge.edge_type, commit_sha)

    return qname_to_id
