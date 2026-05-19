"""
TypeScript/JavaScript parser using tree-sitter.

Extracts: classes, functions, arrow functions, imports, Express routes.
"""

from __future__ import annotations

from pathlib import Path

from .base import AbstractParser, ParsedEdge, ParsedNode, ParseResult

try:
    import tree_sitter_typescript as tsts
    import tree_sitter_javascript as tsjs
    from tree_sitter import Language, Node, Parser

    _TS_LANG = Language(tsts.language_typescript())
    _JS_LANG = Language(tsjs.language())
    _TS_PARSER = Parser(_TS_LANG)
    _JS_PARSER = Parser(_JS_LANG)
    _AVAILABLE = True
except ImportError:
    _AVAILABLE = False

_BRANCH_TYPES = frozenset({
    "if_statement", "else_clause", "for_statement", "for_in_statement",
    "while_statement", "do_statement", "try_statement", "catch_clause",
    "switch_case", "ternary_expression", "logical_expression",
    "optional_chain",
})


class TypeScriptParser(AbstractParser):
    language = "typescript"

    def parse(self, source: str, file_path: str) -> ParseResult:
        raw_lines = len(source.splitlines())
        loc = self._ts_loc(source)

        if not _AVAILABLE:
            return ParseResult(
                file_path=file_path, language=self.language,
                raw_lines=raw_lines, loc=loc,
                error="tree-sitter-typescript not installed",
            )

        suffix = Path(file_path).suffix.lower()
        parser = _JS_PARSER if suffix in (".js", ".jsx", ".mjs") else _TS_PARSER

        try:
            tree = parser.parse(source.encode())
        except Exception as exc:
            return ParseResult(
                file_path=file_path, language=self.language,
                raw_lines=raw_lines, loc=loc, error=str(exc),
            )

        module_name = Path(file_path).stem
        nodes: list[ParsedNode] = []
        edges: list[ParsedEdge] = []

        self._collect_imports(tree.root_node, source, module_name, edges)
        self._walk(tree.root_node, source, module_name, None, nodes, edges, depth=0)

        return ParseResult(
            file_path=file_path, language=self.language,
            raw_lines=raw_lines, loc=loc, nodes=nodes, edges=edges,
        )

    def _walk(self, node: "Node", source: str, module: str, parent_class: str | None,
              nodes: list, edges: list, depth: int) -> None:
        if node.type == "class_declaration":
            self._collect_class(node, source, module, nodes, edges)
            return
        if node.type in ("function_declaration", "method_definition",
                         "arrow_function", "function_expression"):
            self._collect_function(node, source, module, parent_class, nodes, edges)
            return
        for child in node.children:
            self._walk(child, source, module, parent_class, nodes, edges, depth + 1)

    def _collect_class(self, node: "Node", source: str, module: str, nodes: list, edges: list) -> None:
        name_node = node.child_by_field_name("name")
        if not name_node:
            return
        name = self._text(name_node, source)
        qname = f"{module}::{name}"

        heritage = node.child_by_field_name("class_heritage")
        if heritage:
            for child in self._find_all(heritage, {"identifier"}):
                edges.append(ParsedEdge(
                    source_qualified=qname,
                    target_qualified=self._text(child, source),
                    edge_type="EXTENDS",
                ))

        nodes.append(ParsedNode(
            name=name, qualified_name=qname, node_type="class",
            start_line=node.start_point[0] + 1, end_line=node.end_point[0] + 1,
            loc=self._ts_loc(source[node.start_byte:node.end_byte]),
        ))

        body = node.child_by_field_name("body")
        if body:
            for child in body.children:
                if child.type == "method_definition":
                    self._collect_function(child, source, module, name, nodes, edges)

    def _collect_function(self, node: "Node", source: str, module: str,
                           parent_class: str | None, nodes: list, edges: list) -> None:
        name_node = node.child_by_field_name("name")
        name = self._text(name_node, source) if name_node else "<anonymous>"
        if parent_class:
            qname = f"{module}::{parent_class}::{name}"
            ntype = "method"
        else:
            qname = f"{module}::{name}"
            ntype = "function"

        body = node.child_by_field_name("body")
        cc = 1 + self._count_branches(body) if body else 1
        depth = self._max_nesting(body) if body else 0
        params = node.child_by_field_name("parameters") or node.child_by_field_name("parameter")
        param_count = sum(
            1 for c in (params.children if params else [])
            if c.type not in (",", "(", ")")
        )

        nodes.append(ParsedNode(
            name=name, qualified_name=qname, node_type=ntype,
            start_line=node.start_point[0] + 1, end_line=node.end_point[0] + 1,
            loc=self._ts_loc(source[node.start_byte:node.end_byte]),
            cyclomatic_complexity=float(cc),
            nesting_depth=depth,
            param_count=param_count,
        ))

    def _collect_imports(self, root: "Node", source: str, module: str, edges: list) -> None:
        for node in self._find_all(root, {"import_statement", "import_declaration"}):
            src_node = node.child_by_field_name("source")
            if src_node:
                target = self._text(src_node, source).strip("'\"")
                edges.append(ParsedEdge(
                    source_qualified=module,
                    target_qualified=target,
                    edge_type="IMPORTS",
                ))

    def _count_branches(self, node: "Node") -> int:
        if node is None:
            return 0
        count = 1 if node.type in _BRANCH_TYPES else 0
        for child in node.children:
            count += self._count_branches(child)
        return count

    def _max_nesting(self, node: "Node", _depth: int = 0) -> int:
        if node is None:
            return 0
        cur = _depth + 1 if node.type in _BRANCH_TYPES else _depth
        return max((self._max_nesting(c, cur) for c in node.children), default=cur)

    def _find_all(self, node: "Node", types: set) -> list:
        found = []
        if node.type in types:
            found.append(node)
        for child in node.children:
            found.extend(self._find_all(child, types))
        return found

    def _text(self, node: "Node", source: str) -> str:
        return source[node.start_byte:node.end_byte]

    @staticmethod
    def _ts_loc(source: str) -> int:
        in_block = False
        count = 0
        for line in source.splitlines():
            s = line.strip()
            if not s:
                continue
            if "/*" in s:
                in_block = True
            if in_block:
                if "*/" in s:
                    in_block = False
                continue
            if s.startswith("//"):
                continue
            count += 1
        return count
