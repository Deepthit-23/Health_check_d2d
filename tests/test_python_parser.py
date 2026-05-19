"""Tests for the Python tree-sitter parser."""

import pytest

from repo_health.parsers.python_parser import PythonParser

parser = PythonParser()

SIMPLE_MODULE = '''
import os
from pathlib import Path

class MyService:
    """A service class."""

    def __init__(self, name: str):
        self.name = name

    def process(self, items: list, flag: bool = False) -> dict:
        result = {}
        for item in items:
            if flag:
                result[item] = item.upper()
            else:
                result[item] = item.lower()
        return result


def standalone(x: int, y: int) -> int:
    if x > 0:
        if y > 0:
            return x + y
        else:
            return x - y
    elif x < 0:
        return -x
    return 0
'''


def test_parse_returns_result():
    result = parser.parse(SIMPLE_MODULE, "myservice.py")
    assert result.error is None or "not installed" in (result.error or "")


@pytest.mark.skipif(
    not __import__("importlib").util.find_spec("tree_sitter_python"),
    reason="tree-sitter-python not installed",
)
def test_extracts_class():
    result = parser.parse(SIMPLE_MODULE, "myservice.py")
    class_names = {n.name for n in result.nodes if n.node_type == "class"}
    assert "MyService" in class_names


@pytest.mark.skipif(
    not __import__("importlib").util.find_spec("tree_sitter_python"),
    reason="tree-sitter-python not installed",
)
def test_extracts_methods():
    result = parser.parse(SIMPLE_MODULE, "myservice.py")
    method_names = {n.name for n in result.nodes if n.node_type == "method"}
    assert "__init__" in method_names
    assert "process" in method_names


@pytest.mark.skipif(
    not __import__("importlib").util.find_spec("tree_sitter_python"),
    reason="tree-sitter-python not installed",
)
def test_extracts_function():
    result = parser.parse(SIMPLE_MODULE, "myservice.py")
    func_names = {n.name for n in result.nodes if n.node_type == "function"}
    assert "standalone" in func_names


@pytest.mark.skipif(
    not __import__("importlib").util.find_spec("tree_sitter_python"),
    reason="tree-sitter-python not installed",
)
def test_cyclomatic_complexity_standalone():
    result = parser.parse(SIMPLE_MODULE, "myservice.py")
    standalone = next(n for n in result.nodes if n.name == "standalone")
    # if + nested_if + else + elif = 4 branches + 1 base = CC ≥ 4
    assert standalone.cyclomatic_complexity >= 4


@pytest.mark.skipif(
    not __import__("importlib").util.find_spec("tree_sitter_python"),
    reason="tree-sitter-python not installed",
)
def test_process_method_complexity():
    result = parser.parse(SIMPLE_MODULE, "myservice.py")
    process = next(n for n in result.nodes if n.name == "process")
    # for + if + else = 3 branches → CC = 4
    assert process.cyclomatic_complexity >= 3


@pytest.mark.skipif(
    not __import__("importlib").util.find_spec("tree_sitter_python"),
    reason="tree-sitter-python not installed",
)
def test_import_edges():
    result = parser.parse(SIMPLE_MODULE, "myservice.py")
    imported = {e.target_qualified for e in result.edges if e.edge_type == "IMPORTS"}
    assert "os" in imported
    assert "pathlib" in imported


@pytest.mark.skipif(
    not __import__("importlib").util.find_spec("tree_sitter_python"),
    reason="tree-sitter-python not installed",
)
def test_param_count():
    result = parser.parse(SIMPLE_MODULE, "myservice.py")
    process = next(n for n in result.nodes if n.name == "process")
    # items + flag (self excluded) = 2
    assert process.param_count == 2


def test_loc_counter_basic():
    source = """
# comment
x = 1

y = 2   # inline comment
"""
    _, loc = PythonParser._count_loc(source)
    assert loc == 2  # x=1 and y=2


def test_py_loc_excludes_docstrings():
    source = '''
def foo():
    """This is a docstring."""
    x = 1
    return x
'''
    loc = PythonParser._py_loc(source)
    assert loc == 3  # def foo():, x = 1, return x (docstring excluded)
