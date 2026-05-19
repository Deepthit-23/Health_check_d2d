"""Parser registry — maps language string to parser instance."""

from __future__ import annotations

from .base import AbstractParser, ParseResult
from .python_parser import PythonParser
from .typescript_parser import TypeScriptParser
from .java_parser import JavaParser

_REGISTRY: dict[str, AbstractParser] = {
    "python":     PythonParser(),
    "typescript": TypeScriptParser(),
    "javascript": TypeScriptParser(),   # same parser, different tree-sitter grammar selection
    "java":       JavaParser(),
}


def get_parser(language: str) -> AbstractParser | None:
    return _REGISTRY.get(language)


def parse_file(source: str, file_path: str, language: str) -> ParseResult | None:
    parser = get_parser(language)
    if parser is None:
        return None
    return parser.parse(source, file_path)
