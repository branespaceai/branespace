from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path

from tests.support.architecture.paths import (
    PROJECT_ROOT,
)

SHELL_WEB_ROOT = PROJECT_ROOT / "shell" / "web"

SHELL_WEB_SRC_ROOT = SHELL_WEB_ROOT / "src"

SHELL_WEB_PACKAGE_JSON = SHELL_WEB_ROOT / "package.json"

ADR_010_PROMPTABILITY_WEB_SHELL_FILES = frozenset(
    {
        "bridge/permissionPromptabilityClient.ts",
        "bridge/trustedShellSession.ts",
        "contracts/permissionPromptability.ts",
        "host/PermissionPromptabilityPanel.tsx",
        "host/ShellRoot.tsx",
        "styles/diagnostics.css",
    }
)

WEB_SHELL_PERMISSION_RECOVERY_ROUTE = "/api/v1/permission-recovery/system-gate"

ADR_040_WEB_SHELL_RECOVERY_FILES = frozenset(
    {
        "bridge/permissionRecoveryClient.ts",
        "bridge/trustedShellSession.ts",
        "contracts/permissionRecovery.ts",
        "host/PermissionPromptabilityPanel.tsx",
        "styles/diagnostics.css",
    }
)

ADR_040_INTERACTION_TEST = "host/PermissionPromptabilityPanel.interaction.test.tsx"


def shell_web_source_map(*, include_tests: bool = False) -> dict[str, str]:
    return {
        str(path.relative_to(SHELL_WEB_SRC_ROOT)): path.read_text(encoding="utf-8")
        for path in sorted(SHELL_WEB_SRC_ROOT.rglob("*"))
        if path.suffix in {".ts", ".tsx", ".js", ".jsx", ".css", ".scss"}
        if include_tests or not shell_web_is_test_source(path)
    }


def shell_web_is_test_source(path: Path) -> bool:
    return ".test." in path.name or ".spec." in path.name


def shell_web_required_source(sources: Mapping[str, str], relative_path: str) -> str:
    try:
        return sources[relative_path]
    except KeyError:
        raise FileNotFoundError(SHELL_WEB_SRC_ROOT / relative_path) from None


def shell_web_package_json() -> Mapping[str, object]:
    return json.loads(SHELL_WEB_PACKAGE_JSON.read_text(encoding="utf-8"))


def shell_web_files_containing(sources: Mapping[str, str], symbol: str) -> tuple[str, ...]:
    return tuple(
        relative_path for relative_path, source in sorted(sources.items()) if symbol in source
    )


def shell_web_files_containing_case_insensitive(
    sources: Mapping[str, str], symbol: str
) -> tuple[str, ...]:
    normalized_symbol = symbol.casefold()
    return tuple(
        relative_path
        for relative_path, source in sorted(sources.items())
        if normalized_symbol in source.casefold()
    )


def shell_web_files_containing_header_key(
    sources: Mapping[str, str],
    header_name: str,
) -> tuple[str, ...]:
    header_pattern = re.compile(
        rf"(?:"
        rf"[\"']{re.escape(header_name)}[\"']"
        rf"|\b{re.escape(header_name)}\s*:"
        rf"|headers\.(?:set|append)\(\s*[\"']{re.escape(header_name)}[\"']"
        rf"|new\s+Headers\s*\([^)]*[\"']{re.escape(header_name)}[\"']"
        rf")",
        flags=re.IGNORECASE,
    )
    return tuple(
        relative_path
        for relative_path, source in sorted(sources.items())
        if header_pattern.search(source)
    )


def shell_web_function_option_names(source: str, function_name: str) -> frozenset[str]:
    match = re.search(
        rf"\bfunction\s+{re.escape(function_name)}\s*\(\s*options\s*:\s*\{{"
        r"(?P<options>.*?)\}\s*\)",
        source,
        flags=re.DOTALL,
    )
    if match is None:
        raise AssertionError(f"{function_name} must expose a typed options object")

    return frozenset(
        option_match.group("name")
        for option_match in re.finditer(
            r"\b(?P<name>[A-Za-z][A-Za-z0-9_]*)\??\s*:",
            match.group("options"),
        )
    )
