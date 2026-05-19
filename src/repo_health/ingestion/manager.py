"""
Core ingestion manager.

Implements the incremental commit processing loop:
  1. Walk commits oldest → newest.
  2. Baseline (first) commit: parse ALL files.
  3. Subsequent commits: parse ONLY diff-changed files (git diff-tree).
  4. After each commit: compute structural metrics, health score, detect drift.
  5. If drift threshold crossed: queue LLM alert (non-blocking).

Design invariant: no commit is re-processed if it already has a commit_metrics row.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Callable

from ..config import Config, get_config
from ..db.connection import transaction
from ..graph import builder as graph_builder
from ..graph.bus_factor import compute_bus_factor, store_blame_entries
from ..graph.structural import compute_structural_metrics
from ..analysis.scorer import (
    compute_aggregate_node_metrics,
    compute_health_score,
    store_commit_metrics,
)
from ..analysis.drift_detector import detect_drift, store_alert
from ..ingestion.git_reader import (
    CommitInfo,
    get_commit_history,
    get_diff_files,
    get_diff_stat,
    get_file_content_at_commit,
    get_blame,
    count_total_commits,
)
from ..parsers import parse_file


@dataclass
class IngestionProgress:
    total: int
    current: int
    commit_sha: str
    commit_msg: str
    alerts_fired: int
    errors: list[str]

    @property
    def pct(self) -> float:
        return (self.current / self.total * 100) if self.total else 0.0


ProgressCallback = Callable[[IngestionProgress], None]


def _is_processed(conn: sqlite3.Connection, sha: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM commit_metrics WHERE commit_sha = ?", (sha,)
    ).fetchone()
    return row is not None


def _store_commit(conn: sqlite3.Connection, info: CommitInfo,
                  files_changed: int, insertions: int, deletions: int) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO commits
           (sha, parent_sha, author_name, author_email, authored_at,
            message, files_changed, insertions, deletions)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (info.sha, info.parent_sha, info.author_name, info.author_email,
         info.authored_at, info.message, files_changed, insertions, deletions),
    )


def _process_commit(
    conn: sqlite3.Connection,
    repo_path: str,
    info: CommitInfo,
    cfg: Config,
) -> list[dict]:
    """
    Process a single commit. Returns list of alert dicts (may be empty).
    """
    diff_files = get_diff_files(repo_path, info.sha, info.parent_sha)
    files_changed, insertions, deletions = get_diff_stat(repo_path, info.sha, info.parent_sha)

    with transaction(conn):
        _store_commit(conn, info, files_changed, insertions, deletions)

        for entry in diff_files:
            language = cfg.language_for(entry.new_path)

            if entry.status == "D":
                # Mark file's nodes as deleted in this commit
                file_row = conn.execute(
                    "SELECT id FROM files WHERE repo_path = ?", (entry.new_path,)
                ).fetchone()
                if file_row:
                    dead_nodes = conn.execute(
                        "SELECT id FROM nodes WHERE file_id = ?", (file_row["id"],)
                    ).fetchall()
                    for n in dead_nodes:
                        graph_builder.mark_node_deleted(conn, n["id"], info.sha)
                    conn.execute(
                        "UPDATE files SET last_seen_sha = ? WHERE id = ?",
                        (info.sha, file_row["id"]),
                    )
                continue

            if language is None:
                # Still register the file for LOC tracking even if no AST
                file_id = graph_builder.upsert_file(conn, entry.new_path, "unknown", info.sha)
                source = get_file_content_at_commit(repo_path, entry.new_path, info.sha,
                                                     timeout=cfg.parser_timeout)
                if source:
                    raw = len(source.splitlines())
                    loc = sum(1 for ln in source.splitlines() if ln.strip())
                    graph_builder.record_file_snapshot(
                        conn, file_id, info.sha, entry.status, loc, raw
                    )
                continue

            source = get_file_content_at_commit(repo_path, entry.new_path, info.sha,
                                                 timeout=cfg.parser_timeout)
            if source is None:
                continue

            parse_result = parse_file(source, entry.new_path, language)
            if parse_result:
                graph_builder.ingest_parse_result(conn, parse_result, info.sha, entry.status)

            # Blame (skip for very large files to stay within budget)
            source_lines = len(source.splitlines())
            if source_lines < 5000 and language in ("python", "typescript", "javascript", "java"):
                blame = get_blame(repo_path, entry.new_path, info.sha,
                                  timeout=cfg.blame_timeout)
                if blame:
                    file_row = conn.execute(
                        "SELECT id FROM files WHERE repo_path = ?", (entry.new_path,)
                    ).fetchone()
                    if file_row:
                        store_blame_entries(conn, file_row["id"], info.sha, blame)

    # ── aggregate metrics (after transaction so snapshots are committed) ──
    node_metrics   = compute_aggregate_node_metrics(conn, info.sha)
    struct_metrics = compute_structural_metrics(conn, info.sha)
    bus_metrics    = compute_bus_factor(conn, info.sha)

    all_metrics = {**node_metrics, **struct_metrics, **bus_metrics}
    all_metrics["health_score"] = compute_health_score(all_metrics, cfg)

    with transaction(conn):
        store_commit_metrics(conn, info.sha, all_metrics)
        conn.execute(
            "UPDATE commits SET processed_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE sha = ?",
            (info.sha,),
        )

    # ── drift detection ───────────────────────────────────────────────────
    alerts = detect_drift(conn, info.sha, info.parent_sha, cfg)
    with transaction(conn):
        for alert in alerts:
            store_alert(conn, alert)

    return alerts


def run_ingestion(
    conn: sqlite3.Connection,
    repo_path: str,
    cfg: Config | None = None,
    progress_cb: ProgressCallback | None = None,
    branch: str = "HEAD",
) -> dict:
    """
    Main entry point. Walks the commit timeline and processes each commit.

    Returns summary dict:
        {commits_processed, commits_skipped, alerts_fired, errors}
    """
    if cfg is None:
        cfg = get_config()

    commits = get_commit_history(repo_path, max_commits=cfg.max_commits, branch=branch)
    total = len(commits)
    processed = skipped = alerts_fired = 0
    errors: list[str] = []

    for idx, info in enumerate(commits, 1):
        if _is_processed(conn, info.sha):
            skipped += 1
            continue

        try:
            commit_alerts = _process_commit(conn, repo_path, info, cfg)
            alerts_fired += len(commit_alerts)
            processed += 1
        except Exception as exc:
            errors.append(f"{info.sha[:8]}: {exc}")
            # Don't abort — record a minimal commit row and continue
            try:
                with transaction(conn):
                    _store_commit(conn, info, 0, 0, 0)
            except Exception:
                pass

        if progress_cb:
            progress_cb(IngestionProgress(
                total=total,
                current=idx,
                commit_sha=info.sha,
                commit_msg=info.message[:60],
                alerts_fired=alerts_fired,
                errors=errors,
            ))

    return {
        "commits_total":    total,
        "commits_processed": processed,
        "commits_skipped":  skipped,
        "alerts_fired":     alerts_fired,
        "errors":           errors,
    }
