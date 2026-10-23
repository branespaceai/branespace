#!/usr/bin/env python3
"""Run the fixed Web Shell production-acceptance procedure.

The public CLI deliberately exposes no browser runner, command injection, or
caller-authored phase evidence.  Fixed repository-owned phase implementations
are the only production path.  Unit tests may replace the private executor.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from branespace.app.runtime.web_shell.installed_core import (  # noqa: E402
    CapturedReleaseFile,
    WebShellReleaseError,
    capture_release_file,
    require_distinct_roles,
)
from tools.compatibility.compatibility_lock import load_compatibility_lock  # noqa: E402
from tools.release_dependency_install import (  # noqa: E402
    qualified_server_smoke_environment,
)
from tools.release_dependency_install.artifacts import (  # noqa: E402
    inspect_core_artifacts,
    validate_core_artifacts_current,
)
from tools.release_foundation.errors import ReleaseValidationError  # noqa: E402
from tools.release_foundation.repository import verify_exact_pinned_worktree  # noqa: E402
from tools.release_foundation.source_coordinates import SourcePin  # noqa: E402
from tools.release_support.build import run_command  # noqa: E402
from tools.release_support.environment import qualified_dev_environment  # noqa: E402
from tools.release_support.identity import (  # noqa: E402
    QUALIFIED_MACHINE,
    QUALIFIED_MACOS_BUILD,
    QUALIFIED_MACOS_VERSION,
)
from tools.release_support.smoke import _create_without_pip_environment  # noqa: E402
from tools.web_shell.acceptance.web_shell_acceptance_aggregate import (  # noqa: E402
    qualification_outcome,
    validated_browser_session_summary,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import (  # noqa: E402
    RESULT_PUBLICATION_PROFILE,
    ROW_IDS,
    WebShellAcceptanceError,
    publish_web_shell_acceptance_result,
    source_pins_from_lock,
    validate_web_shell_acceptance_result_bytes,
)
from tools.web_shell.acceptance.web_shell_acceptance_diagnostics import (  # noqa: E402
    WebShellDiagnosticSession,
    accessibility_signed_review_sessions,
)
from tools.web_shell.accessibility.web_shell_accessibility_coordinates import (  # noqa: E402
    accessibility_review_coordinates,
)
from tools.web_shell.accessibility.web_shell_accessibility_review import (  # noqa: E402
    validate_signed_accessibility_owner_review_bytes,
)
from tools.web_shell.artifact.artifact_workspace import (  # noqa: E402
    web_shell_artifact_workspace,
)
from tools.web_shell.distribution.web_shell_release_target import (  # noqa: E402
    EXPECTED_SAFARI_BUILD,
    EXPECTED_SAFARI_BUNDLE_ID,
    EXPECTED_SAFARI_CHANNEL,
    EXPECTED_SAFARI_PRODUCT,
    EXPECTED_SAFARI_VERSION,
)
from tools.web_shell_acceptance_phases import (  # noqa: E402
    PHASE_IMPLEMENTATIONS,
    AcceptanceContext,
    PhaseExecutor,
    QualificationOutcome,
    WebShellAcceptanceSpec,
)
from tools.web_shell_browser_support.web_shell_browser import (  # noqa: E402
    SafariRuntimeCoordinates,
    WebShellBrowserError,
    capture_safari_runtime_coordinates,
)

WRAPPER_TIMEOUT_SECONDS = 4500


def run_web_shell_acceptance(
    spec: WebShellAcceptanceSpec,
    *,
    _phase_executor: PhaseExecutor | None = None,
) -> Path:
    """Run the exact wrapper under its independent 4500-second deadline."""

    with _wrapper_deadline():
        diagnostics = WebShellDiagnosticSession.open_new(spec.diagnostic_directory)
        try:
            return _run_web_shell_acceptance(
                spec,
                diagnostics=diagnostics,
                _phase_executor=_phase_executor,
            )
        except BaseException as exc:
            diagnostics.record_unhandled_failure(exc)
            raise
        finally:
            diagnostics.close()


def _run_web_shell_acceptance(
    spec: WebShellAcceptanceSpec,
    *,
    diagnostics: WebShellDiagnosticSession,
    _phase_executor: PhaseExecutor | None = None,
) -> Path:
    """Validate exact inputs, run fixed phases, and publish one private result."""

    if type(spec) is not WebShellAcceptanceSpec:
        raise WebShellAcceptanceError("Web Shell acceptance configuration is invalid")
    if spec.result.exists() or spec.result.is_symlink():
        raise WebShellAcceptanceError("Web Shell result publication reuse is forbidden")
    lock = _load_lock(spec.compatibility_lock)
    source_pins = source_pins_from_lock(lock)
    _require_runtime_pin(source_pins, spec.runtime_pin)
    _require_repositories(spec.repositories, source_pins)
    artifact_snapshot = inspect_core_artifacts(
        spec.core_artifact_directory,
        runtime_pin=spec.runtime_pin,
        compatibility_lock=lock,
    )
    core_wheel = _canonical_file(spec.core_wheel, label="Core wheel")
    if core_wheel != artifact_snapshot.wheel:
        raise WebShellAcceptanceError("Web Shell acceptance Core wheel is not exact")
    _canonical_directory(spec.dependency_wheelhouse, label="dependency wheelhouse")
    _canonical_directory(spec.npm_cache, label="npm cache")
    captures = _capture_inputs(spec)
    if captures["core_wheel"].contents != artifact_snapshot.wheel_bytes:
        raise WebShellAcceptanceError("Web Shell acceptance Core wheel changed")
    expected = _require_digest(
        spec.expected_shell_compatibility_sha256,
        label="expected Shell compatibility digest",
    )
    if captures["compatibility_record"].sha256 != expected:
        raise WebShellAcceptanceError("Shell compatibility record digest differs")
    safari = _capture_exact_safari()
    _require_locked_host(lock)
    context = AcceptanceContext(
        spec=spec,
        lock=lock,
        captures=captures,
        artifact_snapshot=artifact_snapshot,
        source_pins=source_pins,
        safari=safari,
        diagnostics=diagnostics,
    )
    executor = _run_fixed_internal_phases if _phase_executor is None else _phase_executor
    with web_shell_artifact_workspace(context) as artifact_workspace:
        qualified_context = replace(context, artifact_workspace=artifact_workspace)
        outcome = executor(qualified_context)
        diagnostic_tree_sha256 = diagnostics.seal_success(outcome.row_evidence_sha256)
        value = _result_value(
            qualified_context,
            outcome,
            diagnostic_tree_sha256=diagnostic_tree_sha256,
        )
        raw = _canonical_result(value)
        validate_core_artifacts_current(
            artifact_snapshot,
            runtime_pin=spec.runtime_pin,
            compatibility_lock=lock,
        )
        _require_repositories(spec.repositories, source_pins)
        _require_captures_current(spec, captures)
        if _capture_exact_safari() != safari:
            raise WebShellAcceptanceError("Safari runtime changed before result publication")
        published = publish_web_shell_acceptance_result(spec.result, value)
        found = capture_release_file(published, role="Web Shell acceptance result")
        if found.contents != raw:
            raise WebShellAcceptanceError("published Web Shell result changed")
        return published


@contextmanager
def _wrapper_deadline() -> Iterator[None]:
    if not hasattr(signal, "setitimer"):
        raise WebShellAcceptanceError("Web Shell wrapper deadline is unavailable")
    previous_handler = signal.getsignal(signal.SIGALRM)

    def expired(_signum: int, _frame: object) -> None:
        raise WebShellAcceptanceError("Web Shell acceptance exceeded its 4500-second deadline")

    try:
        signal.signal(signal.SIGALRM, expired)
        previous_timer = signal.setitimer(signal.ITIMER_REAL, WRAPPER_TIMEOUT_SECONDS)
    except (OSError, ValueError) as exc:
        raise WebShellAcceptanceError("Web Shell wrapper deadline is unavailable") from exc
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, *previous_timer)
        signal.signal(signal.SIGALRM, previous_handler)


def _run_fixed_internal_phases(context: AcceptanceContext) -> QualificationOutcome:
    """Own the fixed phase inventory; production cannot delegate it to a caller."""

    evidence_by_phase: dict[str, Mapping[str, object]] = {}
    row_evidence_sha256: dict[str, str] = {}
    with _installed_core_context(context) as installed_context:
        for name, implementation in PHASE_IMPLEMENTATIONS:
            context.diagnostics.phase_started(name)
            try:
                evidence = implementation(installed_context)
            except BaseException as exc:
                context.diagnostics.phase_failed(name, exc)
                raise
            row_evidence_sha256[name] = context.diagnostics.phase_passed(name, evidence)
            evidence_by_phase[name] = evidence
    return qualification_outcome(
        installed_context,
        evidence_by_phase=evidence_by_phase,
        row_evidence_sha256=row_evidence_sha256,
    )


@contextmanager
def _installed_core_context(context: AcceptanceContext) -> Iterator[AcceptanceContext]:
    with qualified_dev_environment(context.spec.dependency_wheelhouse) as qualified:
        qualified.require_current()
        with tempfile.TemporaryDirectory(prefix="branespace-web-shell-installed-") as raw:
            root = Path(raw).resolve()
            environment = root / "venv"
            _create_without_pip_environment(environment, cwd=root, qualified=qualified)
            expected_python = environment / "bin/python"
            with qualified_server_smoke_environment(
                runtime_pin=context.spec.runtime_pin,
                dependency_wheelhouse=context.spec.dependency_wheelhouse,
                artifact_directory=context.spec.core_artifact_directory,
                python=expected_python,
            ) as installed_python:
                if installed_python != expected_python:
                    raise WebShellAcceptanceError("fresh installed Core returned a foreign Python")
                _reject_bytecode(environment)
                wheel_digest = context.captures["core_wheel"].sha256
                command = (
                    str(installed_python),
                    "-I",
                    "-B",
                    "-c",
                    (
                        "from pathlib import Path;"
                        "from branespace.app.runtime.web_shell.installed_core import "
                        "require_installed_core_matches_wheel;"
                        "wheel=Path(__import__('sys').argv[1]).read_bytes();"
                        "require_installed_core_matches_wheel("
                        "wheel,expected_wheel_sha256=__import__('sys').argv[2],"
                        "distribution_name='branespace')"
                    ),
                    str(context.spec.core_wheel),
                    wheel_digest,
                )
                run_command(
                    command,
                    cwd=root,
                    environment=qualified.environment,
                    timeout_seconds=120,
                )
                _reject_bytecode(environment)
                yield AcceptanceContext(
                    spec=context.spec,
                    lock=context.lock,
                    captures=context.captures,
                    artifact_snapshot=context.artifact_snapshot,
                    source_pins=context.source_pins,
                    safari=context.safari,
                    diagnostics=context.diagnostics,
                    artifact_workspace=context.artifact_workspace,
                    installed_python=installed_python,
                )
                _reject_bytecode(environment)
                qualified.require_current()


def _reject_bytecode(root: Path) -> None:
    for path in root.rglob("*"):
        if path.name == "__pycache__" or path.suffix == ".pyc":
            raise WebShellAcceptanceError("fresh installed Core contains Python bytecode")


def _result_value(
    context: AcceptanceContext,
    outcome: QualificationOutcome,
    *,
    diagnostic_tree_sha256: str,
) -> dict[str, object]:
    if type(outcome) is not QualificationOutcome:
        raise WebShellAcceptanceError("Web Shell phase outcome is invalid")
    if set(outcome.row_evidence_sha256) != set(ROW_IDS):
        raise WebShellAcceptanceError("Web Shell phase inventory is incomplete")
    if outcome.orphan_child_count != 0 or outcome.orphan_listener_count != 0:
        raise WebShellAcceptanceError("Web Shell lifecycle left an orphan")
    rows = {
        row_id: {
            "status": "passed",
            "evidence_sha256": _require_digest(
                outcome.row_evidence_sha256[row_id],
                label=f"{row_id} evidence",
            ),
            "skipped": 0,
        }
        for row_id in ROW_IDS
    }
    browser_session = validated_browser_session_summary(
        outcome.browser_session_summary,
        diagnostic_directory=context.diagnostics.root,
    )
    captures = context.captures
    accessibility_coordinates = accessibility_review_coordinates(context)
    if accessibility_coordinates["artifact_manifest_sha256"] != _require_digest(
        outcome.artifact_manifest_sha256, label="artifact manifest"
    ) or accessibility_coordinates["qualified_build_receipt_sha256"] != _require_digest(
        outcome.qualified_build_receipt_sha256,
        label="qualified build receipt",
    ):
        raise WebShellAcceptanceError(
            "signed accessibility review differs from the qualified build"
        )
    accessibility = validate_signed_accessibility_owner_review_bytes(
        captures["accessibility_review"].contents,
        captures["accessibility_review_signature"].contents,
        expected_coordinates=accessibility_coordinates,
    )
    if accessibility.signature_sha256 != captures["accessibility_review_signature"].sha256:
        raise WebShellAcceptanceError("accessibility review signature digest differs")
    if tuple(dict(session) for session in accessibility.signed_review_sessions) != (
        accessibility_signed_review_sessions(context.diagnostics.root)
    ):
        raise WebShellAcceptanceError("signed accessibility sessions differ from retained evidence")
    value = {
        "schema_id": "branespace.web_shell_acceptance_result.v1",
        "schema_version": 1,
        "status": "passed",
        "inputs": {
            "compatibility_record_sha256": captures["compatibility_record"].sha256,
            "shell_archive_sha256": captures["shell_archive"].sha256,
            "artifact_manifest_sha256": _require_digest(
                outcome.artifact_manifest_sha256,
                label="artifact manifest",
            ),
            "qualified_build_receipt_sha256": _require_digest(
                outcome.qualified_build_receipt_sha256,
                label="qualified build receipt",
            ),
            "core_compatibility_lock_sha256": captures["compatibility_lock"].sha256,
            "core_wheel_sha256": captures["core_wheel"].sha256,
            "integration_contract_sha256": captures["integration_contract"].sha256,
            "accessibility_owner_review_sha256": captures["accessibility_review"].sha256,
            "accessibility_owner_review_signature_sha256": (
                captures["accessibility_review_signature"].sha256
            ),
            "accessibility_probe_source_sha256": accessibility_coordinates[
                "accessibility_probe_source_sha256"
            ],
            "rollback_record_sha256": captures["rollback_record"].sha256,
        },
        "builds": dict(outcome.builds),
        "source_pins": dict(context.source_pins),
        "host": {
            "operating_system": "macos",
            "operating_system_version": QUALIFIED_MACOS_VERSION,
            "operating_system_build": QUALIFIED_MACOS_BUILD,
            "architecture": QUALIFIED_MACHINE,
            "safari": {
                "product": EXPECTED_SAFARI_PRODUCT,
                "channel": EXPECTED_SAFARI_CHANNEL,
                "version": context.safari.safari_version,
                "build": context.safari.safari_build,
                "bundle_identifier": context.safari.safari_bundle_identifier,
                "safari_executable_sha256": context.safari.safari_executable_sha256,
                "safaridriver_version": context.safari.safaridriver_version,
                "safaridriver_binary_sha256": context.safari.safaridriver_binary_sha256,
                "safaridriver_version_output_sha256": (
                    context.safari.safaridriver_version_output_sha256
                ),
                "safari_info_plist_sha256": context.safari.safari_info_plist_sha256,
                "profile": "isolated_webdriver_automation",
                **browser_session,
            },
        },
        "rows": rows,
        "diagnostic_tree_sha256": _require_digest(
            diagnostic_tree_sha256,
            label="diagnostic tree",
        ),
        "privacy_scan_sha256": _require_digest(
            outcome.privacy_scan_sha256,
            label="privacy scan",
        ),
        "lifecycle": {
            "outcome": "clean",
            "orphan_child_count": outcome.orphan_child_count,
            "orphan_listener_count": outcome.orphan_listener_count,
            "evidence_sha256": _require_digest(
                outcome.lifecycle_evidence_sha256,
                label="lifecycle evidence",
            ),
        },
        "publication": {
            "profile_id": RESULT_PUBLICATION_PROFILE,
            "target_preexisting": False,
        },
    }
    validate_web_shell_acceptance_result_bytes(_canonical_result(value))
    return value


def _capture_inputs(spec: WebShellAcceptanceSpec) -> dict[str, CapturedReleaseFile]:
    inputs = {
        "compatibility_lock": spec.compatibility_lock,
        "core_wheel": spec.core_wheel,
        "shell_archive": spec.shell_archive,
        "compatibility_record": spec.shell_compatibility,
        "node_executable": spec.node_executable,
        "npm_cli": spec.npm_cli,
        "integration_contract": spec.integration_contract,
        "accessibility_review": spec.accessibility_review,
        "accessibility_review_signature": spec.accessibility_review_signature,
        "rollback_record": spec.rollback_record,
    }
    try:
        captures = {
            role: capture_release_file(_canonical_file(path, label=role), role=role)
            for role, path in inputs.items()
        }
        require_distinct_roles(captures)
    except WebShellReleaseError as exc:
        raise WebShellAcceptanceError("Web Shell acceptance file inputs are invalid") from exc
    return captures


def _require_captures_current(
    spec: WebShellAcceptanceSpec,
    expected: Mapping[str, CapturedReleaseFile],
) -> None:
    current = _capture_inputs(spec)
    if current != expected:
        raise WebShellAcceptanceError("Web Shell acceptance inputs changed")


def _capture_exact_safari() -> SafariRuntimeCoordinates:
    try:
        coordinates = capture_safari_runtime_coordinates(timeout_seconds=10.0)
    except WebShellBrowserError as exc:
        raise WebShellAcceptanceError("stable Safari runtime is unavailable") from exc
    if (
        coordinates.safari_version != EXPECTED_SAFARI_VERSION
        or coordinates.safari_build != EXPECTED_SAFARI_BUILD
        or coordinates.safari_bundle_identifier != EXPECTED_SAFARI_BUNDLE_ID
    ):
        raise WebShellAcceptanceError("stable Safari runtime is outside the fixed RC target")
    return coordinates


def _load_lock(path: Path) -> Mapping[str, object]:
    try:
        return load_compatibility_lock(_canonical_file(path, label="compatibility lock"))
    except Exception as exc:
        if isinstance(exc, WebShellAcceptanceError):
            raise
        raise WebShellAcceptanceError("Web Shell compatibility lock is invalid") from exc


def _require_runtime_pin(source_pins: Mapping[str, object], runtime_pin: str) -> None:
    core = source_pins.get("core")
    if type(core) is not dict or core.get("commit") != runtime_pin:
        raise WebShellAcceptanceError("Web Shell runtime pin differs from the lock")


def _require_repositories(
    repositories: Mapping[str, Path],
    source_pins: Mapping[str, object],
) -> None:
    role_to_pin = {
        "ollama_provider": "ollama_provider",
        "openai_provider": "openai_provider",
        "public_text_link_filter": "public_text_link_filter",
        "spatial_local_lexical": "spatial_local_lexical",
        "agentic_engine": "agentic_engine",
        "memory": "memory",
        "macos_computer": "macos_computer_resource",
    }
    if set(repositories) != set(role_to_pin):
        raise WebShellAcceptanceError("Web Shell repository-role inventory is invalid")
    verified = set()
    for role, pin_id in role_to_pin.items():
        coordinate = source_pins.get(pin_id)
        try:
            pin = SourcePin.parse(pin_id, coordinate)
            root = pin.repository_root(_canonical_directory(repositories[role], label=role))
            if (root, pin.commit) not in verified:
                verify_exact_pinned_worktree(root, pin.commit, f"Web Shell {role}")
                verified.add((root, pin.commit))
        except ReleaseValidationError as exc:
            raise WebShellAcceptanceError("Web Shell source repository differs") from exc


def _require_locked_host(lock: Mapping[str, object]) -> None:
    expected = {
        "operating_system": "macos",
        "operating_system_version": QUALIFIED_MACOS_VERSION,
        "operating_system_build": QUALIFIED_MACOS_BUILD,
        "architecture": QUALIFIED_MACHINE,
    }
    host = lock.get("qualified_host")
    if type(host) is not dict or any(host.get(key) != value for key, value in expected.items()):
        raise WebShellAcceptanceError("Web Shell host differs from the compatibility lock")


def _canonical_file(path: Path, *, label: str) -> Path:
    if not isinstance(path, Path) or not path.is_absolute():
        raise WebShellAcceptanceError(f"{label} path must be absolute")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise WebShellAcceptanceError(f"{label} is unavailable") from exc
    if resolved != path or path.is_symlink() or not path.is_file():
        raise WebShellAcceptanceError(f"{label} must be a canonical regular file")
    return resolved


def _canonical_directory(path: Path, *, label: str) -> Path:
    if not isinstance(path, Path) or not path.is_absolute():
        raise WebShellAcceptanceError(f"{label} path must be absolute")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise WebShellAcceptanceError(f"{label} is unavailable") from exc
    if resolved != path or path.is_symlink() or not path.is_dir():
        raise WebShellAcceptanceError(f"{label} must be a canonical directory")
    return resolved


def _require_digest(value: object, *, label: str) -> str:
    if (
        type(value) is not str
        or not value.startswith("sha256:")
        or len(value) != 71
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise WebShellAcceptanceError(f"Web Shell {label} digest is invalid")
    return value


def _canonical_result(value: Mapping[str, object]) -> bytes:
    from tools.compatibility.compatibility_primitives import canonical_json_bytes

    return canonical_json_bytes(dict(value))


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-pin", required=True)
    parser.add_argument("--compatibility-lock", required=True, type=Path)
    parser.add_argument("--core-wheel", required=True, type=Path)
    parser.add_argument("--core-artifact-directory", required=True, type=Path)
    parser.add_argument("--dependency-wheelhouse", required=True, type=Path)
    parser.add_argument("--shell-archive", required=True, type=Path)
    parser.add_argument("--shell-compatibility", required=True, type=Path)
    parser.add_argument("--expected-shell-compatibility-sha256", required=True)
    parser.add_argument("--node-executable", required=True, type=Path)
    parser.add_argument("--npm-cli", required=True, type=Path)
    parser.add_argument("--npm-cache", required=True, type=Path)
    parser.add_argument("--integration-contract", required=True, type=Path)
    parser.add_argument("--accessibility-review", required=True, type=Path)
    parser.add_argument("--accessibility-review-signature", required=True, type=Path)
    parser.add_argument("--rollback-record", required=True, type=Path)
    parser.add_argument("--diagnostic-dir", required=True, type=Path)
    parser.add_argument("--ollama-provider-repository", required=True, type=Path)
    parser.add_argument("--openai-provider-repository", required=True, type=Path)
    parser.add_argument("--public-text-link-filter-repository", required=True, type=Path)
    parser.add_argument("--spatial-local-lexical-repository", required=True, type=Path)
    parser.add_argument("--agentic-engine-repository", required=True, type=Path)
    parser.add_argument("--memory-repository", required=True, type=Path)
    parser.add_argument("--macos-computer-repository", required=True, type=Path)
    parser.add_argument("--result", required=True, type=Path)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        result = run_web_shell_acceptance(
            WebShellAcceptanceSpec(
                runtime_pin=args.runtime_pin,
                compatibility_lock=args.compatibility_lock,
                core_wheel=args.core_wheel,
                core_artifact_directory=args.core_artifact_directory,
                dependency_wheelhouse=args.dependency_wheelhouse,
                shell_archive=args.shell_archive,
                shell_compatibility=args.shell_compatibility,
                expected_shell_compatibility_sha256=(args.expected_shell_compatibility_sha256),
                node_executable=args.node_executable,
                npm_cli=args.npm_cli,
                npm_cache=args.npm_cache,
                integration_contract=args.integration_contract,
                accessibility_review=args.accessibility_review,
                accessibility_review_signature=args.accessibility_review_signature,
                rollback_record=args.rollback_record,
                diagnostic_directory=args.diagnostic_dir,
                repositories={
                    "ollama_provider": args.ollama_provider_repository,
                    "openai_provider": args.openai_provider_repository,
                    "public_text_link_filter": args.public_text_link_filter_repository,
                    "spatial_local_lexical": args.spatial_local_lexical_repository,
                    "agentic_engine": args.agentic_engine_repository,
                    "memory": args.memory_repository,
                    "macos_computer": args.macos_computer_repository,
                },
                result=args.result,
            )
        )
    except ReleaseValidationError as exc:
        print(f"Web Shell acceptance error: {exc}", file=sys.stderr)
        return 2
    print(f"Canonical Web Shell acceptance result written to {result}.")
    return 0


__all__ = (
    "AcceptanceContext",
    "QualificationOutcome",
    "ROW_IDS",
    "WRAPPER_TIMEOUT_SECONDS",
    "WebShellAcceptanceSpec",
    "main",
    "run_web_shell_acceptance",
)


if __name__ == "__main__":
    raise SystemExit(main())
