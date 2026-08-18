"""Authoritative execution and evidence publication for direct generic gates."""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from tools.release_dependency_install.artifacts import (
    CoreArtifactSnapshot,
    inspect_core_artifacts,
    validate_core_artifacts_current,
)
from tools.release_foundation.loopback_http import request_loopback_json
from tools.release_foundation.python_environment import (
    LockedWheelhouseSnapshot,
    inspect_locked_wheelhouse,
    require_isolated_release_interpreter,
)
from tools.release_gate_runner.coordinates import (
    FINAL_GATE_ID,
    InputSnapshot,
    RolePaths,
    canonical_regular_file,
    direct_procedure,
    load_input_snapshot,
    optional_input_directory,
    optional_new_directory,
    placeholder_values,
    procedure_timeout,
    read_stable_regular_file,
    render_command,
    require_gate_id,
    require_repositories_current,
    require_repository_pin,
    require_runtime_pin,
    required_string,
    role_paths,
    uses_installed_python,
)
from tools.release_gate_runner.execution import (
    DiagnosticDirectory,
    authenticate_python,
    private_diagnostic_directory,
    private_gate_home,
    run_gate_process,
    sanitized_environment,
)
from tools.release_gate_runner.materialization import materialize_pinned_checkout
from tools.release_gate_runner.publication import (
    FinalInventory,
    direct_evidence_bytes,
    load_final_inventory,
    open_private_evidence_directory,
    pending_name_for,
    publish_record,
    recover_existing_record,
    require_directory_current,
    target_name_for,
    validate_direct_contents,
)
from tools.release_support.environment import qualified_dev_environment
from tools.release_support.external_tests import (
    AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER,
    AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER_ENV,
    qualified_artifact_dev_environment,
)
from tools.release_support.identity import (
    DEV_LOCK,
    DEV_LOCK_SHA256,
    DEV_LOCKED_VERSIONS,
    GIT_COMMIT_PATTERN,
    ReleaseValidationError,
)


def run_direct_acceptance_gate(
    *,
    gate_id: str,
    compatibility_lock: Path,
    evidence_directory: Path,
    diagnostic_directory: Path,
    dependency_wheelhouse: Path,
    runtime_pin: str,
    runtime_python: Path,
    external_python: Path,
    agentic_engine_repository: Path,
    memory_repository: Path,
    macos_computer_repository: Path,
    artifact_directory: Path | None = None,
    verified_rebuild_directory: Path | None = None,
) -> Path:
    """Run one R/L-pinned direct generic gate and publish its canonical evidence."""

    require_isolated_release_interpreter(context="direct acceptance gate authority")
    require_gate_id(gate_id)
    if not dependency_wheelhouse.is_absolute():
        raise ReleaseValidationError("direct gate dependency wheelhouse must be absolute")
    if GIT_COMMIT_PATTERN.fullmatch(runtime_pin) is None:
        raise ReleaseValidationError("direct gate requires an exact lowercase Core pin")
    lock_path = canonical_regular_file(compatibility_lock, label="compatibility lock")
    roles = role_paths(
        agentic_engine_repository=agentic_engine_repository,
        memory_repository=memory_repository,
        macos_computer_repository=macos_computer_repository,
    )
    artifact_path = optional_input_directory(artifact_directory, label="artifact directory")
    rebuild_path = optional_new_directory(
        verified_rebuild_directory,
        label="verified rebuild directory",
    )
    root, directory_descriptor = open_private_evidence_directory(evidence_directory)
    try:
        with (
            private_diagnostic_directory(diagnostic_directory) as diagnostics,
            private_gate_home() as home,
        ):
            environment = sanitized_environment(home)
            return _run_with_custody(
                gate_id=gate_id,
                lock_path=lock_path,
                root=root,
                directory_descriptor=directory_descriptor,
                diagnostics=diagnostics,
                dependency_wheelhouse=dependency_wheelhouse,
                runtime_pin=runtime_pin,
                runtime_python=runtime_python,
                external_python=external_python,
                roles=roles,
                artifact_directory=artifact_path,
                verified_rebuild_directory=rebuild_path,
                environment=environment,
            )
    finally:
        os.close(directory_descriptor)


