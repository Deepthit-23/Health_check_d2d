-- Repo Health Intelligence — Time-Aware Knowledge Graph Schema
-- All tables use commit_sha as the temporal anchor. Nodes/edges are never
-- deleted; instead their last_seen_sha is updated and is_present toggled in
-- the snapshot table, enabling full time-travel queries.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ─── 1. commits ────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS commits (
    sha             TEXT PRIMARY KEY,
    parent_sha      TEXT,                  -- NULL for initial commit
    author_name     TEXT NOT NULL,
    author_email    TEXT NOT NULL,
    authored_at     TEXT NOT NULL,         -- ISO-8601
    message         TEXT NOT NULL,
    files_changed   INTEGER NOT NULL DEFAULT 0,
    insertions      INTEGER NOT NULL DEFAULT 0,
    deletions       INTEGER NOT NULL DEFAULT 0,
    processed_at    TEXT,                  -- NULL until ingestion completes
    FOREIGN KEY (parent_sha) REFERENCES commits(sha) DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX IF NOT EXISTS idx_commits_authored_at ON commits(authored_at);
CREATE INDEX IF NOT EXISTS idx_commits_parent      ON commits(parent_sha);

-- ─── 2. files ──────────────────────────────────────────────────────────────
-- Stable identity table: one row per unique repo-relative path, ever seen.
CREATE TABLE IF NOT EXISTS files (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_path       TEXT NOT NULL UNIQUE,  -- e.g. "src/auth/login.py"
    language        TEXT,                  -- python | typescript | javascript | java | unknown
    first_seen_sha  TEXT NOT NULL,
    last_seen_sha   TEXT NOT NULL,
    FOREIGN KEY (first_seen_sha) REFERENCES commits(sha),
    FOREIGN KEY (last_seen_sha)  REFERENCES commits(sha)
);
CREATE INDEX IF NOT EXISTS idx_files_repo_path ON files(repo_path);
CREATE INDEX IF NOT EXISTS idx_files_language  ON files(language);

-- ─── 3. file_snapshots ─────────────────────────────────────────────────────
-- Per-commit snapshot of each file's surface metrics.
CREATE TABLE IF NOT EXISTS file_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id         INTEGER NOT NULL,
    commit_sha      TEXT    NOT NULL,
    status          TEXT    NOT NULL CHECK(status IN ('added','modified','deleted','renamed')),
    loc             INTEGER NOT NULL DEFAULT 0,   -- non-blank, non-comment lines
    raw_lines       INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (file_id)    REFERENCES files(id),
    FOREIGN KEY (commit_sha) REFERENCES commits(sha),
    UNIQUE (file_id, commit_sha)
);
CREATE INDEX IF NOT EXISTS idx_fsnap_commit ON file_snapshots(commit_sha);
CREATE INDEX IF NOT EXISTS idx_fsnap_file   ON file_snapshots(file_id);

-- ─── 4. nodes ──────────────────────────────────────────────────────────────
-- Stable identity for every code entity (class, function, method, import, route).
-- qualified_name = module::ClassName::method_name (collision-resistant).
CREATE TABLE IF NOT EXISTS nodes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    qualified_name  TEXT    NOT NULL,
    node_type       TEXT    NOT NULL CHECK(node_type IN ('class','function','method','import','route','module')),
    name            TEXT    NOT NULL,
    file_id         INTEGER NOT NULL,
    language        TEXT    NOT NULL,
    first_seen_sha  TEXT    NOT NULL,
    last_seen_sha   TEXT    NOT NULL,
    FOREIGN KEY (file_id)         REFERENCES files(id),
    FOREIGN KEY (first_seen_sha)  REFERENCES commits(sha),
    FOREIGN KEY (last_seen_sha)   REFERENCES commits(sha),
    UNIQUE (qualified_name, file_id)
);
CREATE INDEX IF NOT EXISTS idx_nodes_qualified ON nodes(qualified_name);
CREATE INDEX IF NOT EXISTS idx_nodes_file      ON nodes(file_id);
CREATE INDEX IF NOT EXISTS idx_nodes_type      ON nodes(node_type);

-- ─── 5. node_snapshots ─────────────────────────────────────────────────────
-- Per-commit metrics for each node (time-travel ready).
CREATE TABLE IF NOT EXISTS node_snapshots (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id              INTEGER NOT NULL,
    commit_sha           TEXT    NOT NULL,
    is_present           INTEGER NOT NULL DEFAULT 1,  -- 0 = deleted in this commit
    loc                  INTEGER NOT NULL DEFAULT 0,
    cyclomatic_complexity REAL   NOT NULL DEFAULT 1.0,
    nesting_depth        INTEGER NOT NULL DEFAULT 0,
    param_count          INTEGER NOT NULL DEFAULT 0,
    start_line           INTEGER,
    end_line             INTEGER,
    FOREIGN KEY (node_id)    REFERENCES nodes(id),
    FOREIGN KEY (commit_sha) REFERENCES commits(sha),
    UNIQUE (node_id, commit_sha)
);
CREATE INDEX IF NOT EXISTS idx_nsnap_commit ON node_snapshots(commit_sha);
CREATE INDEX IF NOT EXISTS idx_nsnap_node   ON node_snapshots(node_id);

