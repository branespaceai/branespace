from __future__ import annotations

import ast
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from tests.support.architecture.paths import (
    PACKAGE_ROOT,
    cached_ast_walk,
    cached_python_ast_and_walk,
    cached_source_text,
    digest_lru_cache,
)

SQLITE_DATABASE_METHODS = frozenset({"execute", "executemany", "executescript"})

SQLITE_SQL_LITERAL_PATTERN = re.compile(
    r"^\s*(?:SELECT\b(?=\s*\S)|INSERT\s+INTO|UPDATE|DELETE\s+FROM|CREATE\s+TABLE|ALTER\s+TABLE|"
    r"DROP\s+TABLE|PRAGMA|BEGIN\s+IMMEDIATE|COMMIT|ROLLBACK)\b",
    flags=re.MULTILINE,
)


@dataclass(frozen=True)
class ImportReference:
    module_name: str
    lineno: int


def imported_module_names(path: Path, package_root: Path = PACKAGE_ROOT) -> tuple[str, ...]:
    if path_is_relative_to(path, package_root):
        references = import_references_with_package_context(path, package_root)
    else:
        references = import_references(path)
    return tuple(reference.module_name for reference in references)


def path_is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


@digest_lru_cache(maxsize=8192)
def sqlite_boundary_reasons(source: str) -> tuple[str, ...]:
    tree, nodes = cached_python_ast_and_walk(source)
    reasons = []
    if any(
        isinstance(node, ast.Import)
        and any(
            alias.name == "sqlite3" or alias.name.startswith("sqlite3.") for alias in node.names
        )
        or isinstance(node, ast.ImportFrom)
        and node.module is not None
        and (node.module == "sqlite3" or node.module.startswith("sqlite3."))
        for node in nodes
    ):
        reasons.append("sqlite3 import")
    provenance = _WorkerReceiverProvenance(tree, nodes)
    if any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in SQLITE_DATABASE_METHODS
        and not (node.func.attr == "execute" and provenance.proven(node.func.value))
        for node in nodes
    ):
        reasons.append("SQLite execution call")
    if sqlite_sql_literal_lines(source):
        reasons.append("SQL literal")
    return tuple(dict.fromkeys(reasons))


