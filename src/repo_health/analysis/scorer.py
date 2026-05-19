"""
Composite health score calculator.

Each dimension is normalised to a 0–100 sub-score (100 = best).
The final score is a weighted sum defined in Config.HealthWeights.
All inputs are plain floats — pure function, no DB access.
"""

from __future__ import annotations

import sqlite3
import statistics

from ..config import Config, get_config


def _normalise(value: float, good: float, bad: float, invert: bool = True) -> float:
    """
    Map value onto [0, 100].
    If invert=True:  lower value → higher score (cyclomatic, coupling, nesting).
    If invert=False: higher value → higher score (clustering, bus_factor).
    """
    if good == bad:
        return 100.0
    if invert:
        if value <= good:
            return 100.0
        if value >= bad:
            return 0.0
        return 100.0 * (bad - value) / (bad - good)
    else:
        if value >= good:
            return 100.0
        if value <= bad:
            return 0.0
        return 100.0 * (value - bad) / (good - bad)


def compute_health_score(metrics: dict, cfg: Config | None = None) -> float:
    """
    metrics keys expected (all floats):
        avg_cyclomatic, module_coupling, bus_factor,
        avg_nesting_depth, avg_clustering
    Returns float 0–100.
    """
    if cfg is None:
        cfg = get_config()
    t = cfg.thresholds
    w = cfg.weights

    cc_score   = _normalise(metrics.get("avg_cyclomatic", 1.0),
                             t.cyclomatic_good, t.cyclomatic_bad, invert=True)
    coup_score = _normalise(metrics.get("module_coupling", 0.0),
                             t.coupling_good, t.coupling_bad, invert=True)
    bf_score   = _normalise(metrics.get("bus_factor", 1.0),
                             float(t.bus_factor_good), float(t.bus_factor_bad), invert=False)
    nest_score = _normalise(metrics.get("avg_nesting_depth", 0.0),
                             t.nesting_good, t.nesting_bad, invert=True)
    clust_score = _normalise(metrics.get("avg_clustering", 0.0),
                              t.clustering_good, t.clustering_bad, invert=False)

    score = (
        w.cyclomatic  * cc_score
        + w.coupling  * coup_score
        + w.bus_factor * bf_score
        + w.nesting   * nest_score
        + w.clustering * clust_score
    )
    return round(min(100.0, max(0.0, score)), 2)


def compute_aggregate_node_metrics(
    conn: sqlite3.Connection, commit_sha: str
) -> dict[str, float]:
    """Pull per-node snapshot metrics and aggregate to commit level."""
    rows = conn.execute(
        """SELECT cyclomatic_complexity, nesting_depth, loc
           FROM node_snapshots
           WHERE commit_sha = ? AND is_present = 1""",
        (commit_sha,),
    ).fetchall()

    if not rows:
        return {
            "avg_cyclomatic": 1.0, "max_cyclomatic": 1.0,
            "p90_cyclomatic": 1.0, "avg_nesting_depth": 0.0,
            "max_nesting_depth": 0, "total_loc": 0,
            "total_functions": 0,
        }

    cc_vals = [r["cyclomatic_complexity"] for r in rows]
    nd_vals = [r["nesting_depth"] for r in rows]
    cc_sorted = sorted(cc_vals)
    p90_idx = max(0, int(len(cc_sorted) * 0.9) - 1)

    file_loc = conn.execute(
        "SELECT COALESCE(SUM(loc), 0) as total FROM file_snapshots WHERE commit_sha = ?",
        (commit_sha,),
    ).fetchone()["total"]

    total_files = conn.execute(
        "SELECT COUNT(*) as c FROM file_snapshots WHERE commit_sha = ? AND status != 'deleted'",
        (commit_sha,),
    ).fetchone()["c"]

    total_classes = conn.execute(
        """SELECT COUNT(*) as c FROM nodes n
           JOIN node_snapshots ns ON ns.node_id = n.id
           WHERE ns.commit_sha = ? AND ns.is_present = 1 AND n.node_type = 'class'""",
        (commit_sha,),
    ).fetchone()["c"]

    return {
        "avg_cyclomatic":    round(statistics.mean(cc_vals), 4),
        "max_cyclomatic":    round(max(cc_vals), 4),
        "p90_cyclomatic":    round(cc_sorted[p90_idx], 4),
        "avg_nesting_depth": round(statistics.mean(nd_vals), 4),
        "max_nesting_depth": int(max(nd_vals)),
        "total_loc":         int(file_loc),
        "total_files":       int(total_files),
        "total_functions":   len(rows),
        "total_classes":     int(total_classes),
    }


def store_commit_metrics(conn: sqlite3.Connection, commit_sha: str,
                          all_metrics: dict) -> None:
    """Upsert the aggregate commit_metrics row."""
    conn.execute(
        """INSERT OR REPLACE INTO commit_metrics (
               commit_sha, total_loc, total_files, total_functions, total_classes,
               avg_cyclomatic, max_cyclomatic, p90_cyclomatic,
               avg_nesting_depth, max_nesting_depth,
               module_coupling, max_degree_centrality, avg_clustering,
               edge_count, node_count,
               bus_factor, max_single_author_pct,
               health_score
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            commit_sha,
            all_metrics.get("total_loc", 0),
            all_metrics.get("total_files", 0),
            all_metrics.get("total_functions", 0),
            all_metrics.get("total_classes", 0),
            all_metrics.get("avg_cyclomatic", 1.0),
            all_metrics.get("max_cyclomatic", 1.0),
            all_metrics.get("p90_cyclomatic", 1.0),
            all_metrics.get("avg_nesting_depth", 0.0),
            all_metrics.get("max_nesting_depth", 0),
            all_metrics.get("module_coupling", 0.0),
            all_metrics.get("max_degree_centrality", 0.0),
            all_metrics.get("avg_clustering", 0.0),
            all_metrics.get("edge_count", 0),
            all_metrics.get("node_count", 0),
            all_metrics.get("bus_factor", 1),
            all_metrics.get("max_single_author_pct", 100.0),
            all_metrics.get("health_score", 100.0),
        ),
    )