-- ─── 6. edges ──────────────────────────────────────────────────────────────
-- Directed relationships between nodes (structural graph backbone).
CREATE TABLE IF NOT EXISTS edges (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id       INTEGER NOT NULL,
    target_id       INTEGER NOT NULL,
    edge_type       TEXT    NOT NULL CHECK(edge_type IN ('CALLS','IMPORTS','EXTENDS','IMPLEMENTS','DEFINES','USES')),
    first_seen_sha  TEXT    NOT NULL,
    last_seen_sha   TEXT    NOT NULL,
    FOREIGN KEY (source_id)      REFERENCES nodes(id),
    FOREIGN KEY (target_id)      REFERENCES nodes(id),
    FOREIGN KEY (first_seen_sha) REFERENCES commits(sha),
    FOREIGN KEY (last_seen_sha)  REFERENCES commits(sha),
    UNIQUE (source_id, target_id, edge_type)
);
CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source_id);
CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target_id);
CREATE INDEX IF NOT EXISTS idx_edges_type   ON edges(edge_type);

-- ─── 7. authorship ─────────────────────────────────────────────────────────
-- git-blame derived per-file, per-commit authorship distribution.
CREATE TABLE IF NOT EXISTS authorship (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id         INTEGER NOT NULL,
    commit_sha      TEXT    NOT NULL,
    author_email    TEXT    NOT NULL,
    lines_owned     INTEGER NOT NULL DEFAULT 0,
    pct_owned       REAL    NOT NULL DEFAULT 0.0,
    FOREIGN KEY (file_id)    REFERENCES files(id),
    FOREIGN KEY (commit_sha) REFERENCES commits(sha),
    UNIQUE (file_id, commit_sha, author_email)
);
CREATE INDEX IF NOT EXISTS idx_auth_file   ON authorship(file_id);
CREATE INDEX IF NOT EXISTS idx_auth_commit ON authorship(commit_sha);

-- ─── 8. commit_metrics ─────────────────────────────────────────────────────
-- Aggregate health snapshot per commit (the primary timeline series).
CREATE TABLE IF NOT EXISTS commit_metrics (
    commit_sha              TEXT PRIMARY KEY,
    -- Volume
    total_loc               INTEGER NOT NULL DEFAULT 0,
    total_files             INTEGER NOT NULL DEFAULT 0,
    total_functions         INTEGER NOT NULL DEFAULT 0,
    total_classes           INTEGER NOT NULL DEFAULT 0,
    -- Complexity
    avg_cyclomatic          REAL    NOT NULL DEFAULT 1.0,
    max_cyclomatic          REAL    NOT NULL DEFAULT 1.0,
    p90_cyclomatic          REAL    NOT NULL DEFAULT 1.0,
    avg_nesting_depth       REAL    NOT NULL DEFAULT 0.0,
    max_nesting_depth       INTEGER NOT NULL DEFAULT 0,
    -- Structural / Graph
    module_coupling         REAL    NOT NULL DEFAULT 0.0,  -- avg degree / node_count
    max_degree_centrality   REAL    NOT NULL DEFAULT 0.0,
    avg_clustering          REAL    NOT NULL DEFAULT 0.0,
    edge_count              INTEGER NOT NULL DEFAULT 0,
    node_count              INTEGER NOT NULL DEFAULT 0,
    -- Ownership
    bus_factor              INTEGER NOT NULL DEFAULT 1,    -- min authors for 50% LOC
    max_single_author_pct   REAL    NOT NULL DEFAULT 0.0,
    -- Composite
    health_score            REAL    NOT NULL DEFAULT 100.0, -- 0–100 (higher = healthier)
    FOREIGN KEY (commit_sha) REFERENCES commits(sha)
);

-- ─── 9. health_alerts ──────────────────────────────────────────────────────
-- Drift events that crossed the composite ≥20% threshold. LLM narrative
-- is populated asynchronously; NULL until the advisor runs.
CREATE TABLE IF NOT EXISTS health_alerts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    commit_sha          TEXT    NOT NULL,
    parent_sha          TEXT,
    alert_type          TEXT    NOT NULL CHECK(alert_type IN ('composite_drop','cyclomatic_spike','coupling_spike','bus_factor_drop')),
    previous_score      REAL    NOT NULL,
    current_score       REAL    NOT NULL,
    pct_change          REAL    NOT NULL,
    -- Structured metric deltas (JSON blob, passed verbatim to LLM)
    metric_delta_json   TEXT    NOT NULL DEFAULT '{}',
    -- LLM output (NULL until advisor executes)
    llm_root_cause      TEXT,
    llm_risk_level      TEXT    CHECK(llm_risk_level IN ('low','medium','high','critical') OR llm_risk_level IS NULL),
    llm_affected_modules TEXT,   -- JSON array
    llm_recommendation  TEXT,
    llm_tokens_used     INTEGER,
    llm_model           TEXT,
    created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    FOREIGN KEY (commit_sha) REFERENCES commits(sha),
    FOREIGN KEY (parent_sha) REFERENCES commits(sha)
);
CREATE INDEX IF NOT EXISTS idx_alerts_commit     ON health_alerts(commit_sha);
CREATE INDEX IF NOT EXISTS idx_alerts_type       ON health_alerts(alert_type);
CREATE INDEX IF NOT EXISTS idx_alerts_created_at ON health_alerts(created_at);
