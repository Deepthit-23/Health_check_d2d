"""Commit health timeline panel — sparkline + table."""

from __future__ import annotations

import sqlite3

from rich.table import Table
from rich.text import Text


SPARKLINE_CHARS = "▁▂▃▄▅▆▇█"


def _score_to_spark(score: float) -> str:
    idx = min(7, int(score / 100 * 8))
    char = SPARKLINE_CHARS[idx]
    if score >= 75:
        return f"[green]{char}[/]"
    if score >= 50:
        return f"[yellow]{char}[/]"
    return f"[red]{char}[/]"


def _score_color(score: float) -> str:
    if score >= 75:
        return "green"
    if score >= 50:
        return "yellow"
    return "red"


def build_timeline_table(conn: sqlite3.Connection, limit: int = 30) -> Table:
    rows = conn.execute(
        """SELECT c.sha, c.author_name, c.authored_at, c.message,
                  m.health_score, m.avg_cyclomatic, m.module_coupling,
                  m.bus_factor, m.total_loc,
                  (SELECT COUNT(*) FROM health_alerts ha WHERE ha.commit_sha = c.sha) as alert_count
           FROM commits c
           JOIN commit_metrics m ON m.commit_sha = c.sha
           ORDER BY c.authored_at DESC
           LIMIT ?""",
        (limit,),
    ).fetchall()

    table = Table(
        title=f"[bold cyan]Commit Health Timeline[/bold cyan] (last {limit})",
        show_lines=True,
        expand=True,
    )
    table.add_column("SHA",       style="dim cyan",  width=9)
    table.add_column("Spark",     width=5,           justify="center")
    table.add_column("Score",     width=7,           justify="right")
    table.add_column("CC avg",    width=7,           justify="right")
    table.add_column("Coupling",  width=9,           justify="right")
    table.add_column("Bus F.",    width=6,           justify="right")
    table.add_column("LOC",       width=7,           justify="right")
    table.add_column("Alerts",    width=7,           justify="center")
    table.add_column("Author",    width=14)
    table.add_column("Message",   overflow="fold")

    for r in rows:
        score = r["health_score"] or 0.0
        color = _score_color(score)
        alert_cell = (
            Text(str(r["alert_count"]), style="bold red")
            if r["alert_count"] > 0
            else Text("—", style="dim")
        )
        table.add_row(
            r["sha"][:8],
            Text(_score_to_spark(score).replace("[green]", "").replace("[/]", "")
                 .replace("[yellow]", "").replace("[red]", ""), style=color),
            f"[{color}]{score:.1f}[/{color}]",
            f"{r['avg_cyclomatic']:.2f}",
            f"{r['module_coupling']:.4f}",
            str(int(r["bus_factor"])),
            f"{r['total_loc']:,}",
            alert_cell,
            (r["author_name"] or "")[:14],
            (r["message"] or "")[:60],
        )

    return table


def build_sparkline(conn: sqlite3.Connection, limit: int = 80) -> str:
    rows = conn.execute(
        """SELECT m.health_score
           FROM commit_metrics m
           JOIN commits c ON c.sha = m.commit_sha
           ORDER BY c.authored_at ASC
           LIMIT ?""",
        (limit,),
    ).fetchall()
    return "".join(_score_to_spark(r["health_score"] or 0.0) for r in rows)
