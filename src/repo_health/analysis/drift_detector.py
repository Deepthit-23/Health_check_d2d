"""
Drift detector — fires when composite health score drops ≥ 20% vs. parent commit.

Also identifies which sub-metrics breached their per-metric thresholds so
the LLM advisor receives a precise structured delta, not noisy raw diffs.
"""

from __future__ import annotations

import json
import sqlite3

from ..config import Config, get_config


def detect_drift(
    conn: sqlite3.Connection,
    commit_sha: str,
    parent_sha: str | None,
    cfg: Config | None = None,
) -> list[dict]:
    """
    Compare current commit metrics against parent.
    Returns a list of alert dicts (empty = no threshold crossed).
    Each alert dict is ready for storage in health_alerts.
    """
    if cfg is None:
        cfg = get_config()
    t = cfg.thresholds

    if parent_sha is None:
        return []   # baseline commit: no drift possible

    cur = conn.execute(
        "SELECT * FROM commit_metrics WHERE commit_sha = ?", (commit_sha,)
    ).fetchone()
    prev = conn.execute(
        "SELECT * FROM commit_metrics WHERE commit_sha = ?", (parent_sha,)
    ).fetchone()

    if not cur or not prev:
        return []

    cur_score  = cur["health_score"]
    prev_score = prev["health_score"]

    alerts = []

    # ── composite health drop ─────────────────────────────────────────────
    if prev_score > 0:
        pct_drop = (prev_score - cur_score) / prev_score * 100.0
    else:
        pct_drop = 0.0

    if pct_drop >= t.composite_drop_pct:
        delta = _build_delta(cur, prev)
        alerts.append({
            "commit_sha":       commit_sha,
            "parent_sha":       parent_sha,
            "alert_type":       "composite_drop",
            "previous_score":   prev_score,
            "current_score":    cur_score,
            "pct_change":       round(-pct_drop, 2),
            "metric_delta_json": json.dumps(delta),
        })
        return alerts   # composite alert already captures all sub-metrics

    # ── sub-metric spike alerts (no composite trigger yet) ────────────────
    cc_prev = prev["avg_cyclomatic"] or 1.0
    cc_cur  = cur["avg_cyclomatic"]  or 1.0
    cc_pct  = (cc_cur - cc_prev) / cc_prev * 100.0
    if cc_pct >= t.cyclomatic_spike_pct:
        delta = _build_delta(cur, prev)
        alerts.append({
            "commit_sha":       commit_sha,
            "parent_sha":       parent_sha,
            "alert_type":       "cyclomatic_spike",
            "previous_score":   prev_score,
            "current_score":    cur_score,
            "pct_change":       round(cc_pct, 2),
            "metric_delta_json": json.dumps(delta),
        })

    coup_prev = prev["module_coupling"] or 0.0
    coup_cur  = cur["module_coupling"]  or 0.0
    if coup_prev > 0:
        coup_pct = (coup_cur - coup_prev) / coup_prev * 100.0
        if coup_pct >= t.coupling_spike_pct:
            delta = _build_delta(cur, prev)
            alerts.append({
                "commit_sha":       commit_sha,
                "parent_sha":       parent_sha,
                "alert_type":       "coupling_spike",
                "previous_score":   prev_score,
                "current_score":    cur_score,
                "pct_change":       round(coup_pct, 2),
                "metric_delta_json": json.dumps(delta),
            })

    bf_drop = int(prev["bus_factor"]) - int(cur["bus_factor"])
    if bf_drop >= t.bus_factor_drop_abs:
        delta = _build_delta(cur, prev)
        alerts.append({
            "commit_sha":       commit_sha,
            "parent_sha":       parent_sha,
            "alert_type":       "bus_factor_drop",
            "previous_score":   prev_score,
            "current_score":    cur_score,
            "pct_change":       float(-bf_drop),
            "metric_delta_json": json.dumps(delta),
        })

    return alerts


def store_alert(conn: sqlite3.Connection, alert: dict) -> int:
    cur = conn.execute(
        """INSERT INTO health_alerts
           (commit_sha, parent_sha, alert_type, previous_score, current_score,
            pct_change, metric_delta_json)
           VALUES (?,?,?,?,?,?,?)""",
        (
            alert["commit_sha"], alert.get("parent_sha"),
            alert["alert_type"], alert["previous_score"],
            alert["current_score"], alert["pct_change"],
            alert["metric_delta_json"],
        ),
    )
    return cur.lastrowid


def _build_delta(cur: sqlite3.Row, prev: sqlite3.Row) -> dict:
    """Structured metric delta for LLM consumption — never raw code."""
    def _pct(new, old):
        if old and old != 0:
            return round((new - old) / abs(old) * 100, 2)
        return 0.0

    return {
        "health_score": {
            "previous": round(prev["health_score"], 2),
            "current":  round(cur["health_score"],  2),
            "delta_pct": _pct(cur["health_score"], prev["health_score"]),
        },
        "avg_cyclomatic": {
            "previous": round(prev["avg_cyclomatic"], 3),
            "current":  round(cur["avg_cyclomatic"],  3),
            "delta_pct": _pct(cur["avg_cyclomatic"], prev["avg_cyclomatic"]),
        },
        "max_cyclomatic": {
            "previous": round(prev["max_cyclomatic"], 1),
            "current":  round(cur["max_cyclomatic"],  1),
            "delta_pct": _pct(cur["max_cyclomatic"], prev["max_cyclomatic"]),
        },
        "module_coupling": {
            "previous": round(prev["module_coupling"], 4),
            "current":  round(cur["module_coupling"],  4),
            "delta_pct": _pct(cur["module_coupling"], prev["module_coupling"]),
        },
        "avg_clustering": {
            "previous": round(prev["avg_clustering"], 4),
            "current":  round(cur["avg_clustering"],  4),
            "delta_pct": _pct(cur["avg_clustering"], prev["avg_clustering"]),
        },
        "bus_factor": {
            "previous": int(prev["bus_factor"]),
            "current":  int(cur["bus_factor"]),
            "delta_abs": int(cur["bus_factor"]) - int(prev["bus_factor"]),
        },
        "total_loc": {
            "previous": int(prev["total_loc"]),
            "current":  int(cur["total_loc"]),
            "delta_abs": int(cur["total_loc"]) - int(prev["total_loc"]),
        },
        "total_functions": {
            "previous": int(prev["total_functions"]),
            "current":  int(cur["total_functions"]),
            "delta_abs": int(cur["total_functions"]) - int(prev["total_functions"]),
        },
        "edge_count": {
            "previous": int(prev["edge_count"]),
            "current":  int(cur["edge_count"]),
            "delta_abs": int(cur["edge_count"]) - int(prev["edge_count"]),
        },
    }
