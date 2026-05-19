"""Tests for drift detection logic."""

import json
import tempfile
from pathlib import Path

import pytest

from repo_health.db.connection import init_db, transaction
from repo_health.analysis.drift_detector import detect_drift, _build_delta


@pytest.fixture
def db():
    with tempfile.TemporaryDirectory() as tmpdir:
        conn = init_db(Path(tmpdir) / "test.db")
        yield conn
        conn.close()


def _insert_commit(conn, sha, parent=None):
    conn.execute(
        "INSERT OR IGNORE INTO commits (sha, parent_sha, author_name, author_email, authored_at, message) "
        "VALUES (?,?,?,?,?,?)",
        (sha, parent, "Alice", "a@x.com", "2024-01-01T00:00:00Z", "test"),
    )


def _insert_metrics(conn, sha, health_score=80.0, avg_cc=4.0, coupling=0.05, bus_factor=3):
    conn.execute(
        """INSERT OR REPLACE INTO commit_metrics
           (commit_sha, total_loc, total_files, total_functions, total_classes,
            avg_cyclomatic, max_cyclomatic, p90_cyclomatic,
            avg_nesting_depth, max_nesting_depth,
            module_coupling, max_degree_centrality, avg_clustering,
            edge_count, node_count, bus_factor, max_single_author_pct, health_score)
           VALUES (?,0,0,0,0,?,?,?,0,0,?,0,0,0,0,?,0,?)""",
        (sha, avg_cc, avg_cc, avg_cc, coupling, bus_factor, health_score),
    )


def test_no_alert_when_no_parent(db):
    with transaction(db):
        _insert_commit(db, "sha1")
        _insert_metrics(db, "sha1", health_score=80.0)
    alerts = detect_drift(db, "sha1", None)
    assert alerts == []


def test_no_alert_small_drop(db):
    with transaction(db):
        _insert_commit(db, "sha1")
        _insert_commit(db, "sha2", parent="sha1")
        _insert_metrics(db, "sha1", health_score=80.0)
        _insert_metrics(db, "sha2", health_score=75.0)  # -6.25% — below threshold
    alerts = detect_drift(db, "sha2", "sha1")
    assert len(alerts) == 0


def test_composite_alert_on_large_drop(db):
    with transaction(db):
        _insert_commit(db, "sha1")
        _insert_commit(db, "sha2", parent="sha1")
        _insert_metrics(db, "sha1", health_score=80.0)
        _insert_metrics(db, "sha2", health_score=60.0)  # -25% — above threshold
    alerts = detect_drift(db, "sha2", "sha1")
    assert len(alerts) == 1
    assert alerts[0]["alert_type"] == "composite_drop"


def test_alert_pct_change_negative(db):
    with transaction(db):
        _insert_commit(db, "sha1")
        _insert_commit(db, "sha2", parent="sha1")
        _insert_metrics(db, "sha1", health_score=80.0)
        _insert_metrics(db, "sha2", health_score=50.0)  # -37.5%
    alerts = detect_drift(db, "sha2", "sha1")
    assert alerts[0]["pct_change"] < 0


def test_metric_delta_json_is_valid(db):
    with transaction(db):
        _insert_commit(db, "sha1")
        _insert_commit(db, "sha2", parent="sha1")
        _insert_metrics(db, "sha1", health_score=90.0, avg_cc=3.0)
        _insert_metrics(db, "sha2", health_score=65.0, avg_cc=8.0)
    alerts = detect_drift(db, "sha2", "sha1")
    assert alerts
    delta = json.loads(alerts[0]["metric_delta_json"])
    assert "health_score" in delta
    assert "avg_cyclomatic" in delta
    assert delta["avg_cyclomatic"]["previous"] == pytest.approx(3.0)
    assert delta["avg_cyclomatic"]["current"]  == pytest.approx(8.0)


def test_bus_factor_drop_alert(db):
    with transaction(db):
        _insert_commit(db, "sha1")
        _insert_commit(db, "sha2", parent="sha1")
        _insert_metrics(db, "sha1", health_score=85.0, bus_factor=3)
        _insert_metrics(db, "sha2", health_score=82.0, bus_factor=1)  # dropped by 2
    alerts = detect_drift(db, "sha2", "sha1")
    types = {a["alert_type"] for a in alerts}
    assert "bus_factor_drop" in types
