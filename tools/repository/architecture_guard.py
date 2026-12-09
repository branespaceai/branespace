#!/usr/bin/env python3
"""Source, strict owned-directory, legacy Python-package, and plugin policy guard."""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path, PurePosixPath
from typing import Final, Literal

if __package__ in (None, ""):
    from layout_conventions import reviewed_convention_files, reviewed_mixed_layout
    from repository_paths import OwnedDirectory, inspect_owned_directories
else:
    from .layout_conventions import reviewed_convention_files, reviewed_mixed_layout
    from .repository_paths import OwnedDirectory, inspect_owned_directories

OWNED_DIRECTORY_ENTRY_LIMIT: Final = 20
SOURCE_SUFFIXES: Final = frozenset(
    {
        ".cjs",
        ".css",
        ".html",
        ".js",
        ".jsx",
        ".mjs",
        ".py",
        ".pyi",
        ".scss",
        ".sql",
        ".ts",
        ".tsx",
    }
)
# Mixing conventions only: both files still count toward the strict entry limit.
# __init__ marks a Python package; __main__ is its established module entrypoint.
STRUCTURAL_PYTHON_MODULES: Final = frozenset({"__init__.py", "__main__.py"})
PLUGIN_AUTHOR_API_LEAVES: Final = frozenset(
    {
        "branespace.plugin_api.contracts.agent_tools_v1",
        "branespace.plugin_api.contracts.connection_authorization_oauth_v1",
        "branespace.plugin_api.runtime.connection_authorization_v1",
        "branespace.plugin_api.runtime.agent_tool_contributions_v1",
        "branespace.plugin_api.runtime.agent_tool_contributions_v1.model_arguments",
        "branespace.plugin_api.runtime.agent_run_provider_context_v2",
        "branespace.plugin_api.runtime.agent_skills_v1",
        "branespace.plugin_api.runtime.remote_connection_context_v1",
        "branespace.plugin_api.runtime.remote_tool_client_v1",
        "branespace.plugin_api.contracts.model_infer_tools_v1",
        "branespace.plugin_api.contracts.mcp_catalog_read_v1",
        "branespace.plugin_api.contracts.mcp_tool_invoke_v1",
        "branespace.plugin_api.contracts.computer.trusted_host_v1",
        "branespace.plugin_api.contracts.domain_records.plugin_local_authority_v1",
        "branespace.plugin_api.contracts.models.embed_v1",
        "branespace.plugin_api.contracts.models.embed_multimodal_v1",
        "branespace.plugin_api.contracts.models.infer_contextual_v1",
        "branespace.plugin_api.contracts.models.infer_contextual_tools_v2",
        "branespace.plugin_api.contracts.models.infer_contextual_tools_v4",
        "branespace.plugin_api.contracts.models.infer_structured_v1",
        "branespace.plugin_api.model_context",
        "branespace.plugin_api.contracts.models.infer_v1",
        "branespace.plugin_api.contracts.relevance.query_v1",
        "branespace.plugin_api.contracts.feedback.assessments_v1",
        "branespace.plugin_api.contracts.spatial.semantic_neighborhood_rank_v2",
        "branespace.plugin_api.contracts.spatial.semantic_record_neighborhood_rank_v2",
        "branespace.plugin_api.contracts.domain_records.external_authority_v1",
        "branespace.plugin_api.contracts.tools.image_generate_v1",
        "branespace.plugin_api.contracts.tools.image_generate_v2",
        "branespace.plugin_api.contracts.tools.web_search_v1",
        "branespace.plugin_api.runtime.computer.execution_v1",
        "branespace.plugin_api.runtime.domain_records.external_authority_v1",
        "branespace.plugin_api.runtime.provider_failure_v1",
    }
)
EXCEPTION_RULES: Final = frozenset(
    {
        "directory_entries",
        "package_direct_children",
        "source_file_lines",
        "tracked_generated_source",
    }
)
EXPECTED_EXCEPTION_FIELDS: Final = frozenset(
    {"ceiling", "owner", "path", "reason", "review_by", "rule"}
)
FindingLevel = Literal["error", "warning"]


