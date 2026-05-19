"""
Repo Health Intelligence — Rich CLI dashboard.

Renders three views selectable via keyboard:
  [1] Timeline   — health score history across all commits
  [2] Commit     — drill into a single commit's metrics
  [3] Alerts     — LLM narrative insights on health drops

Navigation:
  ↑/↓ or j/k  — scroll commit list
  1/2/3        — switch view
  q            — quit
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from rich import box
from rich.align import Align
from rich.columns import Columns
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .panels.timeline import build_timeline_table, build_sparkline
from .panels.metrics_detail import build_metrics_panel, build_top_complex_functions
from .panels.alerts_panel import build_alerts_table


console = Console()


def _header(repo_path: str, total_commits: int, total_alerts: int) -> Panel:
    title = Text.assemble(
        ("⬡ Repo Health Intelligence", "bold cyan"),
        ("  ·  ", "dim"),
        (repo_path, "italic"),
        ("  ·  ", "dim"),
        (f"{total_commits} commits  ", "bold white"),
        (f"{total_alerts} alerts", "bold red" if total_alerts else "dim"),
    )
    return Panel(title, style="on grey15", height=3)


def _footer(view: str, selected_sha: str) -> Panel:
    keys = Text.assemble(
        ("[1] Timeline  ", "bold cyan"),
        ("[2] Commit Detail  ", "bold cyan"),
        ("[3] Alerts  ", "bold cyan"),
        ("  │  ", "dim"),
        ("[↑/↓] Select commit  ", "dim"),
        ("[q] Quit", "dim"),
    )
    sha_info = Text(f"Selected: {selected_sha[:12]}", style="dim")
    return Panel(
        Columns([keys, Align(sha_info, align="right")], expand=True),
        style="on grey15", height=3,
    )


def _get_commit_list(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT c.sha, c.author_name, c.authored_at, c.message,
                  m.health_score
           FROM commits c
           LEFT JOIN commit_metrics m ON m.commit_sha = c.sha
           ORDER BY c.authored_at DESC""",
    ).fetchall()


def render_dashboard(conn: sqlite3.Connection, repo_path: str) -> None:
    """
    Main interactive dashboard. Uses Rich Live with keyboard polling.
    Falls back to static print if terminal doesn't support live rendering.
    """
    commit_list = _get_commit_list(conn)
    if not commit_list:
        console.print("[red]No processed commits found. Run 'analyze' first.[/red]")
        return

    total_alerts = conn.execute("SELECT COUNT(*) FROM health_alerts").fetchone()[0]
    total_commits = len(commit_list)

    # Non-interactive fallback if stdin isn't a tty
    import sys
    if not sys.stdin.isatty():
        _static_render(conn, repo_path, commit_list, total_commits, total_alerts)
        return

    _interactive_render(conn, repo_path, commit_list, total_commits, total_alerts)


def _static_render(conn, repo_path, commit_list, total_commits, total_alerts) -> None:
    """Render static views for CI / piped output."""
    console.rule("[bold cyan]Repo Health Intelligence[/bold cyan]")
    console.print(f"[bold]Repository:[/bold] {repo_path}")
    console.print(f"[bold]Commits analyzed:[/bold] {total_commits}")
    console.print(f"[bold]Health alerts:[/bold] {total_alerts}\n")

    spark = build_sparkline(conn, limit=80)
    console.print(Panel(spark, title="Health Score Timeline (oldest → newest)"))
    console.print(build_timeline_table(conn, limit=25))
    console.print(build_alerts_table(conn, limit=10))

    if commit_list:
        latest_sha = commit_list[0]["sha"]
        console.print(build_metrics_panel(conn, latest_sha))
        console.print(build_top_complex_functions(conn, latest_sha, limit=10))


def _interactive_render(conn, repo_path, commit_list, total_commits, total_alerts) -> None:
    """Keyboard-driven interactive mode."""
    try:
        import readchar
        _has_readchar = True
    except ImportError:
        _has_readchar = False

    selected_idx = 0
    current_view = "timeline"  # timeline | commit | alerts

    def _build_layout() -> Layout:
        sha = commit_list[selected_idx]["sha"]
        layout = Layout()
        layout.split_column(
            Layout(name="header",  size=3),
            Layout(name="body"),
            Layout(name="footer",  size=3),
        )
        layout["header"].update(_header(repo_path, total_commits, total_alerts))
        layout["footer"].update(_footer(current_view, sha))

        if current_view == "timeline":
            spark = build_sparkline(conn)
            body = Layout()
            body.split_column(
                Layout(Panel(spark, title="Health Sparkline (oldest → newest)"), size=5),
                Layout(build_timeline_table(conn, limit=40)),
            )
            layout["body"].update(body)

        elif current_view == "commit":
            body = Layout()
            body.split_row(
                Layout(build_metrics_panel(conn, sha),             ratio=1),
                Layout(build_top_complex_functions(conn, sha, 20), ratio=1),
            )
            layout["body"].update(body)

        elif current_view == "alerts":
            layout["body"].update(build_alerts_table(conn, limit=30))

        return layout

    if not _has_readchar:
        # Render once and exit
        console.print(_build_layout())
        console.print("\n[dim]Install 'readchar' for keyboard navigation: pip install readchar[/dim]")
        return

    with Live(_build_layout(), console=console, screen=True, refresh_per_second=4) as live:
        while True:
            try:
                key = readchar.readkey()
            except KeyboardInterrupt:
                break

            if key in ("q", "Q"):
                break
            elif key == "1":
                current_view = "timeline"
            elif key == "2":
                current_view = "commit"
            elif key == "3":
                current_view = "alerts"
            elif key in (readchar.key.UP, "k") and selected_idx > 0:
                selected_idx -= 1
            elif key in (readchar.key.DOWN, "j") and selected_idx < len(commit_list) - 1:
                selected_idx += 1

            # Refresh commit list and alerts periodically
            commit_list[:] = _get_commit_list(conn)
            live.update(_build_layout())
