"""
Git subprocess wrappers.

All functions operate on a repo_path and return plain Python structures.
No GitPython dependency — subprocess is faster for bulk operations.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CommitInfo:
    sha: str
    parent_sha: str | None
    author_name: str
    author_email: str
    authored_at: str   # ISO-8601
    message: str


@dataclass
class DiffEntry:
    status: str        # A/M/D/R
    old_path: str | None
    new_path: str


@dataclass
class BlameEntry:
    commit_sha: str
    author_email: str
    line_count: int


# ─── helpers ─────────────────────────────────────────────────────────────────

def _run(args: list[str], cwd: str, timeout: int = 60) -> str:
    result = subprocess.run(
        args, cwd=cwd, capture_output=True, text=True,
        timeout=timeout, errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"git error: {result.stderr.strip()}")
    return result.stdout


def _run_safe(args: list[str], cwd: str, timeout: int = 60) -> str:
    """Like _run but returns '' on any error."""
    try:
        return _run(args, cwd, timeout=timeout)
    except Exception:
        return ""


# ─── public API ──────────────────────────────────────────────────────────────

def get_commit_history(
    repo_path: str | Path,
    max_commits: int | None = None,
    branch: str = "HEAD",
) -> list[CommitInfo]:
    """
    Return commits in topological order (oldest first) so incremental
    processing can walk forward in time.
    """
    cwd = str(repo_path)
    sep = "\x00"
    fmt = f"%H{sep}%P{sep}%an{sep}%ae{sep}%aI{sep}%s"
    args = ["git", "log", "--reverse", f"--format={fmt}", branch]
    if max_commits:
        args += [f"-n", str(max_commits)]

    raw = _run(args, cwd)
    commits: list[CommitInfo] = []
    for line in raw.splitlines():
        parts = line.split(sep)
        if len(parts) < 6:
            continue
        sha, parents_raw, author_name, author_email, authored_at, *msg_parts = parts
        parent_shas = parents_raw.split()
        parent_sha = parent_shas[0] if parent_shas else None
        commits.append(CommitInfo(
            sha=sha.strip(),
            parent_sha=parent_sha,
            author_name=author_name,
            author_email=author_email,
            authored_at=authored_at,
            message=" ".join(msg_parts),
        ))
    return commits


def get_diff_files(
    repo_path: str | Path,
    commit_sha: str,
    parent_sha: str | None,
) -> list[DiffEntry]:
    """
    Return the list of changed files between parent and commit.
    For the initial commit (no parent) returns all files as 'A' (added).
    """
    cwd = str(repo_path)
    entries: list[DiffEntry] = []

    if parent_sha is None:
        # Initial commit: list all tracked files
        raw = _run_safe(
            ["git", "ls-tree", "-r", "--name-only", commit_sha],
            cwd,
        )
        for path in raw.splitlines():
            path = path.strip()
            if path:
                entries.append(DiffEntry(status="A", old_path=None, new_path=path))
        return entries

    # Subsequent commits: diff-tree --name-status
    raw = _run_safe(
        ["git", "diff-tree", "--no-commit-id", "-r", "--name-status",
         "-M90", parent_sha, commit_sha],
        cwd,
    )
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t")
        if not parts:
            continue
        status_raw = parts[0][0]   # A / M / D / R (rename has similarity %)
        if status_raw == "R" and len(parts) == 3:
            entries.append(DiffEntry(status="R", old_path=parts[1], new_path=parts[2]))
        elif len(parts) >= 2:
            entries.append(DiffEntry(status=status_raw, old_path=None, new_path=parts[1]))
    return entries


def get_file_content_at_commit(
    repo_path: str | Path,
    file_path: str,
    commit_sha: str,
    timeout: int = 15,
) -> str | None:
    """Return raw file content at a specific commit, or None if unavailable."""
    try:
        return _run(
            ["git", "show", f"{commit_sha}:{file_path}"],
            str(repo_path),
            timeout=timeout,
        )
    except Exception:
        return None


def get_diff_stat(
    repo_path: str | Path,
    commit_sha: str,
    parent_sha: str | None,
) -> tuple[int, int, int]:
    """Return (files_changed, insertions, deletions)."""
    if parent_sha is None:
        return 0, 0, 0
    cwd = str(repo_path)
    raw = _run_safe(
        ["git", "diff", "--shortstat", parent_sha, commit_sha],
        cwd,
    )
    # " 3 files changed, 42 insertions(+), 7 deletions(-)"
    files = ins = dels = 0
    for token in raw.split(","):
        token = token.strip()
        if "file" in token:
            files = int(token.split()[0])
        elif "insertion" in token:
            ins = int(token.split()[0])
        elif "deletion" in token:
            dels = int(token.split()[0])
    return files, ins, dels


def get_blame(
    repo_path: str | Path,
    file_path: str,
    commit_sha: str,
    timeout: int = 30,
) -> list[BlameEntry]:
    """
    Run git blame --porcelain and aggregate line counts per author email.
    Returns entries sorted by lines_owned descending.
    """
    cwd = str(repo_path)
    raw = _run_safe(
        ["git", "blame", "--porcelain", commit_sha, "--", file_path],
        cwd,
        timeout=timeout,
    )
    if not raw:
        return []

    sha_to_email: dict[str, str] = {}
    line_counts: dict[str, int] = {}
    current_sha = ""

    for line in raw.splitlines():
        if not line:
            continue
        if line[0] not in ("\t", " ") and len(line.split()) >= 3 and len(line.split()[0]) == 40:
            parts = line.split()
            current_sha = parts[0]
            lines_in_group = int(parts[2]) if len(parts) > 2 else 1
            line_counts[current_sha] = line_counts.get(current_sha, 0) + 1
        elif line.startswith("author-mail "):
            email = line[len("author-mail "):].strip().strip("<>")
            sha_to_email[current_sha] = email

    result: dict[str, int] = {}
    for sha, email in sha_to_email.items():
        count = line_counts.get(sha, 0)
        result[email] = result.get(email, 0) + count

    return [
        BlameEntry(commit_sha=commit_sha, author_email=e, line_count=c)
        for e, c in sorted(result.items(), key=lambda x: -x[1])
    ]


def count_total_commits(repo_path: str | Path, branch: str = "HEAD") -> int:
    raw = _run_safe(["git", "rev-list", "--count", branch], str(repo_path))
    try:
        return int(raw.strip())
    except ValueError:
        return 0