class _WorkerReceiverProvenance:
    """Recognize one reviewed non-SQL owner; unknown execute receivers still fail.

    Only the exact imported worker factory, simple local aliases and all callers
    of a non-escaping private helper can establish this provenance. Rebinding,
    public parameters, dynamic arguments and cycles remain unproven. This is a
    bounded architecture heuristic, not a general Python type or flow checker.
    """

    def __init__(self, tree: ast.Module, nodes: tuple[ast.AST, ...] | None = None) -> None:
        self.tree = tree
        self.nodes = nodes if nodes is not None else tuple(ast.walk(tree))
        self.parents = {child: node for node in self.nodes for child in ast.iter_child_nodes(node)}
        self.factories = {
            alias.asname or alias.name
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            and node.module == "branespace.app.runtime.agent_worker.session"
            for alias in node.names
            if alias.name == "launch_agent_run_sequential_worker"
        }
        # A shadowed factory is deliberately not inferred, even in another scope.
        self.factories.difference_update(
            node.id if isinstance(node, ast.Name) else node.arg
            for node in self.nodes
            if isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Store)
            or isinstance(node, ast.arg)
        )
        self.factories.difference_update(
            node.name
            for node in self.nodes
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        )
        self.factories.difference_update(
            alias.asname or alias.name.partition(".")[0]
            for node in self.nodes
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
            if not (
                isinstance(node, ast.ImportFrom)
                and node.module == "branespace.app.runtime.agent_worker.session"
                and alias.name == "launch_agent_run_sequential_worker"
            )
        )

    def _scope(self, node):
        parent = self.parents.get(node)
        while parent is not None and not isinstance(
            parent, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        ):
            parent = self.parents.get(parent)
        return parent

    def proven(self, node, seen=frozenset()) -> bool:
        if node in seen:
            return False
        seen = seen | {node}
        if isinstance(node, ast.Call):
            return isinstance(node.func, ast.Name) and node.func.id in self.factories
        if not isinstance(node, ast.Name):
            return False
        scope = self._scope(node)
        assignments = [
            item
            for item in self.nodes
            if isinstance(item, ast.Name)
            and item.id == node.id
            and isinstance(item.ctx, ast.Store)
            and self._scope(item) is scope
        ]
        parameters = (
            (*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs)
            if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef))
            else ()
        )
        if any(parameter.arg == node.id for parameter in parameters):
            return not assignments and self._parameter_proven(scope, node.id, seen)
        if not assignments:
            return False
        values = []
        for assignment in assignments:
            statement = self.parents[assignment]
            if not isinstance(statement, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
                return False
            values.append(statement.value)
        return all(self.proven(value, seen) for value in values)

    def _parameter_proven(self, function, name, seen) -> bool:
        if (
            not function.name.startswith("_")
            or function.decorator_list
            or self._scope(function) is not self.tree
            or sum(
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == function.name
                for node in self.nodes
            )
            != 1
        ):
            return False
        uses = [
            node for node in self.nodes if isinstance(node, ast.Name) and node.id == function.name
        ]
        if not uses:
            return False
        positional = [
            parameter.arg for parameter in (*function.args.posonlyargs, *function.args.args)
        ]
        for use in uses:
            call = self.parents[use]
            if (
                not isinstance(call, ast.Call)
                or call.func is not use
                or any(isinstance(arg, ast.Starred) for arg in call.args)
                or any(keyword.arg is None for keyword in call.keywords)
            ):
                return False
            argument = next(
                (keyword.value for keyword in call.keywords if keyword.arg == name), None
            )
            if argument is None and name in positional and positional.index(name) < len(call.args):
                argument = call.args[positional.index(name)]
            if argument is None or not self.proven(argument, seen):
                return False
        return True


def sqlite_sql_literal_lines(source: str) -> tuple[int, ...]:
    lines = []
    for node in cached_ast_walk(source):
        value = None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
        elif isinstance(node, ast.JoinedStr):
            value = "".join(part.value for part in node.values if isinstance(part, ast.Constant))
        if value is None:
            continue
        if SQLITE_SQL_LITERAL_PATTERN.search(value):
            lines.append(getattr(node, "lineno", 0))
    return tuple(lines)


def normalized_dependency_name(dependency: str) -> str:
    normalized = dependency
    for separator in ("@", "[", "<", ">", "=", "~", "!", ";"):
        normalized = normalized.split(separator, 1)[0]
    return re.sub(r"[-_.]+", "-", normalized.strip().casefold())


@digest_lru_cache(maxsize=8192)
def _import_references_from_source(source: str) -> tuple[ImportReference, ...]:
    references = []
    for node in cached_ast_walk(source):
        if isinstance(node, ast.Import):
            references.extend(
                ImportReference(module_name=alias.name, lineno=node.lineno) for alias in node.names
            )
            continue
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            references.append(ImportReference(module_name=node.module, lineno=node.lineno))
            references.extend(
                ImportReference(
                    module_name=f"{node.module}.{alias.name}",
                    lineno=node.lineno,
                )
                for alias in node.names
                if alias.name != "*"
            )
    return tuple(references)


def import_references(path: Path) -> tuple[ImportReference, ...]:
    return _import_references_from_source(cached_source_text(path))


@digest_lru_cache(maxsize=8192)
def _import_references_with_context_from_source(
    source: str,
    package_parts: tuple[str, ...],
    allowed_from_imports: tuple[str, ...],
) -> tuple[ImportReference, ...]:
    references = []
    for node in cached_ast_walk(source):
        if isinstance(node, ast.Import):
            references.extend(
                ImportReference(module_name=alias.name, lineno=node.lineno) for alias in node.names
            )
            continue
        if not isinstance(node, ast.ImportFrom):
            continue

        if node.level == 0:
            module_name = node.module
        else:
            keep_count = len(package_parts) - (node.level - 1)
            if keep_count <= 0:
                module_name = None
            else:
                module_parts = list(package_parts[:keep_count])
                if node.module is not None:
                    module_parts.extend(node.module.split("."))
                module_name = ".".join(module_parts)
        if module_name is None:
            continue
        if allowed_from_imports and all(
            f"{module_name}.{alias.name}" in allowed_from_imports for alias in node.names
        ):
            continue
        references.append(ImportReference(module_name=module_name, lineno=node.lineno))
        references.extend(
            ImportReference(
                module_name=f"{module_name}.{alias.name}",
                lineno=node.lineno,
            )
            for alias in node.names
            if alias.name != "*"
        )
    return tuple(references)


def import_references_with_package_context(
    path: Path,
    package_root: Path,
    *,
    allowed_from_imports: tuple[str, ...] = (),
) -> tuple[ImportReference, ...]:
    """A reviewed from-import is omitted only when every imported member is named."""
    return _import_references_with_context_from_source(
        cached_source_text(path),
        current_package_name_parts(path, package_root=package_root),
        allowed_from_imports,
    )


def import_from_module_name_with_package_context(
    node: ast.ImportFrom,
    *,
    path: Path,
    package_root: Path,
) -> str | None:
    if node.level == 0:
        return node.module

    current_package_parts = current_package_name_parts(path, package_root=package_root)
    keep_count = len(current_package_parts) - (node.level - 1)
    if keep_count <= 0:
        return None

    module_parts = list(current_package_parts[:keep_count])
    if node.module is not None:
        module_parts.extend(node.module.split("."))
    return ".".join(module_parts)


def current_package_name_parts(path: Path, *, package_root: Path) -> tuple[str, ...]:
    relative_path = path.relative_to(package_root)
    return (package_root.name, *relative_path.parent.parts)


def data_layer_import_member_references(path: Path) -> tuple[ImportReference, ...]:
    references = []
    for node in cached_ast_walk(cached_source_text(path)):
        if not isinstance(node, ast.ImportFrom) or node.module is None:
            continue
        if not node.module.startswith("branespace.data_layer"):
            continue
        references.extend(
            ImportReference(
                module_name=f"{node.module}.{alias.name}",
                lineno=node.lineno,
            )
            for alias in node.names
        )
    return tuple(references)


def broad_data_layer_import_references(path: Path) -> tuple[ImportReference, ...]:
    references = []
    for node in cached_ast_walk(cached_source_text(path)):
        if isinstance(node, ast.Import):
            references.extend(
                ImportReference(module_name=alias.name, lineno=node.lineno)
                for alias in node.names
                if alias.name.startswith("branespace.data_layer")
            )
            continue
        if isinstance(node, ast.ImportFrom) and node.module == "branespace":
            references.extend(
                ImportReference(module_name=f"{node.module}.{alias.name}", lineno=node.lineno)
                for alias in node.names
                if alias.name == "data_layer"
            )
    return tuple(references)


def imported_symbol_names(path: Path) -> tuple[str, ...]:
    names = []
    for node in cached_ast_walk(cached_source_text(path)):
        if isinstance(node, ast.Import):
            names.extend(alias.asname or alias.name.partition(".")[0] for alias in node.names)
            continue
        if isinstance(node, ast.ImportFrom):
            names.extend(alias.asname or alias.name for alias in node.names)
    return tuple(names)


def imports_forbidden_prefix(imported_name: str, forbidden_prefixes: tuple[str, ...]) -> bool:
    return any(
        imported_name == prefix or imported_name.startswith(f"{prefix}.")
        for prefix in forbidden_prefixes
    )


def imports_forbidden_prefix_unless_allowed(
    imported_name: str,
    forbidden_prefixes: tuple[str, ...],
    allowed_prefixes: tuple[str, ...],
) -> bool:
    return imports_forbidden_prefix(
        imported_name,
        forbidden_prefixes,
    ) and not imports_forbidden_prefix(imported_name, allowed_prefixes)


def prompt_decode_composition_imports(source: str) -> frozenset[str]:
    """Admit only the exact inert decoder composition, never native storage."""
    tree = ast.parse(source)
    expected = (
        (
            0,
            "branespace.data_layer.common.transactions.connections",
            (("PROMPT_DEPENDENCIES", None),),
        ),
        (
            0,
            "branespace.data_layer.common.transactions.canonical_commands.event_commands",
            (("StoredEventDecodeMemo", None), ("bind_stored_event_decoding", None)),
        ),
    )
    actual, imported = [], []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
            if any(alias.name.startswith("branespace.data_layer") for alias in node.names):
                return frozenset()
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
            if node.module and node.module.startswith("branespace.data_layer"):
                actual.append(
                    (
                        node.level,
                        node.module,
                        tuple((alias.name, alias.asname) for alias in node.names),
                    )
                )
    native = ("sqlite3", "psycopg", "psycopg2", "oracledb", "pymysql", "mysql", "pyodbc")
    forbidden_calls = any(
        isinstance(node, ast.Call)
        and (
            isinstance(node.func, ast.Name)
            and node.func.id in {"open", "exec", "eval", "__import__"}
            or isinstance(node.func, ast.Attribute)
            and node.func.attr in {"open", "connect", "cursor"}
        )
        for node in ast.walk(tree)
    )
    if (
        Counter(actual) != Counter(expected)
        or sqlite_boundary_reasons(source)
        or forbidden_calls
        or any(
            name == driver or name.startswith(driver + ".")
            for name in imported
            for driver in native
        )
    ):
        return frozenset()
    return frozenset(
        module + suffix
        for _, module, names in expected
        for suffix in ("", *("." + name for name, _ in names))
    )
