"""
Structural / architectural drift metrics using NetworkX.

All metrics are computed over the live knowledge graph at a given commit SHA.
Functions return plain floats — no side effects, fully testable.
"""

from __future__ import annotations

import sqlite3


def _load_graph(conn: sqlite3.Connection, commit_sha: str):
    """Build a NetworkX DiGraph from the snapshot at commit_sha."""
    try:
        import networkx as nx
    except ImportError:
        raise RuntimeError("networkx is required: pip install networkx")

    G = nx.DiGraph()

    # Nodes present at this commit
    rows = conn.execute(
        """SELECT n.id, n.qualified_name, n.node_type
           FROM nodes n
           JOIN node_snapshots ns ON ns.node_id = n.id
           WHERE ns.commit_sha = ? AND ns.is_present = 1""",
        (commit_sha,),
    ).fetchall()
    for r in rows:
        G.add_node(r["id"], qname=r["qualified_name"], ntype=r["node_type"])

    # Edges alive at this commit (last_seen_sha >= commit_sha via SHA chain is complex;
    # instead we use: edge was added at or before commit_sha AND not yet deleted.
    # Since we only track last_seen_sha as a rolling update, an edge is 'alive'
    # if both its endpoints exist at this commit.)
    if G.number_of_nodes() == 0:
        return G

    node_ids = set(G.nodes())
    edge_rows = conn.execute(
        "SELECT source_id, target_id FROM edges WHERE source_id IN ({ids}) OR target_id IN ({ids})".format(
            ids=",".join("?" * len(node_ids))
        ),
        list(node_ids) + list(node_ids),
    ).fetchall()
    for r in edge_rows:
        if r["source_id"] in node_ids and r["target_id"] in node_ids:
            G.add_edge(r["source_id"], r["target_id"])

    return G


def compute_structural_metrics(
    conn: sqlite3.Connection, commit_sha: str
) -> dict[str, float]:
    """
    Returns:
        module_coupling       — avg_degree / node_count  (0..1, lower = better)
        max_degree_centrality — most connected node's centrality
        avg_clustering        — average clustering coefficient (higher = modular)
        edge_count            — total edge count
        node_count            — total node count
    """
    try:
        import networkx as nx
    except ImportError:
        return _zero_metrics()

    G = _load_graph(conn, commit_sha)
    n = G.number_of_nodes()
    e = G.number_of_edges()

    if n == 0:
        return _zero_metrics()

    # Coupling: average degree normalised by node count
    avg_degree = (sum(d for _, d in G.degree()) / n) if n > 0 else 0.0
    coupling = avg_degree / n if n > 1 else 0.0

    # Degree centrality (max value = most "hub-like" node)
    centrality = nx.degree_centrality(G)
    max_centrality = max(centrality.values()) if centrality else 0.0

    # Clustering coefficient on undirected projection
    UG = G.to_undirected()
    try:
        avg_clust = nx.average_clustering(UG)
    except Exception:
        avg_clust = 0.0

    return {
        "module_coupling":       round(coupling, 6),
        "max_degree_centrality": round(max_centrality, 6),
        "avg_clustering":        round(avg_clust, 6),
        "edge_count":            float(e),
        "node_count":            float(n),
    }


def _zero_metrics() -> dict[str, float]:
    return {
        "module_coupling":       0.0,
        "max_degree_centrality": 0.0,
        "avg_clustering":        0.0,
        "edge_count":            0.0,
        "node_count":            0.0,
    }
