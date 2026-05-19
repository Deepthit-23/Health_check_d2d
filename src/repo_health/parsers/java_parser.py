"""
Java parser using tree-sitter.

Extracts: classes, interfaces, methods, imports.
"""

from __future__ import annotations

from pathlib import Path

from .base import AbstractParser, ParsedEdge, ParsedNode, ParseResult

try:
    import tree_sitter_java as tsjava
    from tree_sitter import Language, Node, Parser

    _JAVA_LANG = Language(tsjava.language())
    _PARSER = Parser(_JAVA_LANG)
    _AVAILABLE = True
except ImportError:
    _AVAILABLE = False

_BRANCH_TYPES = frozenset({
    "if_statement", "else", "for_statement", "enhanced_for_statement",
    "while_statement", "do_statement", "try_statement", "catch_clause",
    "switch_expression", "switch_label", "ternary_expression",
    "binary_expression",  # && / ||
})


class JavaParser(AbstractParser):
    language = "java"

    def parse(self, source: str, file_path: str) -> ParseResult:
        raw_lines = len(source.splitlines())
        loc = self._java_loc(source)

        if not _AVAILABLE:
            return ParseResult(
                file_path=file_path, language=self.language,
                raw_lines=raw_lines, loc=loc,
                error="tree-sitter-java not installed",
            )

        try:
            tree = _PARSER.parse(source.encode())
        except Exception as exc:
            return ParseResult(
                file_path=file_path, language=self.language,
                raw_lines=raw_lines, loc=loc, error=str(exc),
            )

        module_name = Path(file_path).stem
        nodes: list[ParsedNode] = []
        edges: list[ParsedEdge] = []

        self._collect_imports(tree.root_node, source, module_name, edges)
        for child in tree.root_node.children:
            if child.type in ("class_declaration", "interface_declaration"):
                self._collect_class(child, source, module_name, nodes, edges)

        return ParseResult(
            file_path=file_path, language=self.language,
            raw_lines=raw_lines, loc=loc, nodes=nodes, edges=edges,
        )

    def _collect_class(self, node: "Node", source: str, module: str,
                        nodes: list, edges: list) -> None:
        name_node = node.child_by_field_name("name")
        if not name_node:
            return
        name = self._text(name_node, source)
        qname = f"{module}::{name}"
        ntype = "class" if node.type == "class_declaration" else "class"

        superclass = node.child_by_field_name("superclass")
        if superclass:
            for inode in self._find_all(superclass, {"type_identifier"}):
                edges.append(ParsedEdge(
                    source_qualified=qname,
                    target_qualified=self._text(inode, source),
                    edge_type="EXTENDS",
                ))

        interfaces = node.child_by_field_name("interfaces")
        if interfaces:
            for inode in self._find_all(interfaces, {"type_identifier"}):
                edges.append(ParsedEdge(
                    source_qualified=qname,
                    target_qualified=self._text(inode, source),
                    edge_type="IMPLEMENTS",
                ))

        nodes.append(ParsedNode(
            name=name, qualified_name=qname, node_type=ntype,
            start_line=node.start_point[0] + 1, end_line=node.end_point[0] + 1,
            loc=self._java_loc(source[node.start_byte:node.end_byte]),
        ))

        body = node.child_by_field_name("body")
        if body:
            for child in body.children:
                if child.type == "method_declaration":
                    self._collect_method(child, source, module, name, nodes, edges)

    def _collect_method(self, node: "Node", source: str, module: str,
                         class_name: str, nodes: list, edges: list) -> None:
        name_node = node.child_by_field_name("name")
        if not name_node:
            return
        name = self._text(name_node, source)
        qname = f"{module}::{class_name}::{name}"

        body = node.child_by_field_name("body")
        cc = 1 + self._count_branches(body) if body else 1
        depth = self._max_nesting(body) if body else 0
        params = node.child_by_field_name("parameters")
        param_count = sum(
            1 for c in (params.children if params else [])
            if c.type == "formal_parameter"
        )

        nodes.append(ParsedNode(
            name=name, qualified_name=qname, node_type="method",
            start_line=node.start_point[0] + 1, end_line=node.end_point[0] + 1,
            loc=self._java_loc(source[node.start_byte:node.end_byte]),
            cyclomatic_complexity=float(cc),
            nesting_depth=depth,
            param_count=param_count,
        ))

    def _collect_imports(self, root: "Node", source: str, module: str, edges: list) -> None:
        for node in self._find_all(root, {"import_declaration"}):
            name_node = node.child_by_field_name("name")
            if name_node:
                target = self._text(name_node, source)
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
    def _java_loc(source: str) -> int:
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
            if s.startswith("//") or s.startswith("*"):
                continue
            count += 1
        return count
