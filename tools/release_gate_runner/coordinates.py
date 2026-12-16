"""Pinned direct-gate coordinates, placeholders, and repository state."""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
    ACCEPTANCE_PROCEDURES_SOURCE_PATH,
    CompatibilityLockError,
    canonical_json_bytes,
    load_acceptance_procedures,
    load_compatibility_lock,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_foundation.source_coordinates import SourcePin
from tools.release_support.identity import BuildProfile
from tools.repository.repository_paths import REPOSITORY_ROOT

LOCK_ROLE_BY_WORKING_ROLE = {
    "core_runtime": "core",
    "ollama_provider": "ollama_provider",
    "openai_provider": "openai_provider",
    "public_text_link_filter": "public_text_link_filter",
    "spatial_local_lexical": "spatial_local_lexical",
    "agentic_engine": "agentic_engine",
    "memory": "memory",
    "macos_computer": "macos_computer_resource",
}

PROCEDURE_REGISTRY = REPOSITORY_ROOT / ACCEPTANCE_PROCEDURES_SOURCE_PATH
FINAL_GATE_ID = "pre_closeout_clean_source_worktrees"
TEST_TIER_GATES = frozenset({"core_non_live_test_suite", "test_tier_inventory"})
MAX_INPUT_BYTES = 1024 * 1024
MAX_DIRECT_GATE_TIMEOUT_SECONDS = 21_600