class ArchitecturePolicyInputError(ValueError):
    """Raised when policy configuration or repository input is invalid."""


@dataclass(frozen=True, slots=True)
class ArchitectureConfig:
    source_line_warning: int
    source_line_hard_limit: int
    package_direct_child_review: int
    package_direct_child_hard_limit: int
    exception_ledger: str
    exception_max_days: int


@dataclass(frozen=True, slots=True)
class ExceptionEntry:
    rule: str
    path: str
    ceiling: int
    owner: str
    reason: str
    review_by: date


@dataclass(frozen=True, slots=True)
class SourceFile:
    path: str
    line_count: int


@dataclass(frozen=True, slots=True)
class PythonPackage:
    path: str
    direct_modules: tuple[str, ...]
    child_packages: tuple[str, ...]

    @property
    def direct_child_count(self) -> int:
        return len(self.direct_modules) + len(self.child_packages)

    @property
    def shape(self) -> Literal["hub", "leaf", "mixed", "neutral"]:
        if self.direct_modules and self.child_packages:
            return "mixed"
        if self.child_packages:
            return "hub"
        if self.direct_modules:
            return "leaf"
        return "neutral"


@dataclass(frozen=True, slots=True, order=True)
class Finding:
    level: FindingLevel
    rule: str
    path: str
    message: str


@dataclass(frozen=True, slots=True)
class ArchitectureReport:
    sources: tuple[SourceFile, ...]
    packages: tuple[PythonPackage, ...]
    directories: tuple[OwnedDirectory, ...]
    errors: tuple[Finding, ...]
    warnings: tuple[Finding, ...]


def load_architecture_config(project_root: Path) -> ArchitectureConfig:
    pyproject_path = project_root / "pyproject.toml"
    try:
        pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        raw_config = pyproject["tool"]["branespace"]["architecture"]
    except (FileNotFoundError, KeyError, tomllib.TOMLDecodeError) as exc:
        raise ArchitecturePolicyInputError(
            f"cannot load [tool.branespace.architecture] from {pyproject_path}: {exc}"
        ) from exc
    if not isinstance(raw_config, dict):
        raise ArchitecturePolicyInputError("[tool.branespace.architecture] must be a TOML table")

    expected_fields = {
        "exception_ledger",
        "exception_max_days",
        "package_direct_child_hard_limit",
        "package_direct_child_review",
        "source_line_hard_limit",
        "source_line_warning",
    }
    if set(raw_config) != expected_fields:
        raise ArchitecturePolicyInputError(
            "[tool.branespace.architecture] must contain exactly "
            f"{sorted(expected_fields)}; found {sorted(raw_config)}"
        )

    integer_fields = expected_fields - {"exception_ledger"}
    for field in integer_fields:
        value = raw_config[field]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ArchitecturePolicyInputError(f"{field} must be a positive integer")
    ledger = raw_config["exception_ledger"]
    if not isinstance(ledger, str) or not ledger.strip():
        raise ArchitecturePolicyInputError("exception_ledger must be a non-empty string")

    config = ArchitectureConfig(
        source_line_warning=raw_config["source_line_warning"],
        source_line_hard_limit=raw_config["source_line_hard_limit"],
        package_direct_child_review=raw_config["package_direct_child_review"],
        package_direct_child_hard_limit=raw_config["package_direct_child_hard_limit"],
        exception_ledger=ledger,
        exception_max_days=raw_config["exception_max_days"],
    )
    if config.source_line_warning >= config.source_line_hard_limit:
        raise ArchitecturePolicyInputError(
            "source_line_warning must be lower than source_line_hard_limit"
        )
    if config.package_direct_child_review >= config.package_direct_child_hard_limit:
        raise ArchitecturePolicyInputError(
            "package_direct_child_review must be lower than package_direct_child_hard_limit"
        )
    _validate_relative_path(config.exception_ledger, field="exception_ledger")
    return config


