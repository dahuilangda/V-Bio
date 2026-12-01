from __future__ import annotations

import ast
import builtins
import importlib
import inspect
import symtable
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ROOTS = (
    "backend",
    "gpu_manager.py",
    "configs",
    "frontend/server",
    "frontend/server/tests",
    "capabilities/mol1",
    "capabilities/esmfold2",
    "capabilities/rfd4",
    "capabilities/protenix2dock",
    "capabilities/peptide_lm",
    "capabilities/boltz2score",
    "capabilities/halo",
    "capabilities/colabfold_server",
)
THIRD_PARTY = ("Mol-1-source", ".venv", "node_modules", "__pycache__")

_BUILTINS = set(dir(builtins)) | {
    "__file__", "__name__", "__doc__", "__package__", "__loader__",
    "__spec__", "__builtins__", "__cached__", "__path__",
}


def platform_sources():
    for root in ROOTS:
        path = REPO / root
        files = [path] if path.is_file() else sorted(path.rglob("*.py"))
        for source in files:
            if not any(part in THIRD_PARTY for part in source.parts):
                yield source


def undefined_global_refs(source: str) -> set[str]:
    table = symtable.symtable(source, "<module>", "exec")
    module_names = {symbol.get_name() for symbol in table.get_symbols()}
    undefined: set[str] = set()

    def walk(scope: symtable.SymbolTable) -> None:
        for child in scope.get_children():
            for symbol in child.get_symbols():
                name = symbol.get_name()
                if symbol.is_global() and not symbol.is_parameter() \
                        and name not in module_names and name not in _BUILTINS:
                    undefined.add(name)
            walk(child)

    walk(table)
    return undefined


class ScopeEvents(ast.NodeVisitor):
    def __init__(self, scope):
        self.reads: dict[str, list[tuple[int, int]]] = {}
        self.writes: dict[str, list[tuple[int, int]]] = {}
        self.escaped: set[str] = set()
        self.parameters = {arg.arg for arg in (
            *scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs)}
        for extra in (scope.args.vararg, scope.args.kwarg):
            if extra:
                self.parameters.add(extra.arg)

    def position(self, node):
        return (node.lineno, node.col_offset)

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.reads.setdefault(node.id, []).append(self.position(node))
        elif isinstance(node.ctx, ast.Store):
            self.writes.setdefault(node.id, []).append(self.position(node))

    def visit_AugAssign(self, node):
        if isinstance(node.target, ast.Name):
            self.reads.setdefault(node.target.id, []).append(self.position(node))
        self.visit(node.value)

    def visit_AnnAssign(self, node):
        if isinstance(node.target, ast.Name) and node.value is not None:
            self.writes.setdefault(node.target.id, []).append(self.position(node.target))
        self.visit(node.annotation)
        if node.value is not None:
            self.visit(node.value)

    def visit_NamedExpr(self, node):
        self.visit(node.value)
        self.visit(node.target)

    def bind_aliases(self, node):
        for alias in node.names:
            bound = alias.asname or alias.name.split(".")[0]
            self.writes.setdefault(bound, []).append(self.position(node))

    def visit_Import(self, node):
        self.bind_aliases(node)

    def visit_ImportFrom(self, node):
        self.bind_aliases(node)

    def visit_Global(self, node):
        self.escaped.update(node.names)

    def visit_Nonlocal(self, node):
        self.escaped.update(node.names)

    def visit_ExceptHandler(self, node):
        if node.name:
            self.writes.setdefault(node.name, []).append(self.position(node))

    def visit_MatchAs(self, node):
        if node.name:
            self.writes.setdefault(node.name, []).append(self.position(node))

    def visit_MatchStar(self, node):
        if node.name:
            self.writes.setdefault(node.name, []).append(self.position(node))

    def visit_MatchMapping(self, node):
        if node.rest:
            self.writes.setdefault(node.rest, []).append(self.position(node))

    def visit_defaults(self, node):
        for default in (*node.args.defaults, *node.args.kw_defaults):
            if default is not None:
                self.visit(default)

    def visit_FunctionDef(self, node):
        self.visit_defaults(node)
        for decorator in node.decorator_list:
            self.visit(decorator)

    def visit_AsyncFunctionDef(self, node):
        self.visit_defaults(node)
        for decorator in node.decorator_list:
            self.visit(decorator)

    def visit_Lambda(self, node):
        self.visit_defaults(node)

    def visit_ClassDef(self, node):
        self.writes.setdefault(node.name, []).append(self.position(node))
        for decorator in node.decorator_list:
            self.visit(decorator)
        for base in node.bases:
            self.visit(base)

    def visit_comprehension(self, node):
        self.visit(node.generators[0].iter)

    visit_ListComp = visit_comprehension
    visit_SetComp = visit_comprehension
    visit_DictComp = visit_comprehension
    visit_GeneratorExp = visit_comprehension