_GATE_ID_PATTERN = re.compile(r"[a-z0-9_]+")
_GIT_COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}")
_PLACEHOLDER_PATTERN = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_ALLOWED_PLACEHOLDERS = frozenset(
    {
        "runtime_python",
        "external_python",
        "installed_python",
        "runtime_pin",
        "compatibility_lock",
        "dependency_wheelhouse",
        "artifact_directory",
        "verified_rebuild_directory",
        "evidence_directory",
        "diagnostic_directory",
        "core_runtime",
        "release_tool",
        "ollama_provider_repository",
        "openai_provider_repository",
        "public_text_link_filter_repository",
        "spatial_local_lexical_repository",
        "agentic_engine_repository",
        "memory_repository",
        "macos_computer_repository",
        "core_wheel",
        "web_shell_archive",
        "web_shell_compatibility",
        "expected_web_shell_compatibility_sha256",
        "node_executable",
        "npm_cli",
        "npm_cache",
        "web_shell_integration_contract",
        "accessibility_review",
        "accessibility_review_signature",
        "chrome_history_row",
        "expected_chrome_history_row_sha256",
        "rollback_record",
        "web_shell_result",
    }
)
_FORBIDDEN_TOKENS = frozenset({"&&", "||", ";", "|", "<", ">", "&"})
_FORBIDDEN_FRAGMENTS = ("&&", "||", ";", "|", "<", ">", "&", "`", "$(", "\0")
_ZERO_SKIP_TEST_SELECTOR_PATTERN = re.compile(r"tests(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
_ZERO_SKIP_RUNNER_NAME = "release_zero_skip_unittest.py"
_REPOSITORY_VERIFY_ARGUMENTS = (
    "-I",
    "-B",
    "scripts/verify.py",
    "--installed-core",
)


@dataclass(frozen=True, slots=True)
class InputSnapshot:
    lock: Mapping[str, object] = field(repr=False)
    lock_bytes: bytes = field(repr=False)
    procedures: Mapping[str, object] = field(repr=False)
    procedure_bytes: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class RolePaths:
    core_runtime: Path
    ollama_provider: Path
    openai_provider: Path
    public_text_link_filter: Path
    spatial_local_lexical: Path
    agentic_engine: Path
    memory: Path
    macos_computer: Path

    def for_working_role(self, role: str) -> Path:
        values = {
            "core_runtime": self.core_runtime,
            "ollama_provider": self.ollama_provider,
            "openai_provider": self.openai_provider,
            "public_text_link_filter": self.public_text_link_filter,
            "spatial_local_lexical": self.spatial_local_lexical,
            "agentic_engine": self.agentic_engine,
            "memory": self.memory,
            "macos_computer": self.macos_computer,
        }
        try:
            return values[role]
        except KeyError as exc:
            raise ReleaseValidationError(
                "direct gate has an unsupported working-directory role"
            ) from exc

    def pinned_roles(
        self,
        *,
        gate_id: str,
        working_role: str,
        final_gate: bool,
    ) -> tuple[str, ...]:
        if final_gate or gate_id in TEST_TIER_GATES:
            return (
                "core_runtime",
                "ollama_provider",
                "openai_provider",
                "public_text_link_filter",
                "spatial_local_lexical",
                "agentic_engine",
                "memory",
                "macos_computer",
            )
        if gate_id == "agentic_engine_test_suite":
            return (
                "core_runtime",
                "agentic_engine",
                "openai_provider",
                "ollama_provider",
            )
        if gate_id == "plugin_boundaries":
            return (
                "core_runtime",
                "public_text_link_filter",
                "spatial_local_lexical",
            )
        if gate_id == "web_shell_presenter_contract":
            return (
                "core_runtime",
                "ollama_provider",
                "openai_provider",
                "public_text_link_filter",
                "spatial_local_lexical",
                "agentic_engine",
                "memory",
                "macos_computer",
            )
        if working_role == "core_runtime":
            return ("core_runtime",)
        return ("core_runtime", working_role)


def load_input_snapshot(lock_path: Path) -> InputSnapshot:
    lock_before = read_stable_regular_file(lock_path, label="compatibility lock")
    registry_before = read_stable_regular_file(
        PROCEDURE_REGISTRY,
        label="acceptance procedure registry",
    )
    try:
        lock = load_compatibility_lock(lock_path)
        if (
            required_mapping(lock, "release").get("support_envelope")
            != BuildProfile.ORIGINAL.envelope
        ):
            raise ReleaseValidationError("direct gates require the first-stable support envelope")
        procedures = load_acceptance_procedures(PROCEDURE_REGISTRY)
    except (CompatibilityLockError, OSError) as exc:
        raise ReleaseValidationError("direct gate release inputs are invalid") from exc
    lock_bytes = canonical_json_bytes(lock)
    procedure_bytes = canonical_json_bytes(procedures)
    if lock_before != lock_bytes or registry_before != procedure_bytes:
        raise ReleaseValidationError("direct gate release inputs changed while loading")
    documents = required_mapping(lock, "operator_documents")
    coordinate = required_mapping(documents, "acceptance_procedure_registry")
    if coordinate.get("bundle_path") != ACCEPTANCE_PROCEDURES_BUNDLE_PATH or coordinate.get(
        "sha256"
    ) != digest(procedure_bytes):
        raise ReleaseValidationError(
            "acceptance procedure registry does not match the compatibility lock"
        )
    if (
        read_stable_regular_file(lock_path, label="compatibility lock") != lock_bytes
        or read_stable_regular_file(
            PROCEDURE_REGISTRY,
            label="acceptance procedure registry",
        )
        != procedure_bytes
    ):
        raise ReleaseValidationError("direct gate release inputs changed while loading")
    return InputSnapshot(lock, lock_bytes, procedures, procedure_bytes)


def direct_procedure(
    procedures: Mapping[str, object],
    gate_id: str,
) -> Mapping[str, object]:
    values = required_mapping(procedures, "procedures")
    procedure = required_mapping(values, gate_id)
    if (
        procedure.get("details_kind") not in {"generic", "web_shell"}
        or procedure.get("evidence_source") != "direct"
    ):
        raise ReleaseValidationError("gate is not owned by the direct evidence runner")
    procedure_timeout(procedure)
    return procedure


def procedure_timeout(procedure: Mapping[str, object]) -> int:
    timeout = procedure.get("timeout_seconds")
    if type(timeout) is not int or not 1 <= timeout <= MAX_DIRECT_GATE_TIMEOUT_SECONDS:
        raise ReleaseValidationError("direct gate has no valid registry-owned timeout")
    return timeout


def require_runtime_pin(lock: Mapping[str, object], runtime_pin: str) -> None:
    pins = required_mapping(lock, "source_pins")
    core = required_mapping(pins, "core")
    if core.get("commit") != runtime_pin:
        raise ReleaseValidationError("Core runtime pin does not match the compatibility lock")


def role_paths(
    *,
    ollama_provider_repository: Path,
    openai_provider_repository: Path,
    public_text_link_filter_repository: Path,
    spatial_local_lexical_repository: Path,
    agentic_engine_repository: Path,
    memory_repository: Path,
    macos_computer_repository: Path,
) -> RolePaths:
    roles = RolePaths(
        core_runtime=REPOSITORY_ROOT.resolve(strict=True),
        ollama_provider=canonical_directory(
            ollama_provider_repository,
            label="Ollama provider repository",
        ),
        openai_provider=canonical_directory(
            openai_provider_repository,
            label="OpenAI provider repository",
        ),
        public_text_link_filter=canonical_directory(
            public_text_link_filter_repository,
            label="public-text link-filter repository",
        ),
        spatial_local_lexical=canonical_directory(
            spatial_local_lexical_repository,
            label="spatial local-lexical repository",
        ),
        agentic_engine=canonical_directory(
            agentic_engine_repository,
            label="Agentic Engine repository",
        ),
        memory=canonical_directory(memory_repository, label="Memory repository"),
        macos_computer=canonical_directory(
            macos_computer_repository,
            label="macOS computer repository",
        ),
    )
    values = (
        roles.core_runtime,
        roles.ollama_provider,
        roles.openai_provider,
        roles.public_text_link_filter,
        roles.spatial_local_lexical,
        roles.agentic_engine,
        roles.memory,
        roles.macos_computer,
    )
    if len(set(values)) != len(values):
        raise ReleaseValidationError("direct gate repository roles must be distinct")
    return roles


def require_repositories_current(
    roles: RolePaths,
    *,
    lock: Mapping[str, object],
    runtime_pin: str,
    role_names: Sequence[str],
    environment: Mapping[str, str],
) -> None:
    pins = required_mapping(lock, "source_pins")
    verified = set()
    for role in role_names:
        lock_role = LOCK_ROLE_BY_WORKING_ROLE.get(role)
        if lock_role is None:
            raise ReleaseValidationError("direct gate repository role is invalid")
        pin = required_mapping(pins, lock_role)
        coordinate = SourcePin.parse(lock_role, pin)
        expected = coordinate.commit
        if role == "core_runtime" and expected != runtime_pin:
            raise ReleaseValidationError("Core runtime pin does not match the compatibility lock")
        root = coordinate.repository_root(roles.for_working_role(role))
        if (root, expected) not in verified:
            require_repository_pin(root, expected=expected, environment=environment)
            verified.add((root, expected))


def require_repository_pin(
    repository: Path,
    *,
    expected: str,
    environment: Mapping[str, str],
) -> None:
    del environment
    verify_exact_pinned_worktree(repository, expected, "direct gate repository")


def render_command(
    command_template: str,
    *,
    placeholders: Mapping[str, str | None],
    expected_python: Path,
) -> tuple[str, ...]:
    if "\n" in command_template or "\r" in command_template:
        raise ReleaseValidationError("direct gate command template is malformed")
    try:
        tokens = shlex.split(command_template, posix=True)
    except ValueError as exc:
        raise ReleaseValidationError("direct gate command template is malformed") from exc
    if not tokens:
        raise ReleaseValidationError("direct gate command template is empty")
    arguments: list[str] = []
    for token in tokens:
        if token in _FORBIDDEN_TOKENS or any(item in token for item in _FORBIDDEN_FRAGMENTS):
            raise ReleaseValidationError("direct gate command contains a shell operator")
        match = _PLACEHOLDER_PATTERN.fullmatch(token)
        if match is None:
            if "{" in token or "}" in token:
                raise ReleaseValidationError("direct gate command placeholder is not a whole token")
            arguments.append(token)
            continue
        name = match.group(1)
        if name not in _ALLOWED_PLACEHOLDERS:
            raise ReleaseValidationError("direct gate command contains an unknown placeholder")
        value = placeholders.get(name)
        if value is None or not value:
            raise ReleaseValidationError("direct gate command requires an unavailable placeholder")
        arguments.append(value)
    if arguments[0] != str(expected_python):
        raise ReleaseValidationError("direct gate Python command is not exact and bytecode-free")
    release_tool_positions = tuple(
        index
        for index, argument in enumerate(arguments)
        if argument == "tools/core_release/release.py"
        or argument.endswith("/tools/core_release/release.py")
    )
    zero_skip_positions = tuple(
        index
        for index, argument in enumerate(arguments)
        if argument == f"tools/core_release/{_ZERO_SKIP_RUNNER_NAME}"
        or argument.endswith(f"/tools/core_release/{_ZERO_SKIP_RUNNER_NAME}")
    )
    if tuple(arguments[1:]) == _REPOSITORY_VERIFY_ARGUMENTS:
        pass
    elif zero_skip_positions:
        if not _valid_zero_skip_command(
            arguments,
            positions=zero_skip_positions,
        ):
            raise ReleaseValidationError(
                "direct zero-skip command must use exact installed-Core isolation"
            )
    elif release_tool_positions:
        if release_tool_positions != (4,) or arguments[1:4] != ["-I", "-S", "-B"]:
            raise ReleaseValidationError(
                "direct release authority command must use exact -I -S -B isolation"
            )
    elif len(arguments) < 2 or arguments[1] != "-B":
        raise ReleaseValidationError("direct gate Python command is not exact and bytecode-free")
    if len(arguments) >= 4 and arguments[2:4] == ["-m", "ruff"] and "--no-cache" not in arguments:
        raise ReleaseValidationError("direct Ruff gate must disable its cache")
    return tuple(arguments)


def _valid_zero_skip_command(
    arguments: Sequence[str],
    *,
    positions: Sequence[int],
) -> bool:
    if (
        tuple(positions) != (3,)
        or len(arguments) < 7
        or tuple(arguments[1:5])
        != (
            "-I",
            "-B",
            f"tools/core_release/{_ZERO_SKIP_RUNNER_NAME}",
            "--expected-tests",
        )
    ):
        return False
    expected_tests = arguments[5]
    selectors = arguments[6:]
    return (
        expected_tests.isdecimal()
        and str(int(expected_tests)) == expected_tests
        and 1 <= int(expected_tests) <= 10_000
        and len(selectors) == len(set(selectors))
        and all(_ZERO_SKIP_TEST_SELECTOR_PATTERN.fullmatch(value) for value in selectors)
    )


def uses_installed_python(command_template: str) -> bool:
    """Return whether an exact procedure selects runner-owned installed Core."""

    try:
        arguments = shlex.split(command_template, posix=True)
    except ValueError as exc:
        raise ReleaseValidationError("direct gate command template is malformed") from exc
    return bool(arguments) and arguments[0] == "{installed_python}"


def placeholder_values(
    *,
    roles: RolePaths,
    compatibility_lock: Path,
    dependency_wheelhouse: Path,
    evidence_directory: Path,
    diagnostic_directory: Path | None = None,
    runtime_pin: str,
    runtime_python: Path,
    external_python: Path,
    installed_python: Path | None,
    artifact_directory: Path | None,
    verified_rebuild_directory: Path | None,
    core_wheel: Path | None = None,
    web_shell_archive: Path | None = None,
    web_shell_compatibility: Path | None = None,
    expected_web_shell_compatibility_sha256: str | None = None,
    node_executable: Path | None = None,
    npm_cli: Path | None = None,
    npm_cache: Path | None = None,
    web_shell_integration_contract: Path | None = None,
    accessibility_review: Path | None = None,
    accessibility_review_signature: Path | None = None,
    chrome_history_row: Path | None = None,
    expected_chrome_history_row_sha256: str | None = None,
    rollback_record: Path | None = None,
    web_shell_result: Path | None = None,
) -> Mapping[str, str | None]:
    return {
        "runtime_python": str(runtime_python),
        "external_python": str(external_python),
        "installed_python": None if installed_python is None else str(installed_python),
        "runtime_pin": runtime_pin,
        "compatibility_lock": str(compatibility_lock),
        "dependency_wheelhouse": str(dependency_wheelhouse),
        "artifact_directory": None if artifact_directory is None else str(artifact_directory),
        "verified_rebuild_directory": (
            None if verified_rebuild_directory is None else str(verified_rebuild_directory)
        ),
        "evidence_directory": str(evidence_directory),
        "diagnostic_directory": (
            None if diagnostic_directory is None else str(diagnostic_directory)
        ),
        "core_runtime": str(roles.core_runtime),
        "release_tool": str(roles.core_runtime / "tools/core_release/release.py"),
        "ollama_provider_repository": str(roles.ollama_provider),
        "openai_provider_repository": str(roles.openai_provider),
        "public_text_link_filter_repository": str(roles.public_text_link_filter),
        "spatial_local_lexical_repository": str(roles.spatial_local_lexical),
        "agentic_engine_repository": str(roles.agentic_engine),
        "memory_repository": str(roles.memory),
        "macos_computer_repository": str(roles.macos_computer),
        "core_wheel": None if core_wheel is None else str(core_wheel),
        "web_shell_archive": (None if web_shell_archive is None else str(web_shell_archive)),
        "web_shell_compatibility": (
            None if web_shell_compatibility is None else str(web_shell_compatibility)
        ),
        "expected_web_shell_compatibility_sha256": (expected_web_shell_compatibility_sha256),
        "node_executable": None if node_executable is None else str(node_executable),
        "npm_cli": None if npm_cli is None else str(npm_cli),
        "npm_cache": None if npm_cache is None else str(npm_cache),
        "web_shell_integration_contract": (
            None if web_shell_integration_contract is None else str(web_shell_integration_contract)
        ),
        "accessibility_review": (
            None if accessibility_review is None else str(accessibility_review)
        ),
        "accessibility_review_signature": (
            None if accessibility_review_signature is None else str(accessibility_review_signature)
        ),
        "chrome_history_row": None if chrome_history_row is None else str(chrome_history_row),
        "expected_chrome_history_row_sha256": expected_chrome_history_row_sha256,
        "rollback_record": None if rollback_record is None else str(rollback_record),
        "web_shell_result": None if web_shell_result is None else str(web_shell_result),
    }


def canonical_regular_file(path: Path, *, label: str) -> Path:
    expanded = path.expanduser()
    try:
        before = expanded.lstat()
        resolved = expanded.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        raise ReleaseValidationError(f"{label} must be a regular non-symlink file")
    return resolved


def canonical_directory(path: Path, *, label: str) -> Path:
    expanded = path.expanduser()
    try:
        before = expanded.lstat()
        resolved = expanded.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISDIR(before.st_mode):
        raise ReleaseValidationError(f"{label} must be a canonical directory")
    return resolved


def optional_input_directory(path: Path | None, *, label: str) -> Path | None:
    if path is None:
        return None
    return canonical_directory(path, label=label)


def optional_new_directory(path: Path | None, *, label: str) -> Path | None:
    if path is None:
        return None
    expanded = path.expanduser().absolute()
    if expanded.exists() or expanded.is_symlink():
        raise ReleaseValidationError(f"{label} must not already exist")
    try:
        parent = expanded.parent.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} parent is unavailable") from exc
    if expanded.parent != parent or expanded.name in {"", ".", ".."}:
        raise ReleaseValidationError(f"{label} must be canonical")
    return expanded