def _run_with_custody(
    *,
    gate_id: str,
    lock_path: Path,
    root: Path,
    directory_descriptor: int,
    diagnostics: DiagnosticDirectory,
    dependency_wheelhouse: Path,
    runtime_pin: str,
    runtime_python: Path,
    external_python: Path,
    roles: RolePaths,
    artifact_directory: Path | None,
    verified_rebuild_directory: Path | None,
    environment: Mapping[str, str],
) -> Path:
    require_directory_current(root, directory_descriptor)
    diagnostics.require_current()
    initial = load_input_snapshot(lock_path)
    procedure = direct_procedure(initial.procedures, gate_id)
    require_runtime_pin(initial.lock, runtime_pin)
    command_template = required_string(procedure, "command_template")
    requires_installed_core = uses_installed_python(command_template)
    _require_optional_placeholder_exact(
        command_template,
        name="artifact_directory",
        value=artifact_directory,
        implicitly_required=requires_installed_core,
    )
    _require_optional_placeholder_exact(
        command_template,
        name="verified_rebuild_directory",
        value=verified_rebuild_directory,
    )
    artifact_snapshot = (
        inspect_core_artifacts(
            artifact_directory,
            runtime_pin=runtime_pin,
            compatibility_lock=initial.lock,
        )
        if artifact_directory is not None
        else None
    )
    dependency_lock_bytes = _dependency_lock_bytes(initial.lock)
    wheelhouse_snapshot = inspect_locked_wheelhouse(
        dependency_wheelhouse,
        dependency_lock_bytes,
        include_bundled_pip=True,
    )
    runtime_executable = _require_python_current(
        runtime_python,
        lock=initial.lock,
        environment=environment,
        dependency_wheelhouse=dependency_wheelhouse,
        dependency_lock_bytes=dependency_lock_bytes,
        wheelhouse_snapshot=wheelhouse_snapshot,
    )
    external_executable = external_python.expanduser().absolute()
    if external_executable != runtime_executable:
        raise ReleaseValidationError("direct gates require one authenticated release Python")
    _require_distinct_input_roots(
        roles=roles,
        evidence_directory=root,
        diagnostic_directory=diagnostics.root,
        dependency_wheelhouse=wheelhouse_snapshot.root,
        python_environment=runtime_executable.parent.parent,
        compatibility_lock=lock_path,
        artifact_directory=artifact_directory,
        verified_rebuild_directory=verified_rebuild_directory,
    )
    working_role = required_string(procedure, "working_directory_role")
    working_directory = roles.for_working_role(working_role)
    process_environment = _gate_process_environment(
        environment,
        roles=roles,
        working_role=working_role,
    )
    pinned_roles = roles.pinned_roles(
        working_role=working_role,
        final_gate=gate_id == FINAL_GATE_ID,
    )
    require_repositories_current(
        roles,
        lock=initial.lock,
        runtime_pin=runtime_pin,
        role_names=pinned_roles,
        environment=environment,
    )
    final_inventory = _current_final_inventory(
        directory_descriptor,
        gate_id=gate_id,
        lock=initial.lock,
        procedures=initial.procedures,
    )

    def require_recovery_current(allowed_final_names: frozenset[str]) -> None:
        diagnostics.require_current()
        _require_inputs_current(
            root,
            directory_descriptor,
            allowed_final_names=allowed_final_names,
            lock_path=lock_path,
            initial=initial,
            roles=roles,
            runtime_pin=runtime_pin,
            pinned_roles=pinned_roles,
            environment=environment,
            final_inventory=final_inventory,
            artifact_snapshot=artifact_snapshot,
        )
        _require_python_current(
            runtime_executable,
            lock=initial.lock,
            environment=environment,
            dependency_wheelhouse=dependency_wheelhouse,
            dependency_lock_bytes=dependency_lock_bytes,
            wheelhouse_snapshot=wheelhouse_snapshot,
        )

    recovered = recover_existing_record(
        root,
        directory_descriptor,
        gate_id=gate_id,
        lock=initial.lock,
        procedures=initial.procedures,
        final_inventory=final_inventory,
        require_current=require_recovery_current,
    )
    if recovered is not None:
        diagnostics.require_current()
        _require_inputs_current(
            root,
            directory_descriptor,
            allowed_final_names=frozenset({target_name_for(gate_id)}),
            lock_path=lock_path,
            initial=initial,
            roles=roles,
            runtime_pin=runtime_pin,
            pinned_roles=pinned_roles,
            environment=environment,
            final_inventory=final_inventory,
            artifact_snapshot=artifact_snapshot,
        )
        _require_python_current(
            runtime_executable,
            lock=initial.lock,
            environment=environment,
            dependency_wheelhouse=dependency_wheelhouse,
            dependency_lock_bytes=dependency_lock_bytes,
            wheelhouse_snapshot=wheelhouse_snapshot,
        )
        return recovered
    if final_inventory is not None:
        final_inventory = load_final_inventory(
            directory_descriptor,
            lock=initial.lock,
            procedures=initial.procedures,
        )
    execution_pin: str | None = None
    if gate_id != FINAL_GATE_ID:
        execution_pin = _locked_role_commit(initial.lock, working_role)
        working_directory = materialize_pinned_checkout(
            working_directory,
            expected_commit=execution_pin,
            role=working_role,
            workspace=Path(environment["HOME"]),
            environment=environment,
        )
    with ExitStack() as installed_stack:
        installed_environment = None
        installed_executable: Path | None = None
        if requires_installed_core:
            if artifact_directory is None:
                raise ReleaseValidationError("installed-Core direct gate has no artifact directory")
            qualified = installed_stack.enter_context(
                qualified_dev_environment(dependency_wheelhouse)
            )
            if qualified.python != runtime_executable:
                raise ReleaseValidationError(
                    "installed-Core direct gate has a foreign authority Python"
                )
            installed_environment = installed_stack.enter_context(
                qualified_artifact_dev_environment(
                    runtime_pin=runtime_pin,
                    dependency_wheelhouse=dependency_wheelhouse,
                    artifact_directory=artifact_directory,
                    root=Path(environment["HOME"]),
                    qualified=qualified,
                )
            )
            installed_executable = installed_environment.python
        expected_executable = installed_executable or (
            runtime_executable if working_role == "core_runtime" else external_executable
        )
        arguments = render_command(
            command_template,
            placeholders=placeholder_values(
                roles=roles,
                compatibility_lock=lock_path,
                dependency_wheelhouse=dependency_wheelhouse,
                evidence_directory=root,
                runtime_pin=runtime_pin,
                runtime_python=runtime_executable,
                external_python=external_executable,
                installed_python=installed_executable,
                artifact_directory=artifact_directory,
                verified_rebuild_directory=verified_rebuild_directory,
            ),
            expected_python=expected_executable,
        )
        _apply_agentic_engine_contention_policy(
            gate_id=gate_id,
            lock=initial.lock,
            environment=process_environment,
        )
        if artifact_snapshot is not None:
            validate_core_artifacts_current(
                artifact_snapshot,
                runtime_pin=runtime_pin,
                compatibility_lock=initial.lock,
            )
        started_at_utc = _utc_now()
        run_gate_process(
            arguments,
            cwd=working_directory,
            environment=process_environment,
            timeout_seconds=procedure_timeout(procedure),
            gate_id=gate_id,
            diagnostics=diagnostics,
        )
        completed_at_utc = _utc_now()
        diagnostics.require_current()
        if installed_environment is not None:
            installed_environment.require_current()
        _require_inputs_current(
            root,
            directory_descriptor,
            allowed_final_names=frozenset(),
            lock_path=lock_path,
            initial=initial,
            roles=roles,
            runtime_pin=runtime_pin,
            pinned_roles=pinned_roles,
            environment=environment,
            final_inventory=final_inventory,
            execution_repository=working_directory if execution_pin is not None else None,
            execution_pin=execution_pin,
            artifact_snapshot=artifact_snapshot,
        )
        _require_python_current(
            runtime_executable,
            lock=initial.lock,
            environment=environment,
            dependency_wheelhouse=dependency_wheelhouse,
            dependency_lock_bytes=dependency_lock_bytes,
            wheelhouse_snapshot=wheelhouse_snapshot,
        )
        contents = direct_evidence_bytes(
            gate_id=gate_id,
            procedure=procedure,
            lock=initial.lock,
            started_at_utc=started_at_utc,
            completed_at_utc=completed_at_utc,
            final_inventory=final_inventory,
        )
        validate_direct_contents(
            contents,
            gate_id=gate_id,
            lock=initial.lock,
            procedures=initial.procedures,
            final_inventory=final_inventory,
        )

    def require_current(allowed_final_names: frozenset[str]) -> None:
        diagnostics.require_current()
        if installed_environment is not None:
            installed_environment.require_current()
        _require_inputs_current(
            root,
            directory_descriptor,
            allowed_final_names=allowed_final_names,
            lock_path=lock_path,
            initial=initial,
            roles=roles,
            runtime_pin=runtime_pin,
            pinned_roles=pinned_roles,
            environment=environment,
            final_inventory=final_inventory,
            execution_repository=working_directory if execution_pin is not None else None,
            execution_pin=execution_pin,
            artifact_snapshot=artifact_snapshot,
        )
        _require_python_current(
            runtime_executable,
            lock=initial.lock,
            environment=environment,
            dependency_wheelhouse=dependency_wheelhouse,
            dependency_lock_bytes=dependency_lock_bytes,
            wheelhouse_snapshot=wheelhouse_snapshot,
        )

    require_current(frozenset())
    return publish_record(
        root,
        directory_descriptor,
        gate_id=gate_id,
        contents=contents,
        lock=initial.lock,
        procedures=initial.procedures,
        final_inventory=final_inventory,
        require_current=require_current,
    )


