"""Shared types for all language parsers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


NodeType = Literal["class", "function", "method", "import", "route", "module"]
EdgeType = Literal["CALLS", "IMPORTS", "EXTENDS", "IMPLEMENTS", "DEFINES", "USES"]


@dataclass
class ParsedNode:
    name: str
    qualified_name: str        # module::Class::method
    node_type: NodeType
    start_line: int
    end_line: int
    loc: int                   # non-blank, non-comment lines in body
    cyclomatic_complexity: float = 1.0
    nesting_depth: int = 0
    param_count: int = 0


@dataclass
class ParsedEdge:
    source_qualified: str      # qualified name of source node
    target_qualified: str      # qualified name of target (may be partial for imports)
    edge_type: EdgeType


@dataclass
class ParseResult:
    file_path: str             # repo-relative path
    language: str
    raw_lines: int
    loc: int
    nodes: list[ParsedNode] = field(default_factory=list)
    edges: list[ParsedEdge] = field(default_factory=list)
    error: str | None = None


class AbstractParser:
    language: str = "unknown"

    def parse(self, source: str, file_path: str) -> ParseResult:
        raise NotImplementedError

    @staticmethod
    def _count_loc(source: str) -> tuple[int, int]:
        """Return (raw_lines, logical_loc). Override per language."""
        lines = source.splitlines()
        raw = len(lines)
        loc = sum(1 for ln in lines if ln.strip() and not ln.strip().startswith("#"))
        return raw, loc
