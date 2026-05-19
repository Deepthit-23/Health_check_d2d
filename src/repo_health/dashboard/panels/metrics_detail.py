"""Per-commit metric breakdown panel."""

from __future__ import annotations

import sqlite3

from rich.columns import Columns
from rich.panel import Panel
from rich.table import Table
from rich.text import Text


def build_metrics_panel(conn: sqlite3.Connection, commit_sha: str) -> Panel:
    m = conn.execute(
        "SELECT * FROM commit_metrics WHERE commit_sha = ?", (commit_sha,)
    ).fetchone()
    c = conn.execute(
        "SELECT * FROM commits WHERE sha = ?", (commit_sha,)
    ).fetchone()

    if not m or not c:
        return Panel("[dim]No data for this commit.[/dim]")

    score = m["health_score"]
    score_color = "green" if score >= 75 else "yellow" if score >= 50 else "red"

    # Left: volume metrics
    vol = Table(show_header=False, box=None, padding=(0, 1))
    vol.add_column("Metric", style="bold")
    vol.add_column("Value",  justify="right")
    vol.add_row("Total LOC",       f"{m['total_loc']:,}")
    vol.add_row("Files",           str(m["total_files"]))
    vol.add_row("Functions",       str(m["total_functions"]))
    vol.add_row("Classes",         str(m["total_classes"]))
    vol.add_row("Nodes (graph)",   str(int(m["node_count"])))
    vol.add_row("Edges (graph)",   str(int(m["edge_count"])))

    # Right: quality metrics
    qual = Table(show_header=False, box=None, padding=(0, 1))
    qual.add_column("Metric", style="bold")
    qual.add_column("Value",  justify="right")
    qual.add_row("Avg Cyclomatic",    f"{m['avg_cyclomatic']:.3f}")
    qual.add_row("Max Cyclomatic",    f"{m['max_cyclomatic']:.1f}")
    qual.add_row("P90 Cyclomatic",    f"{m['p90_cyclomatic']:.2f}")
    qual.add_row("Avg Nesting",       f"{m['avg_nesting_depth']:.2f}")
    qual.add_row("Coupling",          f"{m['module_coupling']:.5f}")
    qual.add_row("Avg Clustering",    f"{m['avg_clustering']:.4f}")
    qual.add_row("Max Centrality",    f"{m['max_degree_centrality']:.4f}")
    qual.add_row("Bus Factor",        str(int(m["bus_factor"])))
    qual.add_row("Max Author %",      f"{m['max_single_author_pct']:.1f}%")

    header = (
        f"[bold]SHA:[/bold] {commit_sha[:12]}  "
        f"[bold]Author:[/bold] {c['author_name']}  "
        f"[bold]Date:[/bold] {c['authored_at'][:10]}\n"
        f"[bold]Message:[/bold] {c['message'][:80]}\n\n"
        f"[bold {score_color}]Health Score: {score:.1f}/100[/bold {score_color}]"
    )

    content = Text.from_markup(header)
    # Rich Columns doesn't compose directly into Panel text; use a nested layout
    return Panel(
        Columns([vol, qual], equal=True, expand=True),
        title=f"[bold]Metrics — {commit_sha[:8]}  [{score_color}]{score:.1f}[/{score_color}][/bold]",
        subtitle=f"[dim]{c['author_name']} · {c['authored_at'][:10]}[/dim]",
    )


def build_top_complex_functions(conn: sqlite3.Connection, commit_sha: str,
                                  limit: int = 15) -> Table:
    rows = conn.execute(
        """SELECT n.qualified_name, n.node_type, ns.cyclomatic_complexity,
                  ns.nesting_depth, ns.loc, ns.param_count,
                  f.repo_path
           FROM node_snapshots ns
           JOIN nodes n ON n.id = ns.node_id
           JOIN files f ON f.id = n.file_id
           WHERE ns.commit_sha = ? AND ns.is_present = 1
             AND n.node_type IN ('function','method','route')
           ORDER BY ns.cyclomatic_complexity DESC, ns.nesting_depth DESC
           LIMIT ?""",
        (commit_sha, limit),
    ).fetchall()

    table = Table(title="Top Complex Functions", show_lines=True, expand=True)
    table.add_column("Qualified Name", overflow="fold")
    table.add_column("CC",    width=6, justify="right")
    table.add_column("Nest.", width=6, justify="right")
    table.add_column("LOC",   width=6, justify="right")
    table.add_column("Params",width=7, justify="right")
    table.add_column("File",  overflow="fold")

    for r in rows:
        cc = r["cyclomatic_complexity"]
        cc_color = "red" if cc > 15 else "yellow" if cc > 7 else "green"
        table.add_row(
            r["qualified_name"],
            f"[{cc_color}]{cc:.1f}[/{cc_color}]",
            str(r["nesting_depth"]),
            str(r["loc"]),
            str(r["param_count"]),
            r["repo_path"],
        )
    return table