def read_stable_regular_file(path: Path, *, label: str) -> bytes:
    descriptor = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_size > MAX_INPUT_BYTES
        ):
            raise ReleaseValidationError(f"{label} is unsafe")
        contents = os.pread(descriptor, MAX_INPUT_BYTES + 1, 0)
        after = os.fstat(descriptor)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if _status_snapshot(before) != _status_snapshot(after) or len(contents) != before.st_size:
        raise ReleaseValidationError(f"{label} changed while reading")
    return contents


def require_gate_id(gate_id: str) -> None:
    if type(gate_id) is not str or _GATE_ID_PATTERN.fullmatch(gate_id) is None:
        raise ReleaseValidationError("direct gate id is invalid")


def required_mapping(values: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = values.get(key)
    if not isinstance(value, Mapping):
        raise ReleaseValidationError(f"direct gate {key} is invalid")
    return value


def required_string(values: Mapping[str, object], key: str) -> str:
    value = values.get(key)
    if type(value) is not str or not value:
        raise ReleaseValidationError(f"direct gate {key} is invalid")
    return value


def digest(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


def _status_snapshot(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
    )


__all__ = [
    "FINAL_GATE_ID",
    "InputSnapshot",
    "RolePaths",
    "canonical_regular_file",
    "digest",
    "direct_procedure",
    "load_input_snapshot",
    "optional_input_directory",
    "optional_new_directory",
    "placeholder_values",
    "procedure_timeout",
    "render_command",
    "require_gate_id",
    "require_repository_pin",
    "require_repositories_current",
    "require_runtime_pin",
    "required_string",
    "role_paths",
    "uses_installed_python",
]
