from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

from tests.support.architecture.paths import (
    PACKAGE_ROOT,
)

SQLITE_DATABASE_CALL_MARKERS = (
    ".execute(",
    ".executemany(",
    ".executescript(",
)

SQLITE_SQL_LITERAL_PATTERN = re.compile(
    r"^\s*(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|CREATE\s+TABLE|ALTER\s+TABLE|"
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


def sqlite_boundary_reasons(source: str) -> tuple[str, ...]:
    reasons = []
    if "import sqlite3" in source or "from sqlite3" in source:
        reasons.append("sqlite3 import")
    if any(marker in source for marker in SQLITE_DATABASE_CALL_MARKERS):
        reasons.append("SQLite execution call")
    if sqlite_sql_literal_lines(source):
        reasons.append("SQL literal")
    return tuple(dict.fromkeys(reasons))


def sqlite_sql_literal_lines(source: str) -> tuple[int, ...]:
    tree = ast.parse(source)
    lines = []
    for node in ast.walk(tree):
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


def import_references(path: Path) -> tuple[ImportReference, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    references = []
    for node in ast.walk(tree):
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


def import_references_with_package_context(
    path: Path,
    package_root: Path,
) -> tuple[ImportReference, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    references = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            references.extend(
                ImportReference(module_name=alias.name, lineno=node.lineno) for alias in node.names
            )
            continue
        if not isinstance(node, ast.ImportFrom):
            continue

        module_name = import_from_module_name_with_package_context(
            node,
            path=path,
            package_root=package_root,
        )
        if module_name is None:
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
    tree = ast.parse(path.read_text(encoding="utf-8"))
    references = []
    for node in ast.walk(tree):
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
    tree = ast.parse(path.read_text(encoding="utf-8"))
    references = []
    for node in ast.walk(tree):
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
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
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