def locals_read_before_assignment(source: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            events = ScopeEvents(node)
            for statement in node.body:
                events.visit(statement)
            for name, writes in events.writes.items():
                reads = events.reads.get(name) or []
                if name in events.parameters or name in events.escaped or not reads:
                    continue
                if min(reads) < min(writes):
                    found.setdefault(name, min(reads)[0])
    return found


def mismatched_call_keywords(source: str) -> set[tuple[str, str]]:
    tree = ast.parse(source)
    functions = {node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    mismatched: set[tuple[str, str]] = set()
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
            continue
        function = functions.get(call.func.id)
        if function is None:
            continue
        accepted = {arg.arg for arg in (
            *function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)}
        for keyword in call.keywords:
            if keyword.arg is not None and function.args.kwarg is None and keyword.arg not in accepted:
                mismatched.add((call.func.id, keyword.arg))
    return mismatched


@pytest.mark.parametrize(
    "source", [str(path) for path in platform_sources()],
    ids=lambda path: str(Path(path).relative_to(REPO)),
)
def test_every_referenced_name_is_defined(source: str) -> None:
    text = Path(source).read_text(encoding="utf-8")
    assert not undefined_global_refs(text), f"未定义的全局名: {sorted(undefined_global_refs(text))}"
    assert not locals_read_before_assignment(text), (
        f"先读取后赋值的局部变量: {locals_read_before_assignment(text)}")
    assert not mismatched_call_keywords(text), f"调用传入了函数不接受的参数: {sorted(mismatched_call_keywords(text))}"


def test_checker_catches_a_local_read_before_assignment():
    source = "def f(items):\n    total = seen\n    seen = 1\n    return total\n"
    assert locals_read_before_assignment(source) == {"seen": 2}
    assert not undefined_global_refs(source)


def test_checker_catches_a_name_never_bound():
    source = "def f(row):\n    key = row['id']\n    return cache.pop(key)\n"
    assert undefined_global_refs(source) == {"cache"}


def test_checker_accepts_closure_variables_and_loops():
    source = (
        "def outer(rows):\n"
        "    cache = {}\n"
        "    def inner(row):\n"
        "        for key in row:\n"
        "            cache[key] = row[key]\n"
        "        return cache\n"
        "    return [inner(row) for row in rows]\n"
    )
    assert not undefined_global_refs(source)
    assert not locals_read_before_assignment(source)


def test_checker_catches_a_keyword_the_function_does_not_accept():
    source = (
        "def build(count, seed):\n"
        "    return count + seed\n"
        "def run():\n"
        "    return build(count=1, seed=2, options={})\n"
    )
    assert mismatched_call_keywords(source) == {("build", "options")}
    assert not mismatched_call_keywords("def f(a):\n    return a\ndef g(**kw):\n    return f(**kw)\n")


def test_structure_backends_only_call_methods_they_define():
    from backend.runtime.backends import _REGISTRY

    for engine in _REGISTRY.values():
        tree = ast.parse(Path(inspect.getfile(type(engine))).read_text())
        called = {
            attribute.attr
            for attribute in ast.walk(tree)
            if isinstance(attribute, ast.Attribute) and isinstance(attribute.value, ast.Name) and attribute.value.id == "self"
        }
        missing = sorted(name for name in called if not hasattr(engine, name))
        assert not missing, f"{type(engine).__name__}: {missing}"


def test_calls_in_runtime_modules_match_the_signatures_they_call():
    import inspect

    from backend.runtime import backends

    for path in list(Path(backends.__file__).parent.glob("*.py")) + [Path(inspect.getfile(backends))]:
        tree = ast.parse(path.read_text())
        module = importlib.import_module(f"backend.runtime.backends.{path.stem}")
        definitions = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
        }
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in definitions):
                continue
            definition = definitions[node.func.id]
            positional = len(definition.args.posonlyargs) + len(definition.args.args)
            keywords = {arg.arg for arg in definition.args.args + definition.args.kwonlyargs}
            supplied = len(node.args) + len([k for k in node.keywords if k.arg in keywords])
            has_var = definition.args.vararg is not None or definition.args.kwarg is not None
            assert has_var or supplied <= positional, f"{path.name}:{node.lineno} {node.func.id}() takes {positional}"
