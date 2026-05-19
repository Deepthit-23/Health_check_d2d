"""
Python AST parser using tree-sitter.

Extracts: classes, functions, methods, imports, Flask/FastAPI routes.
Computes: cyclomatic complexity, nesting depth, LOC, param count.
"""

from __future__ import annotations

import re
from pathlib import Path

from .base import AbstractParser, ParsedEdge, ParsedNode, ParseResult

try:
    import tree_sitter_python as tspython
    from tree_sitter import Language, Node, Parser

    _PY_LANG = Language(tspython.language())
    _PARSER = Parser(_PY_LANG)
    _AVAILABLE = True
except ImportError:
    _AVAILABLE = False


# Branch-point node types that add 1 to cyclomatic complexity
_BRANCH_TYPES = frozenset({
    "if_statement", "elif_clause", "for_statement", "while_statement",
    "try_statement", "except_clause", "with_statement", "conditional_expression",
    "boolean_operator",   # 'and' / 'or'
    "assert_statement",
    "match_statement", "case_clause",
})

_ROUTE_DECORATORS = re.compile(
    r"^(app|router|api|blueprint)\.(get|post|put|patch|delete|route)$"
)


class PythonParser(AbstractParser):
    language = "python"

    def parse(self, source: str, file_path: str) -> ParseResult:
        raw_lines = len(source.splitlines())
        loc = self._py_loc(source)

        if not _AVAILABLE:
            return ParseResult(
                file_path=file_path, language=self.language,
                raw_lines=raw_lines, loc=loc,
                error="tree-sitter-python not installed",
            )

        try:
            tree = _PARSER.parse(source.encode())
        except Exception as exc:
            return ParseResult(
                file_path=file_path, language=self.language,
                raw_lines=raw_lines, loc=loc,
                error=str(exc),
            )

        module_name = Path(file_path).stem
        nodes: list[ParsedNode] = []
        edges: list[ParsedEdge] = []

        self._walk_module(tree.root_node, source, module_name, nodes, edges)

        return ParseResult(
            file_path=file_path, language=self.language,
            raw_lines=raw_lines, loc=loc,
            nodes=nodes, edges=edges,
        )

    # ── tree walking ───────────────────────────────────────────────────────

    def _walk_module(
        self,
        root: "Node",
        source: str,
        module_name: str,
        nodes: list[ParsedNode],
        edges: list[ParsedEdge],
    ) -> None:
        """Walk the module root collecting top-level and nested entities."""
        self._collect_imports(root, source, module_name, edges)
        for child in root.children:
            if child.type == "class_definition":
                self._collect_class(child, source, module_name, nodes, edges)
            elif child.type in ("function_definition", "async_function_definition"):
                self._collect_function(
                    child, source, module_name, parent_class=None,
                    nodes=nodes, edges=edges,
                )

    def _collect_imports(
        self,
        root: "Node",
        source: str,
        module_name: str,
        edges: list[ParsedEdge],
    ) -> None:
        """Emit IMPORTS edges for import / from-import statements."""
        for node in self._find_all(root, {"import_statement", "import_from_statement"}):
            target = self._import_target(node, source)
            if target:
                edges.append(ParsedEdge(
                    source_qualified=module_name,
                    target_qualified=target,
                    edge_type="IMPORTS",
                ))

    def _collect_class(
        self,
        node: "Node",
        source: str,
        module_name: str,
        nodes: list[ParsedNode],
        edges: list[ParsedEdge],
    ) -> None:
        name = self._node_text(node, source, "name")
        if not name:
            return
        qname = f"{module_name}::{name}"

        # Inheritance edges
        bases = node.child_by_field_name("superclasses")
        if bases:
            for arg in bases.children:
                if arg.type == "identifier":
                    edges.append(ParsedEdge(
                        source_qualified=qname,
                        target_qualified=self._text(arg, source),
                        edge_type="EXTENDS",
                    ))

        pnode = ParsedNode(
            name=name,
            qualified_name=qname,
            node_type="class",
            start_line=node.start_point[0] + 1,
            end_line=node.end_point[0] + 1,
            loc=self._body_loc(node, source),
            nesting_depth=0,
        )
        nodes.append(pnode)

        # Methods inside the class
        body = node.child_by_field_name("body")
        if body:
            for child in body.children:
                if child.type in ("function_definition", "async_function_definition"):
                    self._collect_function(
                        child, source, module_name,
                        parent_class=name, nodes=nodes, edges=edges,
                    )

    def _collect_function(
        self,
        node: "Node",
        source: str,
        module_name: str,
        parent_class: str | None,
        nodes: list[ParsedNode],
        edges: list[ParsedEdge],
    ) -> None:
        name = self._node_text(node, source, "name")
        if not name:
            return

        if parent_class:
            qname = f"{module_name}::{parent_class}::{name}"
            node_type = "method"
        else:
            qname = f"{module_name}::{name}"
            node_type = "function"

        # Check for route decorators → promote to 'route'
        route_decorator = self._extract_route_decorator(node, source)
        if route_decorator:
            node_type = "route"

        params = node.child_by_field_name("parameters")
        param_count = self._count_params(params, source) if params else 0
        body = node.child_by_field_name("body")
        cc = 1 + self._count_branches(body) if body else 1
        depth = self._max_nesting(body, branch_types=_BRANCH_TYPES) if body else 0

        pnode = ParsedNode(
            name=name,
            qualified_name=qname,
            node_type=node_type,
            start_line=node.start_point[0] + 1,
            end_line=node.end_point[0] + 1,
            loc=self._body_loc(node, source),
            cyclomatic_complexity=float(cc),
            nesting_depth=depth,
            param_count=param_count,
        )
        nodes.append(pnode)

        # CALLS edges from function body — look for call_expression identifiers
        if body:
            self._collect_calls(body, source, qname, edges)

        # Nested functions (closures)
        if body:
            for child in body.children:
                if child.type in ("function_definition", "async_function_definition"):
                    self._collect_function(
                        child, source, module_name,
                        parent_class=parent_class, nodes=nodes, edges=edges,
                    )

    # ── metric helpers ──────────────────────────────────────────────────────

    def _count_branches(self, node: "Node") -> int:
        count = 0
        if node.type in _BRANCH_TYPES:
            count += 1
        for child in node.children:
            count += self._count_branches(child)
        return count

    def _max_nesting(self, node: "Node", branch_types: frozenset, _depth: int = 0) -> int:
        current = _depth if node.type in branch_types else _depth
        if node.type in branch_types:
            current = _depth + 1
        max_d = current
        for child in node.children:
            child_max = self._max_nesting(child, branch_types, current)
            if child_max > max_d:
                max_d = child_max
        return max_d

    def _collect_calls(
        self,
        body: "Node",
        source: str,
        caller_qname: str,
        edges: list[ParsedEdge],
    ) -> None:
        for call in self._find_all(body, {"call"}):
            func_node = call.child_by_field_name("function")
            if not func_node:
                continue
            target = self._text(func_node, source).strip()
            if target and "." not in target and target.isidentifier():
                edges.append(ParsedEdge(
                    source_qualified=caller_qname,
                    target_qualified=target,
                    edge_type="CALLS",
                ))

    def _extract_route_decorator(self, node: "Node", source: str) -> str | None:
        for child in node.children:
            if child.type == "decorator":
                text = self._text(child, source).lstrip("@").split("(")[0].strip()
                if _ROUTE_DECORATORS.match(text):
                    return text
        return None

    def _count_params(self, params_node: "Node", source: str) -> int:
        count = 0
        for child in params_node.children:
            if child.type in ("identifier", "typed_parameter", "typed_default_parameter",
                               "default_parameter", "list_splat_pattern", "dictionary_splat_pattern"):
                name = self._text(child, source).lstrip("*").split(":")[0].split("=")[0].strip()
                if name and name != "self" and name != "cls":
                    count += 1
        return count

    # ── tree utilities ──────────────────────────────────────────────────────

    def _find_all(self, node: "Node", types: set[str]) -> list["Node"]:
        found = []
        if node.type in types:
            found.append(node)
        for child in node.children:
            found.extend(self._find_all(child, types))
        return found

    def _node_text(self, node: "Node", source: str, field: str) -> str:
        child = node.child_by_field_name(field)
        return self._text(child, source) if child else ""

    def _text(self, node: "Node", source: str) -> str:
        return source[node.start_byte:node.end_byte]

    def _body_loc(self, node: "Node", source: str) -> int:
        body_text = source[node.start_byte:node.end_byte]
        return self._py_loc(body_text)

    def _import_target(self, node: "Node", source: str) -> str | None:
        text = self._text(node, source)
        if text.startswith("from "):
            parts = text.split()
            return parts[1] if len(parts) > 1 else None
        elif text.startswith("import "):
            parts = text.split()
            return parts[1].split(",")[0].strip() if len(parts) > 1 else None
        return None

    @staticmethod
    def _py_loc(source: str) -> int:
        in_docstring = False
        delim = None
        count = 0
        for line in source.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if not in_docstring and stripped.startswith(('"""', "'''")):
                delim = stripped[:3]
                if stripped.count(delim) >= 2 and len(stripped) > 3:
                    continue   # single-line docstring
                in_docstring = True
                continue
            if in_docstring:
                if delim and delim in stripped:
                    in_docstring = False
                continue
            if stripped.startswith("#"):
                continue
            count += 1
        return count
