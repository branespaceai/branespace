"""Static corroboration for frozen first-party runtime dependency declarations."""

from __future__ import annotations

import ast
import hashlib
import sys
from collections.abc import Mapping
from pathlib import PurePosixPath

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.plugin_source_release.model import (
    RUNTIME_IMPORT_CORROBORATION_PROTOCOL,
    CapturedFile,
    PluginSourceReleaseError,
    RoleContract,
)
from tools.release_support.identity import QUALIFIED_PYTHON

_DYNAMIC_IMPORT_CALLS = frozenset({"builtins.__import__", "importlib.import_module"})
_UNRESOLVED_LOAD_CALLS = frozenset(
    {
        "importlib.machinery.ExtensionFileLoader",
        "importlib.machinery.SourceFileLoader",
        "importlib.machinery.SourcelessFileLoader",
        "importlib.util.module_from_spec",
        "importlib.util.spec_from_file_location",
        "pkgutil.find_loader",
        "pkgutil.get_loader",
        "runpy.run_module",
        "runpy.run_path",
        "zipimport.zipimporter",
    }
)
_CODE_GENERATION_CALLS = frozenset({"compile", "eval", "exec"})


def corroborate_runtime_dependency_declaration(
    contract: RoleContract,
    *,
    runtime_artifact_paths: tuple[str, ...],
    catalog_files: tuple[CapturedFile, ...],
) -> Mapping[str, object]:
    """Corroborate, but do not prove, the release-owner dependency declaration."""

    if sys.implementation.name != "cpython" or sys.version_info[:3] != QUALIFIED_PYTHON:
        raise PluginSourceReleaseError(
            "runtime dependency corroboration requires the qualified CPython interpreter"
        )
    modules, package_modules = _runtime_modules(runtime_artifact_paths)
    local_roots = {module.partition(".")[0] for module in modules}
    allowed_roots = {
        *sys.stdlib_module_names,
        "branespace",
        *local_roots,
        *contract.declared_external_python_import_roots,
    }
    files = {file.relative: file.contents for file in catalog_files}
    observed_roots: set[str] = set()
    for relative in runtime_artifact_paths:
        catalog_relative = f"{contract.catalog_directory}/{relative}"
        try:
            source = files[catalog_relative].decode("utf-8")
            tree = ast.parse(source, filename=relative)
        except (KeyError, UnicodeError, SyntaxError) as exc:
            raise PluginSourceReleaseError(
                "Python runtime artifact cannot be dependency-corroborated"
            ) from exc
        module = _module_for_path(relative)
        aliases = _module_aliases(tree)
        dynamic_names = _dynamic_import_names(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    _validate_import(
                        alias.name,
                        modules=modules,
                        allowed_roots=allowed_roots,
                        observed_roots=observed_roots,
                    )
            elif isinstance(node, ast.ImportFrom):
                _validate_from_import(
                    node,
                    current_module=module,
                    current_is_package=module in package_modules,
                    modules=modules,
                    allowed_roots=allowed_roots,
                    observed_roots=observed_roots,
                )
            elif isinstance(node, ast.Call):
                _validate_dynamic_call(
                    node,
                    aliases=aliases,
                    dynamic_names=dynamic_names,
                )
    body: dict[str, object] = {
        "protocol": RUNTIME_IMPORT_CORROBORATION_PROTOCOL,
        "scope": "manifest_declared_python_runtime_artifacts",
        "inspected_runtime_artifacts": list(runtime_artifact_paths),
        "observed_import_roots": sorted(observed_roots),
        "classifier": {
            "implementation": "cpython",
            "python_version": list(QUALIFIED_PYTHON),
            "stdlib_module_names_sha256": _stdlib_profile_sha256(),
        },
        "result": "no_undeclared_external_import_syntax_observed",
        "limitation": (
            "Non-executing AST corroboration is not proof of runtime dependency closure; "
            "the repo-owned installed-Core verifier remains required."
        ),
    }
    digest = hashlib.sha256(canonical_json_bytes(body)).hexdigest()
    return {**body, "record_sha256": f"sha256:{digest}"}


def _stdlib_profile_sha256() -> str:
    body = b"branespace.cpython_stdlib_module_names.v1\0" + b"\0".join(
        name.encode("ascii") for name in sorted(sys.stdlib_module_names)
    )
    return f"sha256:{hashlib.sha256(body).hexdigest()}"


def _runtime_modules(paths: tuple[str, ...]) -> tuple[frozenset[str], frozenset[str]]:
    if (
        not paths
        or len(paths) != len(set(paths))
        or any(not path.endswith(".py") for path in paths)
    ):
        raise PluginSourceReleaseError(
            "runtime dependency declaration covers only unique Python runtime artifacts"
        )
    modules: set[str] = set()
    packages: set[str] = set()
    for path in paths:
        module = _module_for_path(path)
        if not module or module in modules:
            raise PluginSourceReleaseError("Python runtime module inventory is invalid")
        modules.add(module)
        if PurePosixPath(path).name == "__init__.py":
            packages.add(module)
    return frozenset(modules), frozenset(packages)


def _module_for_path(path: str) -> str:
    pure = PurePosixPath(path)
    if (
        pure.is_absolute()
        or path != pure.as_posix()
        or any(part in {"", ".", ".."} for part in pure.parts)
        or pure.suffix != ".py"
    ):
        raise PluginSourceReleaseError("Python runtime artifact path is invalid")
    parts = list(pure.parts)
    if parts[-1] == "__init__.py":
        parts.pop()
    else:
        parts[-1] = parts[-1].removesuffix(".py")
    if not parts or any(not part.isidentifier() for part in parts):
        raise PluginSourceReleaseError("Python runtime artifact is not an importable module")
    return ".".join(parts)


def _module_aliases(tree: ast.AST) -> dict[str, str]:
    aliases: dict[str, str] = {"builtins": "builtins", "importlib": "importlib"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.partition(".")[0]
                aliases[bound] = alias.name if alias.asname else alias.name.partition(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                if alias.name != "*":
                    aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases


def _dynamic_import_names(tree: ast.AST) -> frozenset[str]:
    names = {"__import__"}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level != 0:
            continue
        if node.module not in {"builtins", "importlib"}:
            continue
        expected = "__import__" if node.module == "builtins" else "import_module"
        names.update(alias.asname or alias.name for alias in node.names if alias.name == expected)
    return frozenset(names)


def _validate_from_import(
    node: ast.ImportFrom,
    *,
    current_module: str,
    current_is_package: bool,
    modules: frozenset[str],
    allowed_roots: set[str],
    observed_roots: set[str],
) -> None:
    if node.level == 0:
        if node.module is None:
            raise PluginSourceReleaseError("absolute Python import has no module")
        _validate_import(
            node.module,
            modules=modules,
            allowed_roots=allowed_roots,
            observed_roots=observed_roots,
        )
        return
    package = current_module.split(".") if current_is_package else current_module.split(".")[:-1]
    if not package or node.level > len(package):
        raise PluginSourceReleaseError("relative Python import escapes its runtime package")
    prefix = package[: len(package) - node.level + 1]
    target_parts = [*prefix, *(node.module.split(".") if node.module else ())]
    target = ".".join(target_parts)
    if not target or target not in modules:
        raise PluginSourceReleaseError("relative Python import is outside the runtime closure")
    observed_roots.add(target.partition(".")[0])
    if node.module is None:
        if any(alias.name == "*" for alias in node.names):
            raise PluginSourceReleaseError(
                "relative wildcard import prevents static dependency corroboration"
            )
        for alias in node.names:
            if f"{target}.{alias.name}" not in modules:
                raise PluginSourceReleaseError(
                    "relative Python import is outside the runtime closure"
                )


def _validate_import(
    name: str,
    *,
    modules: frozenset[str],
    allowed_roots: set[str],
    observed_roots: set[str],
) -> None:
    root = name.partition(".")[0]
    observed_roots.add(root)
    if root not in allowed_roots:
        raise PluginSourceReleaseError(
            "plugin runtime statically references an undeclared external Python import"
        )
    local_roots = {module.partition(".")[0] for module in modules}
    if root in local_roots and name not in modules:
        raise PluginSourceReleaseError("local Python import is outside the runtime closure")


def _validate_dynamic_call(
    node: ast.Call,
    *,
    aliases: Mapping[str, str],
    dynamic_names: frozenset[str],
) -> None:
    dotted = _dotted_name(node.func, aliases)
    if isinstance(node.func, ast.Name) and node.func.id in _CODE_GENERATION_CALLS:
        raise PluginSourceReleaseError(
            "runtime code generation prevents static dependency corroboration"
        )
    if dotted in _UNRESOLVED_LOAD_CALLS:
        raise PluginSourceReleaseError("runtime loader prevents static dependency corroboration")
    dynamic = dotted in _DYNAMIC_IMPORT_CALLS or (
        isinstance(node.func, ast.Name) and node.func.id in dynamic_names
    )
    if not dynamic and isinstance(node.func, ast.Call):
        dynamic = _is_getattr_importer(node.func, aliases)
    if not dynamic:
        return
    raise PluginSourceReleaseError("dynamic import syntax prevents static dependency corroboration")


def _dotted_name(node: ast.expr, aliases: Mapping[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        parent = _dotted_name(node.value, aliases)
        return None if parent is None else f"{parent}.{node.attr}"
    return None


def _is_getattr_importer(node: ast.Call, aliases: Mapping[str, str]) -> bool:
    if (
        not isinstance(node.func, ast.Name)
        or node.func.id != "getattr"
        or len(node.args) < 2
        or not isinstance(node.args[1], ast.Constant)
        or type(node.args[1].value) is not str
    ):
        return False
    parent = _dotted_name(node.args[0], aliases)
    return f"{parent}.{node.args[1].value}" in _DYNAMIC_IMPORT_CALLS


__all__ = ("corroborate_runtime_dependency_declaration",)