def load_exception_ledger(ledger_path: Path) -> tuple[ExceptionEntry, ...]:
    try:
        raw_ledger = tomllib.loads(ledger_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, tomllib.TOMLDecodeError) as exc:
        raise ArchitecturePolicyInputError(
            f"cannot load architecture exception ledger {ledger_path}: {exc}"
        ) from exc
    if set(raw_ledger) != {"exceptions", "version"}:
        raise ArchitecturePolicyInputError(
            "architecture exception ledger must contain exactly 'version' and 'exceptions'"
        )
    if type(raw_ledger["version"]) is not int or raw_ledger["version"] != 1:
        raise ArchitecturePolicyInputError("architecture exception ledger version must be 1")
    raw_entries = raw_ledger["exceptions"]
    if not isinstance(raw_entries, list):
        raise ArchitecturePolicyInputError("architecture ledger exceptions must be an array")

    entries: list[ExceptionEntry] = []
    seen: set[tuple[str, str]] = set()
    line_waiver_paths: set[str] = set()
    for index, raw_entry in enumerate(raw_entries, start=1):
        location = f"architecture exception #{index}"
        if not isinstance(raw_entry, dict) or set(raw_entry) != EXPECTED_EXCEPTION_FIELDS:
            found = sorted(raw_entry) if isinstance(raw_entry, dict) else type(raw_entry).__name__
            raise ArchitecturePolicyInputError(
                f"{location} must contain exactly {sorted(EXPECTED_EXCEPTION_FIELDS)}; "
                f"found {found}"
            )
        rule = raw_entry["rule"]
        path = raw_entry["path"]
        ceiling = raw_entry["ceiling"]
        owner = raw_entry["owner"]
        reason = raw_entry["reason"]
        review_by = raw_entry["review_by"]
        if not isinstance(rule, str) or rule not in EXCEPTION_RULES:
            raise ArchitecturePolicyInputError(
                f"{location} rule must be one of {sorted(EXCEPTION_RULES)}"
            )
        if not isinstance(path, str):
            raise ArchitecturePolicyInputError(f"{location} path must be a string")
        _validate_relative_path(path, field=f"{location} path")
        if isinstance(ceiling, bool) or not isinstance(ceiling, int) or ceiling <= 0:
            raise ArchitecturePolicyInputError(f"{location} ceiling must be a positive integer")
        if not isinstance(owner, str) or not owner.strip():
            raise ArchitecturePolicyInputError(f"{location} owner must be non-empty")
        if not isinstance(reason, str) or not reason.strip():
            raise ArchitecturePolicyInputError(f"{location} reason must be non-empty")
        if type(review_by) is not date:
            raise ArchitecturePolicyInputError(
                f"{location} review_by must be an unquoted TOML local date"
            )
        key = (rule, path)
        if key in seen:
            raise ArchitecturePolicyInputError(
                f"duplicate architecture exception for {rule}:{path}"
            )
        seen.add(key)
        if rule in {"source_file_lines", "tracked_generated_source"}:
            if path in line_waiver_paths:
                raise ArchitecturePolicyInputError(f"multiple source-line exceptions target {path}")
            line_waiver_paths.add(path)
        entries.append(
            ExceptionEntry(
                rule=rule,
                path=path,
                ceiling=ceiling,
                owner=owner.strip(),
                reason=reason.strip(),
                review_by=review_by,
            )
        )
    return tuple(entries)


def git_owned_paths(project_root: Path) -> tuple[str, ...]:
    return _git_paths(
        project_root,
        "--cached",
        "--others",
        "--exclude-standard",
    )


def git_tracked_paths(project_root: Path) -> tuple[str, ...]:
    return _git_paths(project_root, "--cached")


