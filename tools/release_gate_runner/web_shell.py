"""Web Shell-specific coordinates, child custody, and result correlations."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.app.runtime.web_shell.installed_core import (
    CapturedReleaseFile,
    WebShellReleaseError,
    capture_release_file,
    require_distinct_roles,
)
from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.release_dependency_install.artifacts import CoreArtifactSnapshot
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_gate_runner.coordinates import (
    RolePaths,
    canonical_regular_file,
    optional_input_directory,
)
from tools.release_gate_runner.execution import DiagnosticDirectory
from tools.web_shell.acceptance.web_shell_acceptance_contract import (
    WebShellAcceptanceError,
    browser_sessions_match_host,
    load_web_shell_acceptance_result,
)
from tools.web_shell.acceptance.web_shell_acceptance_diagnostics import (
    browser_session_summary,
    diagnostic_tree_sha256,
)
from tools.web_shell.accessibility.first_stable_review import review_input_digests
from tools.web_shell.accessibility.web_shell_accessibility_probe_sources import (
    accessibility_probe_source_sha256,
)
from tools.web_shell.distribution.web_shell_input_tree import capture_web_shell_input_tree

WEB_SHELL_GATE_ID = "web_shell_presenter_contract"


@dataclass(frozen=True, slots=True)
class WebShellGateInputs:
    paths: Mapping[str, Path]
    captures: Mapping[str, CapturedReleaseFile]
    expected_compatibility_sha256: str
    npm_cache: Path
    npm_cache_sha256: str

    @property
    def additional_roots(self) -> tuple[Path, ...]:
        return (self.npm_cache,)

    def require_current(self) -> None:
        try:
            current = {
                role: capture_release_file(path, role=f"Web Shell {role}")
                for role, path in self.paths.items()
            }
            require_distinct_roles(current)
        except WebShellReleaseError as exc:
            raise ReleaseValidationError("Web Shell gate inputs changed") from exc
        if current != self.captures or capture_web_shell_input_tree(self.npm_cache) != (
            self.npm_cache_sha256
        ):
            raise ReleaseValidationError("Web Shell gate inputs changed")


@dataclass(frozen=True, slots=True)
class _DiagnosticDirectory:
    path: Path
    identity: tuple[int, int]

    def require_current(self) -> None:
        try:
            status = self.path.lstat()
        except OSError as exc:
            raise ReleaseValidationError("Web Shell diagnostic directory changed") from exc
        if (
            (status.st_dev, status.st_ino) != self.identity
            or not stat.S_ISDIR(status.st_mode)
            or stat.S_ISLNK(status.st_mode)
            or status.st_uid != os.geteuid()
            or stat.S_IMODE(status.st_mode) != 0o700
        ):
            raise ReleaseValidationError("Web Shell diagnostic directory changed")


@dataclass(frozen=True, slots=True)
class WebShellChild:
    inputs: WebShellGateInputs
    result_path: Path
    diagnostics: _DiagnosticDirectory

    def placeholder_kwargs(self) -> dict[str, object]:
        return {
            "web_shell_archive": self.inputs.paths["shell_archive"],
            "web_shell_compatibility": self.inputs.paths["compatibility_record"],
            "expected_web_shell_compatibility_sha256": (self.inputs.expected_compatibility_sha256),
            "node_executable": self.inputs.paths["node_executable"],
            "npm_cli": self.inputs.paths["npm_cli"],
            "npm_cache": self.inputs.npm_cache,
            "web_shell_integration_contract": self.inputs.paths["integration_contract"],
            "accessibility_review": self.inputs.paths["accessibility_review"],
            "accessibility_review_signature": self.inputs.paths.get(
                "accessibility_review_signature"
            ),
            "chrome_history_row": self.inputs.paths.get("chrome_history_row"),
            "expected_chrome_history_row_sha256": (
                self.inputs.captures["chrome_history_row"].sha256
                if "chrome_history_row" in self.inputs.captures
                else None
            ),
            "rollback_record": self.inputs.paths["rollback_record"],
            "web_shell_result": self.result_path,
            "diagnostic_directory": self.diagnostics.path,
        }

    def capture_outputs(
        self,
        *,
        lock: Mapping[str, object],
        artifact_snapshot: CoreArtifactSnapshot | None,
    ) -> WebShellOutputs:
        self.diagnostics.require_current()
        diagnostic_sha256 = diagnostic_tree_sha256(self.diagnostics.path)
        try:
            result = load_web_shell_acceptance_result(self.result_path)
            session_summary = browser_session_summary(self.diagnostics.path)
        except WebShellAcceptanceError as exc:
            raise ReleaseValidationError("Web Shell gate did not produce its exact result") from exc
        _require_result_matches_inputs(
            result[0],
            lock=lock,
            inputs=self.inputs,
            artifact_snapshot=artifact_snapshot,
            diagnostic_tree_sha256=diagnostic_sha256,
            browser_sessions=session_summary,
        )
        try:
            capture = capture_release_file(
                self.result_path,
                role="Web Shell acceptance result",
            )
        except WebShellReleaseError as exc:
            raise ReleaseValidationError("Web Shell result custody failed") from exc
        if capture.contents != result[1]:
            raise ReleaseValidationError("Web Shell result changed after validation")
        return WebShellOutputs(
            result=result,
            capture=capture,
            diagnostic_sha256=diagnostic_sha256,
            diagnostics=self.diagnostics,
        )


@dataclass(frozen=True, slots=True)
class WebShellOutputs:
    result: tuple[Mapping[str, object], bytes]
    capture: CapturedReleaseFile
    diagnostic_sha256: str
    diagnostics: _DiagnosticDirectory

    def require_current(self) -> None:
        try:
            current = capture_release_file(
                self.capture.path,
                role="Web Shell acceptance result",
            )
        except WebShellReleaseError as exc:
            raise ReleaseValidationError("Web Shell result changed") from exc
        if current != self.capture:
            raise ReleaseValidationError("Web Shell result changed")
        self.diagnostics.require_current()
        if diagnostic_tree_sha256(self.diagnostics.path) != self.diagnostic_sha256:
            raise ReleaseValidationError("Web Shell diagnostic evidence changed")


def capture_gate_inputs(
    *,
    gate_id: str,
    web_shell_archive: Path | None,
    web_shell_compatibility: Path | None,
    expected_web_shell_compatibility_sha256: str | None,
    node_executable: Path | None,
    npm_cli: Path | None,
    npm_cache: Path | None,
    web_shell_integration_contract: Path | None,
    accessibility_review: Path | None,
    accessibility_review_signature: Path | None,
    rollback_record: Path | None,
    chrome_history_row: Path | None = None,
    expected_chrome_history_row_sha256: str | None = None,
) -> WebShellGateInputs | None:
    values = {
        "shell_archive": web_shell_archive,
        "compatibility_record": web_shell_compatibility,
        "node_executable": node_executable,
        "npm_cli": npm_cli,
        "integration_contract": web_shell_integration_contract,
        "accessibility_review": accessibility_review,
        "accessibility_review_signature": accessibility_review_signature,
        "rollback_record": rollback_record,
    }
    if (chrome_history_row is None) != (expected_chrome_history_row_sha256 is None):
        raise ReleaseValidationError(
            "Google Chrome history requires its original row and independent digest"
        )
    if chrome_history_row is not None:
        values["chrome_history_row"] = chrome_history_row
    supplied = [*values.values(), expected_web_shell_compatibility_sha256, npm_cache]
    if gate_id != WEB_SHELL_GATE_ID:
        if any(value is not None for value in supplied):
            raise ReleaseValidationError("non-Web-Shell gate received Web Shell inputs")
        return None
    if accessibility_review_signature is None:
        del values["accessibility_review_signature"]
        supplied = [*values.values(), expected_web_shell_compatibility_sha256, npm_cache]
    if any(value is None for value in supplied):
        raise ReleaseValidationError("Web Shell gate inputs are incomplete")
    assert all(isinstance(value, Path) for value in values.values())
    assert isinstance(npm_cache, Path)
    assert isinstance(expected_web_shell_compatibility_sha256, str)
    paths = {
        role: canonical_regular_file(path, label=f"Web Shell {role}")
        for role, path in values.items()
        if isinstance(path, Path)
    }
    cache = optional_input_directory(npm_cache, label="Web Shell npm cache")
    assert cache is not None
    try:
        captures = {
            role: capture_release_file(path, role=f"Web Shell {role}")
            for role, path in paths.items()
        }
        require_distinct_roles(captures)
    except WebShellReleaseError as exc:
        raise ReleaseValidationError("Web Shell gate file inputs are invalid") from exc
    expected = _digest(
        expected_web_shell_compatibility_sha256,
        label="expected compatibility digest",
    )
    if captures["compatibility_record"].sha256 != expected:
        raise ReleaseValidationError("Web Shell compatibility record digest differs")
    if chrome_history_row is not None and (
        captures["chrome_history_row"].sha256
        != _digest(expected_chrome_history_row_sha256, label="Google Chrome history digest")
        or len(captures["chrome_history_row"].contents) > 65536
    ):
        raise ReleaseValidationError("Google Chrome history input differs")
    return WebShellGateInputs(
        paths=paths,
        captures=captures,
        expected_compatibility_sha256=expected,
        npm_cache=cache,
        npm_cache_sha256=capture_web_shell_input_tree(cache),
    )


def require_gate_alignment(gate_id: str, inputs: WebShellGateInputs | None) -> None:
    if (gate_id == WEB_SHELL_GATE_ID) != (inputs is not None):
        raise ReleaseValidationError("direct gate Web Shell inputs are not exact")


def execution_role_names(gate_id: str) -> tuple[str, ...] | None:
    if gate_id != WEB_SHELL_GATE_ID:
        return None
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


def materialized_roles(
    roles: RolePaths,
    materialized: Mapping[str, tuple[Path, str]],
) -> RolePaths:
    return replace(
        roles,
        core_runtime=materialized["core_runtime"][0],
        ollama_provider=materialized["ollama_provider"][0],
        openai_provider=materialized["openai_provider"][0],
        public_text_link_filter=materialized["public_text_link_filter"][0],
        spatial_local_lexical=materialized["spatial_local_lexical"][0],
        agentic_engine=materialized["agentic_engine"][0],
        memory=materialized["memory"][0],
        macos_computer=materialized["macos_computer"][0],
    )


def prepare_child(
    inputs: WebShellGateInputs | None,
    *,
    home: Path,
    diagnostics: DiagnosticDirectory,
) -> WebShellChild | None:
    if inputs is None:
        return None
    result_path = home / "web-shell-acceptance-result.json"
    if result_path.exists() or result_path.is_symlink():
        raise ReleaseValidationError("Web Shell result path was reused")
    return WebShellChild(
        inputs=inputs,
        result_path=result_path,
        diagnostics=_create_diagnostic_directory(diagnostics),
    )


def _require_result_matches_inputs(
    result: Mapping[str, object],
    *,
    lock: Mapping[str, object],
    inputs: WebShellGateInputs,
    artifact_snapshot: CoreArtifactSnapshot | None,
    diagnostic_tree_sha256: str,
    browser_sessions: Mapping[str, object],
) -> None:
    if artifact_snapshot is None:
        raise ReleaseValidationError("Web Shell result has no exact Core artifacts")
    digests = result.get("inputs")
    if type(digests) is not dict:
        raise ReleaseValidationError("Web Shell result input tuple is invalid")
    expected = {
        "compatibility_record_sha256": inputs.captures["compatibility_record"].sha256,
        "shell_archive_sha256": inputs.captures["shell_archive"].sha256,
        "core_compatibility_lock_sha256": (
            f"sha256:{hashlib.sha256(canonical_json_bytes(lock)).hexdigest()}"
        ),
        "core_wheel_sha256": (
            f"sha256:{hashlib.sha256(artifact_snapshot.wheel_bytes).hexdigest()}"
        ),
        "integration_contract_sha256": inputs.captures["integration_contract"].sha256,
        **review_input_digests(lock, inputs.captures),
        "accessibility_probe_source_sha256": accessibility_probe_source_sha256(
            Path(__file__).resolve().parents[2]
        ),
        "rollback_record_sha256": inputs.captures["rollback_record"].sha256,
    }
    if any(digests.get(name) != digest for name, digest in expected.items()):
        raise ReleaseValidationError("Web Shell result differs from outer gate inputs")
    if result.get("source_pins") != lock.get("source_pins"):
        raise ReleaseValidationError("Web Shell result source pins differ from the lock")
    if result.get("diagnostic_tree_sha256") != diagnostic_tree_sha256:
        raise ReleaseValidationError("Web Shell result differs from diagnostic evidence")
    chrome = inputs.captures.get("chrome_history_row")
    if (
        chrome is not None
        and result["rows"]["history_and_attachments"]["evidence_sha256"] != chrome.sha256
    ):
        raise ReleaseValidationError(
            "Web Shell differs from the selected original Google Chrome row"
        )
    if not browser_sessions_match_host(result.get("host"), browser_sessions):
        raise ReleaseValidationError("Web Shell result differs from browser-session evidence")


def _create_diagnostic_directory(
    diagnostics: DiagnosticDirectory,
) -> _DiagnosticDirectory:
    diagnostics.require_current()
    name = "web_shell_presenter_contract.cases"
    try:
        os.mkdir(name, mode=0o700, dir_fd=diagnostics.descriptor)
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(name, flags, dir_fd=diagnostics.descriptor)
        try:
            opened = os.fstat(descriptor)
            named = os.stat(name, dir_fd=diagnostics.descriptor, follow_symlinks=False)
            if (
                (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)
                or not stat.S_ISDIR(opened.st_mode)
                or opened.st_uid != os.geteuid()
                or stat.S_IMODE(opened.st_mode) != 0o700
            ):
                raise ReleaseValidationError("Web Shell diagnostic directory is unsafe")
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.fsync(diagnostics.descriptor)
    except FileExistsError as exc:
        raise ReleaseValidationError(
            "Web Shell diagnostic directory publication reuse is forbidden"
        ) from exc
    except OSError as exc:
        raise ReleaseValidationError("Web Shell diagnostic directory is unavailable") from exc
    return _DiagnosticDirectory(
        path=diagnostics.root / name,
        identity=(named.st_dev, named.st_ino),
    )


def _digest(value: object, *, label: str) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise ReleaseValidationError(f"Web Shell {label} is invalid")
    return value


__all__ = (
    "WEB_SHELL_GATE_ID",
    "WebShellChild",
    "WebShellGateInputs",
    "WebShellOutputs",
    "capture_gate_inputs",
    "execution_role_names",
    "materialized_roles",
    "prepare_child",
    "require_gate_alignment",
)
