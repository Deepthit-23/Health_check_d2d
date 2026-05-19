"""LLM alert narrative panel."""

from __future__ import annotations

import json
import sqlite3

from rich.panel import Panel
from rich.table import Table
from rich.text import Text


_RISK_COLOR = {
    "low":      "green",
    "medium":   "yellow",
    "high":     "orange3",
    "critical": "red",
}


def build_alerts_table(conn: sqlite3.Connection, limit: int = 20) -> Table:
    rows = conn.execute(
        """SELECT ha.id, ha.commit_sha, ha.alert_type, ha.previous_score,
                  ha.current_score, ha.pct_change, ha.llm_risk_level,
                  ha.llm_root_cause, ha.llm_recommendation,
                  ha.llm_affected_modules, ha.created_at,
                  c.author_name, c.message
           FROM health_alerts ha
           JOIN commits c ON c.sha = ha.commit_sha
           ORDER BY ha.created_at DESC
           LIMIT ?""",
        (limit,),
    ).fetchall()

    table = Table(
        title="[bold red]Health Alerts & AI Insights[/bold red]",
        show_lines=True,
        expand=True,
    )
    table.add_column("SHA",      width=9,  style="dim cyan")
    table.add_column("Type",     width=18)
    table.add_column("Score Δ",  width=16, justify="right")
    table.add_column("Risk",     width=9,  justify="center")
    table.add_column("Root Cause / Pending", overflow="fold")
    table.add_column("Action",   width=30, overflow="fold")

    for r in rows:
        alert_type = r["alert_type"].replace("_", " ").title()
        score_str = f"{r['previous_score']:.1f} → {r['current_score']:.1f} ({r['pct_change']:+.1f}%)"

        risk_level = r["llm_risk_level"] or "pending"
        risk_color = _RISK_COLOR.get(risk_level, "white")
        risk_cell  = Text(risk_level.upper(), style=f"bold {risk_color}")

        root_cause = r["llm_root_cause"] or "[dim italic]LLM analysis pending…[/dim italic]"
        action     = r["llm_recommendation"] or "—"

        table.add_row(
            r["commit_sha"][:8],
            alert_type,
            score_str,
            risk_cell,
            root_cause,
            action,
        )

    return table


def build_alert_detail_panel(conn: sqlite3.Connection, alert_id: int) -> Panel:
    r = conn.execute(
        """SELECT ha.*, c.author_name, c.author_email, c.message, c.authored_at
           FROM health_alerts ha JOIN commits c ON c.sha = ha.commit_sha
           WHERE ha.id = ?""",
        (alert_id,),
    ).fetchone()

    if not r:
        return Panel("[red]Alert not found[/red]")

    modules = []
    if r["llm_affected_modules"]:
        try:
            modules = json.loads(r["llm_affected_modules"])
        except Exception:
            pass

    risk    = r["llm_risk_level"] or "pending"
    color   = _RISK_COLOR.get(risk, "white")
    content = (
        f"[bold]Commit:[/bold] {r['commit_sha'][:12]}\n"
        f"[bold]Author:[/bold] {r['author_name']} — {r['authored_at'][:10]}\n"
        f"[bold]Message:[/bold] {r['message'][:100]}\n\n"
        f"[bold]Alert type:[/bold] {r['alert_type']}\n"
        f"[bold]Score:[/bold] {r['previous_score']:.1f} → {r['current_score']:.1f} ({r['pct_change']:+.1f}%)\n"
        f"[bold]Risk level:[/bold] [{color}]{risk.upper()}[/{color}]\n\n"
        f"[bold cyan]Root Cause:[/bold cyan]\n{r['llm_root_cause'] or 'Pending LLM analysis'}\n\n"
        f"[bold cyan]Affected Modules:[/bold cyan] {', '.join(modules) or '—'}\n\n"
        f"[bold cyan]Recommended Action:[/bold cyan]\n{r['llm_recommendation'] or '—'}\n\n"
        f"[dim]Tokens used: {r['llm_tokens_used'] or 0} | Model: {r['llm_model'] or '—'}[/dim]"
    )
    return Panel(content, title=f"[bold]Alert #{alert_id} Detail[/bold]", border_style=color)
