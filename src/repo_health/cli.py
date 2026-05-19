"""
repo-health CLI entry point.

Commands:
  analyze   — Ingest a local git repo and populate the knowledge graph.
  dashboard — Launch the Rich TUI for an already-analyzed repo.
  advisor   — Run LLM root-cause analysis on pending alerts.
  stats     — Print a quick summary to stdout.
  reset     — Drop and recreate the database (destructive).
"""

from __future__ import annotations

import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeElapsedColumn

app = typer.Typer(
    name="repo-health",
    help="[cyan]Repo Health Intelligence[/cyan] — code graph analysis across 500+ commits.",
    add_completion=False,
)
console = Console()


def _load_config(
    db: Path,
    max_commits: int | None,
    api_key: str | None,
    drop_pct: float,
) -> "Config":
    from .config import Config, HealthWeights, Thresholds, LLMConfig, set_config
    import os

    if api_key:
        os.environ["ANTHROPIC_API_KEY"] = api_key

    cfg = Config(
        db_path=db,
        max_commits=max_commits if max_commits and max_commits > 0 else None,
    )
    cfg.thresholds.composite_drop_pct = drop_pct
    set_config(cfg)
    return cfg


@app.command()
def analyze(
    repo: Path = typer.Argument(Path("."), help="Path to the git repository."),
    db: Path = typer.Option(Path(".repo_health/health.db"), "--db", help="SQLite DB path."),
    max_commits: int = typer.Option(0, "--max-commits", "-n",
                                     help="Limit commits processed (0 = all)."),
    branch: str = typer.Option("HEAD", "--branch", "-b", help="Branch to analyze."),
    api_key: str = typer.Option(None, "--api-key", envvar="ANTHROPIC_API_KEY",
                                 help="Anthropic API key for LLM insights."),
    drop_pct: float = typer.Option(20.0, "--drop-threshold",
                                    help="Composite health drop % to trigger LLM alert."),
    run_llm: bool = typer.Option(True, "--llm/--no-llm",
                                  help="Run LLM advisor after ingestion."),
) -> None:
    """Ingest a git repository and build the health knowledge graph."""
    from .config import set_config
    from .db.connection import init_db
    from .ingestion.manager import run_ingestion, IngestionProgress

    repo = repo.resolve()
    if not (repo / ".git").exists():
        console.print(f"[red]Error: {repo} is not a git repository.[/red]")
        raise typer.Exit(1)

    cfg = _load_config(db, max_commits or None, api_key, drop_pct)
    conn = init_db(cfg.db_path)

    console.rule(f"[bold cyan]Repo Health Intelligence — Analyzing {repo.name}[/bold cyan]")

    with Progress(
        SpinnerColumn(),
        BarColumn(),
        TextColumn("[progress.description]{task.description}"),
        TextColumn("[cyan]{task.fields[sha]}[/cyan]"),
        TimeElapsedColumn(),
        console=console,
        transient=False,
    ) as progress:
        task = progress.add_task("Ingesting commits…", total=None, sha="")

        def on_progress(p: IngestionProgress) -> None:
            progress.update(
                task,
                total=p.total,
                completed=p.current,
                description=f"[{p.current}/{p.total}] alerts={p.alerts_fired}",
                sha=p.commit_sha[:8],
            )
            if p.errors:
                console.print(f"[yellow]  ⚠ {p.errors[-1]}[/yellow]")

        summary = run_ingestion(conn, str(repo), cfg, progress_cb=on_progress, branch=branch)

    console.rule()
    console.print(f"[green]✓[/green] Commits processed : [bold]{summary['commits_processed']}[/bold]")
    console.print(f"[dim]  Commits skipped  : {summary['commits_skipped']} (already done)[/dim]")
    console.print(f"[yellow]⚡[/yellow] Health alerts    : [bold]{summary['alerts_fired']}[/bold]")
    if summary["errors"]:
        console.print(f"[red]✗ Errors          : {len(summary['errors'])}[/red]")
        for e in summary["errors"][:5]:
            console.print(f"   [dim]{e}[/dim]")

    if run_llm and summary["alerts_fired"] > 0:
        _run_llm_advisor(conn, cfg)

    conn.close()


@app.command()
def dashboard(
    db: Path = typer.Option(Path(".repo_health/health.db"), "--db"),
    repo: Path = typer.Argument(Path("."), help="Repo path (display only)."),
) -> None:
    """Launch the Rich TUI dashboard for an analyzed repository."""
    from .db.connection import init_db
    from .dashboard.app import render_dashboard

    db = db.resolve()
    if not db.exists():
        console.print(f"[red]Database not found: {db}[/red]")
        console.print("[dim]Run 'repo-health analyze <repo>' first.[/dim]")
        raise typer.Exit(1)

    conn = init_db(db)
    try:
        render_dashboard(conn, str(repo.resolve()))
    finally:
        conn.close()


