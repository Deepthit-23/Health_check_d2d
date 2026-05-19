"""Central configuration — thresholds, model IDs, scoring weights."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class HealthWeights:
    """Scoring weights must sum to 1.0."""
    cyclomatic: float = 0.30
    coupling:   float = 0.25
    bus_factor: float = 0.25
    nesting:    float = 0.10
    clustering: float = 0.10

    def __post_init__(self) -> None:
        total = sum([self.cyclomatic, self.coupling, self.bus_factor,
                     self.nesting, self.clustering])
        assert abs(total - 1.0) < 1e-6, f"Weights must sum to 1.0, got {total}"


@dataclass
class Thresholds:
    # Metric penalty clamp points (above = max penalty, 0 = no penalty)
    cyclomatic_good:  float = 5.0
    cyclomatic_bad:   float = 20.0
    coupling_good:    float = 0.05   # avg_degree / node_count
    coupling_bad:     float = 0.30
    nesting_good:     float = 2.0
    nesting_bad:      float = 6.0
    bus_factor_good:  int   = 3      # ≥3 authors own 50% = healthy
    bus_factor_bad:   int   = 1      # single author = critical
    clustering_good:  float = 0.5    # high clustering = modular
    clustering_bad:   float = 0.1

    # Drift detection — composite health score drop that fires LLM
    composite_drop_pct: float = 20.0

    # Per-metric spikes that get included in alert metadata
    cyclomatic_spike_pct: float = 40.0
    coupling_spike_pct:   float = 35.0
    bus_factor_drop_abs:  int   = 1    # absolute drop in bus factor


@dataclass
class LLMConfig:
    model:          str   = "claude-haiku-4-5-20251001"
    max_tokens:     int   = 512
    temperature:    float = 0.2
    api_key_env:    str   = "ANTHROPIC_API_KEY"

    @property
    def api_key(self) -> str | None:
        return os.getenv(self.api_key_env)


@dataclass
class Config:
    db_path:       Path         = Path(".repo_health/health.db")
    weights:       HealthWeights = field(default_factory=HealthWeights)
    thresholds:    Thresholds    = field(default_factory=Thresholds)
    llm:           LLMConfig     = field(default_factory=LLMConfig)
    max_commits:   int | None    = None   # None = all commits
    blame_timeout: int           = 30     # seconds per git blame call
    parser_timeout: int          = 10     # seconds per file parse

    # Languages auto-detected by file extension
    LANGUAGE_MAP: dict[str, str] = field(default_factory=lambda: {
        ".py":   "python",
        ".ts":   "typescript",
        ".tsx":  "typescript",
        ".js":   "javascript",
        ".jsx":  "javascript",
        ".mjs":  "javascript",
        ".java": "java",
    })

    def language_for(self, path: str) -> str | None:
        suffix = Path(path).suffix.lower()
        return self.LANGUAGE_MAP.get(suffix)


_default: Config | None = None


def get_config() -> Config:
    global _default
    if _default is None:
        _default = Config()
    return _default


def set_config(cfg: Config) -> None:
    global _default
    _default = cfg
