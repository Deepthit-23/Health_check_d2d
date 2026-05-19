"""Tests for the health scorer — pure function, no DB needed."""

import pytest

from repo_health.analysis.scorer import compute_health_score
from repo_health.config import Config, HealthWeights, Thresholds


def _cfg():
    return Config()


def test_perfect_repo_scores_100():
    metrics = {
        "avg_cyclomatic":    1.0,
        "module_coupling":   0.01,
        "bus_factor":        5.0,
        "avg_nesting_depth": 1.0,
        "avg_clustering":    0.8,
    }
    score = compute_health_score(metrics, _cfg())
    assert score == pytest.approx(100.0, abs=0.1)


def test_terrible_repo_scores_near_0():
    metrics = {
        "avg_cyclomatic":    25.0,   # above bad threshold
        "module_coupling":   1.0,    # above bad threshold
        "bus_factor":        1.0,    # at bad threshold
        "avg_nesting_depth": 8.0,    # above bad threshold
        "avg_clustering":    0.0,    # at bad threshold
    }
    score = compute_health_score(metrics, _cfg())
    assert score < 5.0


def test_score_bounded_0_to_100():
    for cc in [0.5, 5.0, 20.0, 50.0]:
        for bf in [1.0, 2.0, 5.0]:
            metrics = {
                "avg_cyclomatic":    cc,
                "module_coupling":   0.1,
                "bus_factor":        bf,
                "avg_nesting_depth": 3.0,
                "avg_clustering":    0.3,
            }
            score = compute_health_score(metrics, _cfg())
            assert 0.0 <= score <= 100.0


def test_high_cyclomatic_lowers_score():
    base = {
        "avg_cyclomatic":    3.0,
        "module_coupling":   0.02,
        "bus_factor":        4.0,
        "avg_nesting_depth": 2.0,
        "avg_clustering":    0.6,
    }
    high_cc = {**base, "avg_cyclomatic": 18.0}
    assert compute_health_score(base, _cfg()) > compute_health_score(high_cc, _cfg())


def test_bus_factor_1_penalises_score():
    healthy = {
        "avg_cyclomatic":    3.0,
        "module_coupling":   0.02,
        "bus_factor":        4.0,
        "avg_nesting_depth": 2.0,
        "avg_clustering":    0.5,
    }
    risky = {**healthy, "bus_factor": 1.0}
    assert compute_health_score(healthy, _cfg()) > compute_health_score(risky, _cfg())


def test_missing_keys_default_safely():
    """Should not raise even if some keys are absent."""
    score = compute_health_score({}, _cfg())
    assert 0.0 <= score <= 100.0


def test_weights_sum_enforced():
    with pytest.raises(AssertionError):
        HealthWeights(cyclomatic=0.5, coupling=0.5, bus_factor=0.5,
                      nesting=0.1, clustering=0.1)
