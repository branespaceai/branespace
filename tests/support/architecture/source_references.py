from __future__ import annotations

import ast
import json
from collections.abc import Iterable, Mapping
from pathlib import Path

from tests.support.architecture.paths import (
    display_path,
    relative_display_path,
)

CONTEXT_ASSEMBLY_ROLE_CAPABILITY_NAMES = frozenset(
    {
        "context.contributor",
        "context.filter",
        "context.scorer",
        "context.ranker",
        "context.packer",
        "context.compactor",
        "context.composer",
        "context.auditor",
    }
)


def runtime_context_assembly_role_claim_offenders(
    root: Path,
) -> tuple[str, ...]:
    offenders: list[str] = []

    for manifest_path in sorted(root.rglob("plugin.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        context_role_names = tuple(
            sorted(
                set(manifest_provided_capability_names(manifest))
                & CONTEXT_ASSEMBLY_ROLE_CAPABILITY_NAMES
            )
        )
        if not context_role_names:
            continue

        relative_manifest_path = relative_display_path(manifest_path, root)
        entrypoints = manifest.get("entrypoints")
        if entrypoints != {}:
            offenders.append(
                f"{relative_manifest_path} declares runtime entrypoints for "
                "context assembly roles: "
                f"{', '.join(context_role_names)}"
            )
            continue
        offenders.append(
            f"{relative_manifest_path} declares context assembly roles outside "
            "the accepted source contract: "
            f"{', '.join(context_role_names)}"
        )

    for source_path in sorted(root.rglob("*.py")):
        if "__pycache__" in source_path.parts:
            continue
        source = source_path.read_text(encoding="utf-8", errors="ignore")
        for context_role_name in sorted(CONTEXT_ASSEMBLY_ROLE_CAPABILITY_NAMES):
            if context_role_name in source:
                offenders.append(
                    f"{relative_display_path(source_path, root)} references "
                    f"context assembly role {context_role_name}"
                )

    return tuple(offenders)


def manifest_provided_capability_names(manifest: Mapping[str, object]) -> tuple[str, ...]:
    capabilities = manifest.get("capabilities")
    if not isinstance(capabilities, Mapping):
        return ()
    provides = capabilities.get("provides")
    if not isinstance(provides, list):
        return ()

    names: list[str] = []
    for capability in provides:
        if isinstance(capability, str):
            names.append(capability)
            continue
        if not isinstance(capability, Mapping):
            continue
        name = capability.get("name")
        if isinstance(name, str):
            names.append(name)
    return tuple(names)


def text_symbol_references(
    path: Path,
    forbidden_symbols: Iterable[str],
    *,
    source: str | None = None,
) -> tuple[str, ...]:
    offenders = []
    inspected_source = path.read_text(encoding="utf-8") if source is None else source
    for lineno, line in enumerate(inspected_source.splitlines(), start=1):
        for forbidden_symbol in sorted(forbidden_symbols):
            if forbidden_symbol in line:
                offenders.append(
                    f"{display_path(path)} references {forbidden_symbol} on line {lineno}"
                )
    return tuple(offenders)


def exact_symbol_references(path: Path, forbidden_symbols: Iterable[str]) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    forbidden_symbol_set = set(forbidden_symbols)
    offender_references: set[tuple[int, str]] = set()

    def add_offender(symbol: str, lineno: int) -> None:
        offender_references.add((lineno, symbol))

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in forbidden_symbol_set:
            add_offender(node.id, node.lineno)
            continue
        if isinstance(node, ast.Attribute) and node.attr in forbidden_symbol_set:
            add_offender(node.attr, node.lineno)
            continue
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value in forbidden_symbol_set
        ):
            add_offender(node.value, node.lineno)
            continue
        if isinstance(node, ast.keyword) and node.arg in forbidden_symbol_set:
            add_offender(node.arg, node.lineno)

    return tuple(
        f"{display_path(path)} references {symbol} on line {lineno}"
        for lineno, symbol in sorted(offender_references)
    )


def disallowed_services_attribute_references(
    path: Path,
    *,
    allowed_attributes: set[str],
) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    offender_references: set[tuple[int, str]] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "services"
            and node.attr not in allowed_attributes
        ):
            offender_references.add((node.lineno, node.attr))

    return tuple(
        f"{display_path(path)} accesses services.{attribute} on line {lineno}"
        for lineno, attribute in sorted(offender_references)
    )


def function_text_symbol_references(
    path: Path,
    *,
    function_name: str,
    forbidden_symbols: Iterable[str],
) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name != function_name:
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        end_lineno = node.end_lineno or node.lineno
        offenders = []
        for lineno in range(node.lineno, end_lineno + 1):
            line = lines[lineno - 1]
            for forbidden_symbol in sorted(forbidden_symbols):
                if forbidden_symbol in line:
                    offenders.append(
                        f"{display_path(path)} function {function_name} references "
                        f"{forbidden_symbol} on line {lineno}"
                    )
        return tuple(offenders)
    return (f"{display_path(path)} does not define function {function_name}",)