def _require_inputs_current(
    root: Path,
    directory_descriptor: int,
    *,
    allowed_final_names: frozenset[str],
    lock_path: Path,
    initial: InputSnapshot,
    roles: RolePaths,
    runtime_pin: str,
    pinned_roles: Sequence[str],
    environment: Mapping[str, str],
    final_inventory: FinalInventory | None,
    execution_repository: Path | None = None,
    execution_pin: str | None = None,
    artifact_snapshot: CoreArtifactSnapshot | None = None,
) -> None:
    require_directory_current(root, directory_descriptor)
    current = load_input_snapshot(lock_path)
    if (
        current.lock_bytes != initial.lock_bytes
        or current.procedure_bytes != initial.procedure_bytes
    ):
        raise ReleaseValidationError("direct gate inputs changed before publication")
    require_repositories_current(
        roles,
        lock=current.lock,
        runtime_pin=runtime_pin,
        role_names=pinned_roles,
        environment=environment,
    )
    if final_inventory is not None:
        current_inventory = load_final_inventory(
            directory_descriptor,
            lock=current.lock,
            procedures=current.procedures,
            allowed_final_names=allowed_final_names,
        )
        if current_inventory != final_inventory:
            raise ReleaseValidationError("pre-closeout evidence changed before publication")
    if execution_repository is not None and execution_pin is not None:
        require_repository_pin(
            execution_repository,
            expected=execution_pin,
            environment=environment,
        )
    if artifact_snapshot is not None:
        validate_core_artifacts_current(
            artifact_snapshot,
            runtime_pin=runtime_pin,
            compatibility_lock=current.lock,
        )