@app.command()
def advisor(
    db: Path = typer.Option(Path(".repo_health/health.db"), "--db"),
    api_key: str = typer.Option(None, "--api-key", envvar="ANTHROPIC_API_KEY"),
    max_alerts: int = typer.Option(10, "--max", help="Max alerts to process per run."),
) -> None:
    """Run LLM root-cause analysis on pending alerts."""
    from .db.connection import init_db
    from .analysis.llm_advisor import process_pending_alerts
    from .config import Config, set_config
    import os

    if api_key:
        os.environ["ANTHROPIC_API_KEY"] = api_key

    cfg = Config(db_path=db)
    set_config(cfg)

    if not cfg.llm.api_key:
        console.print("[red]No API key. Set ANTHROPIC_API_KEY or use --api-key.[/red]")
        raise typer.Exit(1)

    conn = init_db(cfg.db_path)
    console.print(f"[cyan]Running LLM advisor on up to {max_alerts} pending alerts…[/cyan]")
    processed = process_pending_alerts(conn, cfg, max_per_run=max_alerts)
    console.print(f"[green]✓ Processed {processed} alerts.[/green]")
    conn.close()


@app.command()
def stats(
    db: Path = typer.Option(Path(".repo_health/health.db"), "--db"),
) -> None:
    """Print a quick health summary to stdout."""
    from .db.connection import init_db
    from rich.table import Table

    if not db.exists():
        console.print(f"[red]Database not found: {db}[/red]")
        raise typer.Exit(1)

    conn = init_db(db)

    summary = conn.execute("""
        SELECT
          COUNT(DISTINCT c.sha)              as total_commits,
          COUNT(DISTINCT f.id)               as total_files,
          COUNT(DISTINCT n.id)               as total_nodes,
          COUNT(DISTINCT e.id)               as total_edges,
          (SELECT COUNT(*) FROM health_alerts) as total_alerts,
          (SELECT health_score FROM commit_metrics
           ORDER BY rowid DESC LIMIT 1)      as latest_score,
          (SELECT AVG(health_score) FROM commit_metrics) as avg_score,
          (SELECT MIN(health_score) FROM commit_metrics) as min_score
        FROM commits c
        LEFT JOIN files f ON 1=1
        LEFT JOIN nodes n ON 1=1
        LEFT JOIN edges e ON 1=1
    """).fetchone()

    t = Table(title="[bold]Repo Health Summary[/bold]", box=None, show_header=False)
    t.add_column("Metric", style="bold cyan")
    t.add_column("Value",  justify="right", style="bold")

    t.add_row("Commits analyzed",  str(summary["total_commits"]))
    t.add_row("Files tracked",     str(summary["total_files"]))
    t.add_row("Graph nodes",       str(summary["total_nodes"]))
    t.add_row("Graph edges",       str(summary["total_edges"]))
    t.add_row("Health alerts",     str(summary["total_alerts"]))
    score = summary["latest_score"] or 0.0
    color = "green" if score >= 75 else "yellow" if score >= 50 else "red"
    t.add_row("Latest health score", f"[{color}]{score:.1f}[/{color}]")
    t.add_row("Avg health score",   f"{(summary['avg_score'] or 0):.1f}")
    t.add_row("Min health score",   f"[red]{(summary['min_score'] or 0):.1f}[/red]")

    console.print(t)
    conn.close()


@app.command()
def reset(
    db: Path = typer.Option(Path(".repo_health/health.db"), "--db"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt."),
) -> None:
    """Drop and recreate the database (DESTRUCTIVE)."""
    if not yes:
        typer.confirm(f"Delete and recreate {db}? This cannot be undone.", abort=True)
    db = Path(db)
    if db.exists():
        db.unlink()
        console.print(f"[red]Deleted {db}[/red]")
    from .db.connection import init_db
    init_db(db)
    console.print(f"[green]✓ Fresh database created at {db}[/green]")


def _run_llm_advisor(conn, cfg) -> None:
    from .analysis.llm_advisor import process_pending_alerts
    if not cfg.llm.api_key:
        console.print("[dim]  (No API key — skipping LLM advisor. Set ANTHROPIC_API_KEY to enable.)[/dim]")
        return
    console.print("[cyan]Running LLM root-cause analysis on alerts…[/cyan]")
    n = process_pending_alerts(conn, cfg, max_per_run=20)
    console.print(f"[green]  ✓ {n} alerts annotated with AI insights.[/green]")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