def _git_paths(project_root: Path, *arguments: str) -> tuple[str, ...]:
    completed = subprocess.run(
        [
            "git",
            "ls-files",
            *arguments,
            "-z",
        ],
        cwd=project_root,
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise ArchitecturePolicyInputError(f"git-owned path discovery failed: {detail}")
    try:
        decoded = completed.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ArchitecturePolicyInputError("git-owned paths must be valid UTF-8") from exc

    paths: list[str] = []
    for raw_path in decoded.split("\0"):
        if not raw_path:
            continue
        normalized = _validate_relative_path(
            raw_path,
            field="git-owned path",
            require_exact_literal=False,
        )
        absolute_path = project_root / normalized
        if absolute_path.exists() or absolute_path.is_symlink():
            paths.append(normalized)
    return tuple(sorted(set(paths)))


def inspect_sources(
    project_root: Path, owned_paths: tuple[str, ...]
) -> tuple[tuple[SourceFile, ...], tuple[Finding, ...]]:
    sources: list[SourceFile] = []
    errors: list[Finding] = []
    for relative_path in owned_paths:
        if PurePosixPath(relative_path).suffix.lower() not in SOURCE_SUFFIXES:
            continue
        absolute_path = project_root / relative_path
        if absolute_path.is_symlink():
            errors.append(
                Finding(
                    "error",
                    "source_symlink",
                    relative_path,
                    "owned source paths must be regular files, not symbolic links",
                )
            )
            continue
        if not absolute_path.is_file():
            errors.append(
                Finding(
                    "error",
                    "source_file",
                    relative_path,
                    "owned source path is not a regular file",
                )
            )
            continue
        try:
            source = absolute_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            errors.append(
                Finding(
                    "error",
                    "source_encoding",
                    relative_path,
                    "owned source files must be valid UTF-8",
                )
            )
            continue
        sources.append(SourceFile(relative_path, len(source.splitlines())))
    return tuple(sorted(sources, key=lambda source: source.path)), tuple(sorted(errors))


def inspect_plugin_runtime_import_boundaries(
    project_root: Path,
    owned_paths: tuple[str, ...],
) -> tuple[Finding, ...]:
    """Reject private or non-versioned Core imports from executable plugin artifacts."""

    owned_path_set = set(owned_paths)
    findings: list[Finding] = []

    def add_finding(path: str, message: str) -> None:
        findings.append(Finding("error", "plugin_runtime_import_boundary", path, message))

    manifest_paths = tuple(
        path for path in owned_paths if PurePosixPath(path).name == "plugin.json"
    )
    for manifest_relative_path in manifest_paths:
        manifest_path = project_root / manifest_relative_path
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            add_finding(
                manifest_relative_path,
                f"cannot inspect manifest-declared runtime artifacts: {exc}",
            )
            continue
        if not isinstance(manifest, dict):
            add_finding(
                manifest_relative_path,
                "plugin manifest must be an object for runtime-artifact inspection",
            )
            continue

        runtime_artifacts = manifest.get("runtime_artifacts", ())
        if not isinstance(runtime_artifacts, list | tuple):
            add_finding(
                manifest_relative_path,
                "runtime_artifacts must be a list for production import inspection",
            )
            continue

        manifest_parent = PurePosixPath(manifest_relative_path).parent
        for index, artifact in enumerate(runtime_artifacts):
            if not isinstance(artifact, str):
                add_finding(
                    manifest_relative_path,
                    f"runtime_artifacts[{index}] must be a string",
                )
                continue
            try:
                normalized_artifact = _validate_relative_path(
                    artifact,
                    field=f"{manifest_relative_path} runtime_artifacts[{index}]",
                )
            except ArchitecturePolicyInputError as exc:
                add_finding(manifest_relative_path, str(exc))
                continue

            artifact_relative_path = (
                manifest_parent / PurePosixPath(normalized_artifact)
            ).as_posix()
            if PurePosixPath(artifact_relative_path).suffix not in {".py", ".pyi"}:
                continue
            if artifact_relative_path not in owned_path_set:
                add_finding(
                    artifact_relative_path,
                    "manifest-declared Python runtime artifact is not an owned source file",
                )
                continue

            artifact_path = project_root / artifact_relative_path
            try:
                tree = ast.parse(artifact_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, SyntaxError) as exc:
                add_finding(
                    artifact_relative_path,
                    f"cannot inspect Python runtime artifact imports: {exc}",
                )
                continue

            for module_name, line_number in _branespace_import_references(tree):
                if module_name in PLUGIN_AUTHOR_API_LEAVES:
                    continue
                if module_name == "branespace.kernel" or module_name.startswith(
                    "branespace.kernel."
                ):
                    detail = "imports private Core module"
                elif module_name == "branespace.plugin_api" or module_name.startswith(
                    "branespace.plugin_api."
                ):
                    detail = "imports non-leaf plugin-author API module"
                else:
                    detail = "imports an unapproved Core module"
                add_finding(
                    artifact_relative_path,
                    f"{detail} {module_name} on line {line_number}; "
                    "production plugins may import only the listed public plugin_api modules",
                )

    return tuple(sorted(set(findings)))


def _branespace_import_references(tree: ast.AST) -> tuple[tuple[str, int], ...]:
    references: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            references.extend(
                (alias.name, node.lineno)
                for alias in node.names
                if alias.name == "branespace" or alias.name.startswith("branespace.")
            )
            continue
        if not isinstance(node, ast.ImportFrom) or node.module is None:
            continue
        if node.module == "branespace":
            references.extend(
                (f"branespace.{alias.name}", node.lineno)
                for alias in node.names
                if alias.name != "*"
            )
            if any(alias.name == "*" for alias in node.names):
                references.append(("branespace", node.lineno))
            continue
        if node.module.startswith("branespace."):
            references.append((node.module, node.lineno))
    return tuple(references)


def inspect_python_packages(
    owned_paths: tuple[str, ...],
) -> tuple[PythonPackage, ...]:
    owned_path_set = set(owned_paths)
    package_directories = {
        str(PurePosixPath(path).parent)
        for path in owned_paths
        if PurePosixPath(path).name == "__init__.py"
    }
    packages: list[PythonPackage] = []
    for package_path in sorted(package_directories):
        package = PurePosixPath(package_path)
        direct_modules = []
        for path in owned_path_set:
            candidate = PurePosixPath(path)
            if candidate.parent != package:
                continue
            if candidate.suffix not in {".py", ".pyi"}:
                continue
            if candidate.name in STRUCTURAL_PYTHON_MODULES:
                continue
            direct_modules.append(candidate.name)
        child_packages = set()
        for path in owned_path_set:
            candidate = PurePosixPath(path)
            if candidate.suffix not in {".py", ".pyi"}:
                continue
            try:
                relative_candidate = candidate.relative_to(package)
            except ValueError:
                continue
            if len(relative_candidate.parts) >= 2:
                child_packages.add(relative_candidate.parts[0])
        packages.append(
            PythonPackage(
                path=package_path,
                direct_modules=tuple(sorted(direct_modules)),
                child_packages=tuple(sorted(child_packages)),
            )
        )
    return tuple(packages)


def evaluate_architecture(
    project_root: Path,
    config: ArchitectureConfig,
    exceptions: tuple[ExceptionEntry, ...],
    owned_paths: tuple[str, ...],
    *,
    tracked_paths: tuple[str, ...] = (),
    today: date | None = None,
) -> ArchitectureReport:
    current_date = today or date.today()
    sources, inspection_errors = inspect_sources(project_root, owned_paths)
    packages = inspect_python_packages(owned_paths)
    directories = inspect_owned_directories(owned_paths)
    source_by_path = {source.path: source for source in sources}
    package_by_path = {package.path: package for package in packages}
    directory_by_path = {directory.path: directory for directory in directories}
    errors = [
        *inspection_errors,
        *inspect_plugin_runtime_import_boundaries(project_root, owned_paths),
    ]
    warnings: list[Finding] = []
    valid_exception_keys: set[tuple[str, str]] = set()

    for entry in exceptions:
        entry_errors = _validate_exception_against_repository(
            entry,
            source_by_path=source_by_path,
            package_by_path=package_by_path,
            directory_by_path=directory_by_path,
            config=config,
            tracked_paths=frozenset(tracked_paths),
            today=current_date,
        )
        errors.extend(entry_errors)
        if not entry_errors:
            valid_exception_keys.add((entry.rule, entry.path))

    # Legacy Python-package budgets keep their original counting semantics.
    # They grant no waiver of this strict all-owned-files directory policy.
    for directory in directories:
        if (
            directory.entry_count > OWNED_DIRECTORY_ENTRY_LIMIT
            and ("directory_entries", directory.path) not in valid_exception_keys
        ):
            errors.append(
                Finding(
                    "error",
                    "directory_entries",
                    directory.path,
                    f"{directory.entry_count} owned immediate entries exceed the strict "
                    f"{OWNED_DIRECTORY_ENTRY_LIMIT}-entry limit; Python-package budgets do not apply",
                )
            )
        ordinary_files = set(directory.files) - STRUCTURAL_PYTHON_MODULES
        ordinary_files -= reviewed_convention_files(directory.path, current_date)
        if (
            ordinary_files
            and directory.directories
            and not reviewed_mixed_layout(
                directory.path, directory.files, directory.directories, current_date
            )
        ):
            errors.append(
                Finding(
                    "error",
                    "directory_shape",
                    directory.path,
                    f"directory mixes {len(ordinary_files)} ordinary owned file(s) and "
                    f"{len(directory.directories)} child directories; metadata conventions "
                    "require exact policy review, not automatic exclusion",
                )
            )

    for source in sources:
        if source.line_count > config.source_line_warning:
            warnings.append(
                Finding(
                    "warning",
                    "source_file_lines",
                    source.path,
                    f"{source.line_count} physical lines exceed the "
                    f"{config.source_line_warning}-line warning threshold",
                )
            )
        line_exception = ("source_file_lines", source.path) in valid_exception_keys or (
            "tracked_generated_source",
            source.path,
        ) in valid_exception_keys
        if source.line_count > config.source_line_hard_limit and not line_exception:
            errors.append(
                Finding(
                    "error",
                    "source_file_lines",
                    source.path,
                    f"{source.line_count} physical lines exceed the "
                    f"{config.source_line_hard_limit}-line hard limit without an "
                    "exact reviewed exception",
                )
            )

    for package in packages:
        child_count = package.direct_child_count
        if child_count > config.package_direct_child_review:
            severity = (
                "hard limit"
                if child_count > config.package_direct_child_hard_limit
                else "review threshold"
            )
            warnings.append(
                Finding(
                    "warning",
                    "package_direct_children",
                    package.path,
                    f"{child_count} direct children exceed the "
                    f"{config.package_direct_child_review}-child {severity}",
                )
            )
            if ("package_direct_children", package.path) not in valid_exception_keys:
                errors.append(
                    Finding(
                        "error",
                        "package_direct_children",
                        package.path,
                        f"{child_count} direct children require an exact reviewed budget",
                    )
                )
        if package.shape == "mixed" and not reviewed_mixed_layout(
            package.path, package.direct_modules, package.child_packages, current_date
        ):
            warnings.append(
                Finding(
                    "warning",
                    "package_shape",
                    package.path,
                    "legacy Python-package check: direct modules coexist with child packages",
                )
            )
            errors.append(
                Finding(
                    "error",
                    "package_shape",
                    package.path,
                    "legacy Python-package check: mixed hub/leaf package is forbidden",
                )
            )

    return ArchitectureReport(
        sources=sources,
        packages=packages,
        directories=directories,
        errors=tuple(sorted(set(errors))),
        warnings=tuple(sorted(set(warnings))),
    )


def check_repository(project_root: Path, *, today: date | None = None) -> ArchitectureReport:
    config = load_architecture_config(project_root)
    ledger_path = project_root / config.exception_ledger
    exceptions = load_exception_ledger(ledger_path)
    return evaluate_architecture(
        project_root,
        config,
        exceptions,
        git_owned_paths(project_root),
        tracked_paths=git_tracked_paths(project_root),
        today=today,
    )


def format_findings(findings: tuple[Finding, ...]) -> str:
    return "\n".join(
        f"{finding.level.upper()} [{finding.rule}] {finding.path}: {finding.message}"
        for finding in sorted(findings)
    )


def render_exception_candidates(
    report: ArchitectureReport,
    config: ArchitectureConfig,
    *,
    today: date | None = None,
) -> str:
    review_by = (today or date.today()) + timedelta(days=config.exception_max_days)
    candidates: list[tuple[str, str, int, str]] = []
    for source in report.sources:
        if source.line_count > config.source_line_hard_limit:
            candidates.append(
                (
                    "source_file_lines",
                    source.path,
                    source.line_count,
                    "Existing source-size debt; split into smaller cohesive modules.",
                )
            )
    for package in report.packages:
        if package.direct_child_count > config.package_direct_child_review:
            candidates.append(
                (
                    "package_direct_children",
                    package.path,
                    package.direct_child_count,
                    "Existing package-fanout debt; reduce direct children.",
                )
            )
    lines = ["version = 1"]
    if not candidates:
        return "version = 1\nexceptions = []\n"
    for rule, path, ceiling, reason in sorted(candidates):
        lines.extend(
            [
                "",
                "[[exceptions]]",
                f"rule = {_toml_basic_string(rule)}",
                f"path = {_toml_basic_string(path)}",
                f"ceiling = {ceiling}",
                f"owner = {_toml_basic_string('architecture')}",
                f"reason = {_toml_basic_string(reason)}",
                f"review_by = {review_by.isoformat()}",
            ]
        )
    return "\n".join(lines) + "\n"


def _validate_exception_against_repository(
    entry: ExceptionEntry,
    *,
    source_by_path: dict[str, SourceFile],
    package_by_path: dict[str, PythonPackage],
    directory_by_path: dict[str, OwnedDirectory],
    config: ArchitectureConfig,
    tracked_paths: frozenset[str],
    today: date,
) -> tuple[Finding, ...]:
    errors: list[Finding] = []
    key = f"{entry.rule}:{entry.path}"
    latest_review = today + timedelta(days=config.exception_max_days)
    if entry.review_by < today:
        errors.append(
            Finding(
                "error",
                "exception_ledger",
                entry.path,
                f"{key} expired on {entry.review_by.isoformat()}",
            )
        )
    elif entry.review_by > latest_review:
        errors.append(
            Finding(
                "error",
                "exception_ledger",
                entry.path,
                f"{key} review date exceeds the {config.exception_max_days}-day maximum",
            )
        )

    if entry.rule in {"source_file_lines", "tracked_generated_source"}:
        source = source_by_path.get(entry.path)
        if source is None:
            errors.append(
                Finding(
                    "error",
                    "exception_ledger",
                    entry.path,
                    f"{key} does not target an owned source file",
                )
            )
        else:
            if source.line_count != entry.ceiling:
                errors.append(
                    Finding(
                        "error",
                        "exception_ledger",
                        entry.path,
                        f"{key} records {entry.ceiling} lines but current count is "
                        f"{source.line_count}",
                    )
                )
            if source.line_count <= config.source_line_hard_limit:
                errors.append(
                    Finding(
                        "error",
                        "exception_ledger",
                        entry.path,
                        f"{key} is resolved at {source.line_count} lines and must be removed",
                    )
                )
            if entry.rule == "tracked_generated_source" and entry.path not in tracked_paths:
                errors.append(
                    Finding(
                        "error",
                        "exception_ledger",
                        entry.path,
                        f"{key} is not a git-tracked source path",
                    )
                )
    elif entry.rule in {"directory_entries", "package_direct_children"}:
        is_directory = entry.rule == "directory_entries"
        target = (directory_by_path if is_directory else package_by_path).get(entry.path)
        target_kind = "directory" if is_directory else "Python package"
        count_kind = "owned immediate entries" if is_directory else "direct children"
        threshold = (
            OWNED_DIRECTORY_ENTRY_LIMIT if is_directory else config.package_direct_child_review
        )
        if target is None:
            errors.append(
                Finding(
                    "error",
                    "exception_ledger",
                    entry.path,
                    f"{key} does not target an owned {target_kind}",
                )
            )
        else:
            count = (
                target.entry_count
                if isinstance(target, OwnedDirectory)
                else target.direct_child_count
            )
            if count != entry.ceiling:
                errors.append(
                    Finding(
                        "error",
                        "exception_ledger",
                        entry.path,
                        f"{key} records {entry.ceiling} {count_kind} but current count is {count}",
                    )
                )
            if count <= threshold:
                errors.append(
                    Finding(
                        "error",
                        "exception_ledger",
                        entry.path,
                        f"{key} is resolved at {count} {count_kind} and must be removed",
                    )
                )
    return tuple(errors)


def _validate_relative_path(
    path: str,
    *,
    field: str,
    require_exact_literal: bool = True,
) -> str:
    if not path or "\\" in path:
        raise ArchitecturePolicyInputError(f"{field} must be a non-empty POSIX path")
    candidate = PurePosixPath(path)
    if candidate.as_posix() == "." or candidate.is_absolute() or path != candidate.as_posix():
        raise ArchitecturePolicyInputError(f"{field} must be a normalized relative POSIX path")
    if any(part in {"", ".", ".."} for part in candidate.parts):
        raise ArchitecturePolicyInputError(f"{field} must not contain empty, '.' or '..' parts")
    if require_exact_literal and any(character in path for character in "*?["):
        raise ArchitecturePolicyInputError(f"{field} must be exact and must not contain globs")
    return candidate.as_posix()


def _toml_basic_string(value: str) -> str:
    escapes = {
        "\b": "\\b",
        "\t": "\\t",
        "\n": "\\n",
        "\f": "\\f",
        "\r": "\\r",
        '"': '\\"',
        "\\": "\\\\",
    }
    encoded = []
    for character in value:
        if character in escapes:
            encoded.append(escapes[character])
            continue
        code_point = ord(character)
        if code_point < 0x20 or code_point == 0x7F:
            encoded.append(f"\\u{code_point:04X}")
            continue
        encoded.append(character)
    return '"' + "".join(encoded) + '"'


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="repository root (defaults to this tool's parent repository)",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="evaluate repository policy")
    action.add_argument(
        "--emit-candidates",
        action="store_true",
        help="print source/Python-package exception candidates; strict directories remain unwaived",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = _build_parser().parse_args(argv)
    project_root = arguments.root.resolve()
    try:
        config = load_architecture_config(project_root)
        owned_paths = git_owned_paths(project_root)
        if arguments.emit_candidates:
            report = evaluate_architecture(project_root, config, (), owned_paths)
            sys.stdout.write(render_exception_candidates(report, config))
            return 0
        exceptions = load_exception_ledger(project_root / config.exception_ledger)
        report = evaluate_architecture(
            project_root,
            config,
            exceptions,
            owned_paths,
            tracked_paths=git_tracked_paths(project_root),
        )
    except ArchitecturePolicyInputError as exc:
        print(f"ERROR [policy_input] {exc}", file=sys.stderr)
        return 2

    if report.warnings:
        print(format_findings(report.warnings), file=sys.stderr)
    if report.errors:
        print(format_findings(report.errors), file=sys.stderr)
        print(
            f"Architecture policy failed: {len(report.directories)} Git-owned directories checked "
            "under strict entry/shape rules; legacy Python-package budgets are separate.",
            file=sys.stderr,
        )
        return 1
    print(
        "Architecture policy passed: "
        f"{len(report.sources)} source files, {len(report.directories)} Git-owned directories, "
        f"{len(report.packages)} legacy Python packages, "
        f"{len(report.warnings)} warning(s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