def _current_final_inventory(
    directory_descriptor: int,
    *,
    gate_id: str,
    lock: Mapping[str, object],
    procedures: Mapping[str, object],
) -> FinalInventory | None:
    if gate_id != FINAL_GATE_ID:
        return None
    names = frozenset(os.listdir(directory_descriptor))
    final_names = frozenset(
        name for name in (target_name_for(gate_id), pending_name_for(gate_id)) if name in names
    )
    return load_final_inventory(
        directory_descriptor,
        lock=lock,
        procedures=procedures,
        allowed_final_names=final_names,
    )


def _dependency_lock_bytes(lock: Mapping[str, object]) -> bytes:
    contents = read_stable_regular_file(DEV_LOCK, label="development dependency lock")
    found = hashlib.sha256(contents).hexdigest()
    if found != DEV_LOCK_SHA256:
        raise ReleaseValidationError("development dependency lock differs from immutable R")
    dependency_locks = lock.get("dependency_locks")
    record = (
        dependency_locks.get("dev_macos_arm64_py314")
        if isinstance(dependency_locks, Mapping)
        else None
    )
    if (
        not isinstance(record, Mapping)
        or record.get("bundle_path") != ("locks/pylock.dev-macos-arm64-py314.toml")
        or record.get("sha256") != f"sha256:{found}"
    ):
        raise ReleaseValidationError("development dependency lock does not match final L")
    return contents


def _require_python_current(
    path: Path,
    *,
    lock: Mapping[str, object],
    environment: Mapping[str, str],
    dependency_wheelhouse: Path,
    dependency_lock_bytes: bytes,
    wheelhouse_snapshot: LockedWheelhouseSnapshot,
) -> Path:
    if _dependency_lock_bytes(lock) != dependency_lock_bytes:
        raise ReleaseValidationError("development dependency lock changed during direct gate")
    return authenticate_python(
        path,
        lock=lock,
        environment=environment,
        require_current_runtime=True,
        expected_distributions=DEV_LOCKED_VERSIONS,
        dependency_wheelhouse=dependency_wheelhouse,
        dependency_lock_bytes=dependency_lock_bytes,
        locked_wheelhouse=wheelhouse_snapshot,
    )


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _locked_role_commit(lock: Mapping[str, object], working_role: str) -> str:
    source_pins = lock.get("source_pins")
    role_names = {
        "core_runtime": "core",
        "agentic_engine": "agentic_engine",
        "memory": "memory",
        "macos_computer": "macos_computer_resource",
    }
    lock_role = role_names.get(working_role)
    if not isinstance(source_pins, Mapping) or lock_role is None:
        raise ReleaseValidationError("direct gate working role has no locked source pin")
    coordinate = source_pins.get(lock_role)
    commit = coordinate.get("commit") if isinstance(coordinate, Mapping) else None
    if type(commit) is not str or GIT_COMMIT_PATTERN.fullmatch(commit) is None:
        raise ReleaseValidationError("direct gate working role source pin is invalid")
    return commit


