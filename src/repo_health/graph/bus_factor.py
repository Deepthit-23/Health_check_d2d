"""
Bus Factor calculator.

For each commit, uses the authorship table (populated from git blame)
to calculate the minimum number of authors that collectively own ≥50%
of the lines of code in the repo. Lower = higher single-point-of-failure risk.
"""

from __future__ import annotations

import sqlite3


def compute_bus_factor(conn: sqlite3.Connection, commit_sha: str) -> dict[str, float]:
    """
    Returns:
        bus_factor            — int: min authors for 50% LOC ownership
        max_single_author_pct — float: highest ownership percentage by one author
    """
    rows = conn.execute(
        """SELECT author_email, SUM(lines_owned) as total_lines
           FROM authorship
           WHERE commit_sha = ?
           GROUP BY author_email
           ORDER BY total_lines DESC""",
        (commit_sha,),
    ).fetchall()

    if not rows:
        return {"bus_factor": 1, "max_single_author_pct": 100.0}

    total = sum(r["total_lines"] for r in rows)
    if total == 0:
        return {"bus_factor": 1, "max_single_author_pct": 100.0}

    cumulative = 0
    bus_factor = 0
    for i, r in enumerate(rows):
        cumulative += r["total_lines"]
        bus_factor = i + 1
        if cumulative / total >= 0.50:
            break

    max_pct = (rows[0]["total_lines"] / total * 100.0) if rows else 100.0
    return {
        "bus_factor": float(bus_factor),
        "max_single_author_pct": round(max_pct, 2),
    }


def store_blame_entries(
    conn: sqlite3.Connection,
    file_id: int,
    commit_sha: str,
    blame_entries,  # list[BlameEntry]
) -> None:
    """Persist blame data from git_reader.get_blame()."""
    if not blame_entries:
        return

    total = sum(e.line_count for e in blame_entries)
    for entry in blame_entries:
        pct = (entry.line_count / total * 100.0) if total else 0.0
        conn.execute(
            """INSERT OR REPLACE INTO authorship
               (file_id, commit_sha, author_email, lines_owned, pct_owned)
               VALUES (?,?,?,?,?)""",
            (file_id, commit_sha, entry.author_email, entry.line_count, pct),
        )