def _gate_process_environment(
    environment: Mapping[str, str],
    *,
    roles: RolePaths,
    working_role: str,
) -> dict[str, str]:
    process_environment = dict(environment)
    process_environment.pop("BRANESPACE_CORE_ROOT", None)
    process_environment.pop("BRANESPACE_REPO", None)
    if working_role != "core_runtime":
        core_runtime = str(roles.core_runtime)
        process_environment["BRANESPACE_CORE_ROOT"] = core_runtime
        process_environment["BRANESPACE_REPO"] = core_runtime
    return process_environment


def _apply_agentic_engine_contention_policy(
    *,
    gate_id: str,
    lock: Mapping[str, object],
    environment: dict[str, str],
) -> None:
    if gate_id != "agentic_engine_test_suite":
        return
    ollama = lock.get("ollama")
    base_url = ollama.get("base_url") if isinstance(ollama, Mapping) else None
    try:
        capture = request_loopback_json(
            base_url,
            "/api/ps",
            timeout_seconds=2,
            maximum_bytes=64 * 1024,
        )
    except ReleaseValidationError, TypeError:
        print(
            "warning: local Ollama model residency could not be inspected; "
            "for stable Agentic Engine test performance, run with no local LLM "
            "workloads",
            file=sys.stderr,
            flush=True,
        )
        return
    value = capture.value
    models = value.get("models") if type(value) is dict else None
    if type(models) is not list or any(type(model) is not dict for model in models):
        print(
            "warning: local Ollama model residency response was invalid; "
            "for stable Agentic Engine test performance, run with no local LLM "
            "workloads",
            file=sys.stderr,
            flush=True,
        )
        return
    if not models:
        return
    environment[AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER_ENV] = str(
        AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER
    )
    print(
        "warning: Ollama reports one or more models loaded in local memory; "
        "host contention may slow Agentic Engine tests. For stable performance, "
        "run with no local LLM workloads. Continuing with the fixed 5x internal "
        "test timeout multiplier; loaded models do not prove active inference",
        file=sys.stderr,
        flush=True,
    )


def _require_optional_placeholder_exact(
    command_template: str,
    *,
    name: str,
    value: Path | None,
    implicitly_required: bool = False,
) -> None:
    referenced = f"{{{name}}}" in command_template or implicitly_required
    if referenced != (value is not None):
        raise ReleaseValidationError("direct gate optional placeholder input is not exact")


def _require_distinct_input_roots(
    *,
    roles: RolePaths,
    evidence_directory: Path,
    diagnostic_directory: Path,
    dependency_wheelhouse: Path,
    python_environment: Path,
    compatibility_lock: Path,
    artifact_directory: Path | None,
    verified_rebuild_directory: Path | None,
) -> None:
    repositories = (
        roles.core_runtime,
        roles.agentic_engine,
        roles.memory,
        roles.macos_computer,
    )
    roots = [
        evidence_directory,
        diagnostic_directory,
        dependency_wheelhouse,
        python_environment,
    ]
    roots.extend(path for path in (artifact_directory, verified_rebuild_directory) if path)
    if any(
        compatibility_lock == repository or repository in compatibility_lock.parents
        for repository in repositories
    ):
        raise ReleaseValidationError("direct gate compatibility lock must be outside source trees")
    if any(compatibility_lock == root or root in compatibility_lock.parents for root in roots):
        raise ReleaseValidationError("direct gate compatibility lock must be outside gate roots")
    all_roots = (*repositories, *roots)
    for index, left in enumerate(all_roots):
        for right in all_roots[index + 1 :]:
            if left == right or left in right.parents or right in left.parents:
                raise ReleaseValidationError("direct gate inputs and outputs must not overlap")


__all__ = ["run_direct_acceptance_gate"]
