"""Authoritative execution and evidence publication for direct generic gates."""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import replace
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
    TEST_TIER_GATES,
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
from tools.release_gate_runner.source_custody import (
    locked_role_source,
    require_execution_repositories_current,
    require_optional_placeholder_exact,
    tier_fixture_repository_id,
)
from tools.release_gate_runner.source_custody import (
    require_distinct_input_roots as _require_distinct_input_roots,
)
from tools.release_gate_runner.web_shell import (
    WEB_SHELL_GATE_ID,
    WebShellGateInputs,
    capture_gate_inputs,
)
from tools.release_gate_runner.web_shell import (
    execution_role_names as web_shell_execution_role_names,
)
from tools.release_gate_runner.web_shell import (
    materialized_roles as web_shell_materialized_roles,
)
from tools.release_gate_runner.web_shell import (
    prepare_child as prepare_web_shell_child,
)
from tools.release_gate_runner.web_shell import (
    require_gate_alignment as require_web_shell_gate_alignment,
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
from tools.web_shell.accessibility.first_stable_review import deferred_review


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
    ollama_provider_repository: Path,
    openai_provider_repository: Path,
    public_text_link_filter_repository: Path,
    spatial_local_lexical_repository: Path,
    agentic_engine_repository: Path,
    memory_repository: Path,
    macos_computer_repository: Path,
    artifact_directory: Path | None = None,
    verified_rebuild_directory: Path | None = None,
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
        ollama_provider_repository=ollama_provider_repository,
        openai_provider_repository=openai_provider_repository,
        public_text_link_filter_repository=public_text_link_filter_repository,
        spatial_local_lexical_repository=spatial_local_lexical_repository,
        agentic_engine_repository=agentic_engine_repository,
        memory_repository=memory_repository,
        macos_computer_repository=macos_computer_repository,
    )
    artifact_path = optional_input_directory(artifact_directory, label="artifact directory")
    rebuild_path = optional_new_directory(
        verified_rebuild_directory,
        label="verified rebuild directory",
    )
    web_shell_inputs = capture_gate_inputs(
        gate_id=gate_id,
        web_shell_archive=web_shell_archive,
        web_shell_compatibility=web_shell_compatibility,
        expected_web_shell_compatibility_sha256=(expected_web_shell_compatibility_sha256),
        node_executable=node_executable,
        npm_cli=npm_cli,
        npm_cache=npm_cache,
        web_shell_integration_contract=web_shell_integration_contract,
        accessibility_review=accessibility_review,
        accessibility_review_signature=accessibility_review_signature,
        chrome_history_row=chrome_history_row,
        expected_chrome_history_row_sha256=expected_chrome_history_row_sha256,
        rollback_record=rollback_record,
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
                web_shell_inputs=web_shell_inputs,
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
    web_shell_inputs: WebShellGateInputs | None,
    environment: Mapping[str, str],
) -> Path:
    require_directory_current(root, directory_descriptor)
    diagnostics.require_current()
    initial = load_input_snapshot(lock_path)
    procedure = direct_procedure(initial.procedures, gate_id)
    require_runtime_pin(initial.lock, runtime_pin)
    command_template = required_string(procedure, "command_template")
    requires_installed_core = uses_installed_python(command_template)
    require_optional_placeholder_exact(
        command_template,
        name="artifact_directory",
        value=artifact_directory,
        implicitly_required=requires_installed_core,
    )
    require_optional_placeholder_exact(
        command_template,
        name="verified_rebuild_directory",
        value=verified_rebuild_directory,
    )
    require_web_shell_gate_alignment(gate_id, web_shell_inputs)
    if web_shell_inputs is not None:
        expect_signature = "{accessibility_review_signature}" in command_template
        if expect_signature != ("accessibility_review_signature" in web_shell_inputs.captures):
            raise ReleaseValidationError(
                "Web Shell review inputs differ from the selected procedure"
            )
        if ("{chrome_history_row}" in command_template) != (
            "chrome_history_row" in web_shell_inputs.captures
        ):
            raise ReleaseValidationError(
                "Google Chrome history input differs from the selected procedure"
            )
        if not expect_signature:
            deferred_review(initial.lock, web_shell_inputs.captures)
    artifact_snapshot = (
        inspect_core_artifacts(
            artifact_directory,
            runtime_pin=runtime_pin,
            compatibility_lock=initial.lock,
        )
        if artifact_directory is not None
        else None
    )
    if gate_id == WEB_SHELL_GATE_ID and artifact_snapshot is None:
        raise ReleaseValidationError("Web Shell acceptance requires exact Core artifacts")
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
        lock=initial.lock,
        evidence_directory=root,
        diagnostic_directory=diagnostics.root,
        dependency_wheelhouse=wheelhouse_snapshot.root,
        python_environment=runtime_executable.parent.parent,
        compatibility_lock=lock_path,
        artifact_directory=artifact_directory,
        verified_rebuild_directory=verified_rebuild_directory,
        additional_roots=(web_shell_inputs.additional_roots if web_shell_inputs else ()),
    )
    working_role = required_string(procedure, "working_directory_role")
    working_directory = roles.for_working_role(working_role)
    process_environment = _gate_process_environment(
        environment,
        gate_id=gate_id,
        roles=roles,
        working_role=working_role,
    )
    pinned_roles = roles.pinned_roles(
        gate_id=gate_id,
        working_role=working_role,
        final_gate=gate_id == FINAL_GATE_ID,
    )
    tier_fixture = tier_fixture_repository_id(initial.lock) if gate_id in TEST_TIER_GATES else None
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
            web_shell_inputs=web_shell_inputs,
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
            web_shell_inputs=web_shell_inputs,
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
    execution_repositories: tuple[tuple[Path, str], ...] = ()
    execution_roles = roles
    if gate_id != FINAL_GATE_ID:
        if tier_fixture is not None:
            execution_role_names = ("core_runtime", "agentic_engine")
        elif gate_id == "plugin_boundaries":
            execution_role_names = (
                "core_runtime",
                "public_text_link_filter",
                "spatial_local_lexical",
            )
        elif gate_id == "agentic_engine_test_suite":
            execution_role_names = (
                "agentic_engine",
                "openai_provider",
                "ollama_provider",
            )
        elif web_shell_execution_role_names(gate_id) is not None:
            execution_role_names = web_shell_execution_role_names(gate_id)
            assert execution_role_names is not None
        else:
            execution_role_names = (working_role,)
        materialized: dict[str, tuple[Path, str]] = {}
        checkouts: dict[tuple[Path, str], Path] = {}
        for role_name in execution_role_names:
            coordinate = locked_role_source(initial.lock, role_name)
            source = coordinate.repository_root(roles.for_working_role(role_name))
            key = (source, coordinate.commit)
            if key not in checkouts:
                checkouts[key] = materialize_pinned_checkout(
                    source,
                    expected_commit=coordinate.commit,
                    role=tier_fixture
                    if tier_fixture and role_name == "agentic_engine"
                    else role_name,
                    workspace=Path(environment["HOME"]),
                    environment=environment,
                )
            project = checkouts[key] / coordinate.source_subpath
            materialized[role_name] = (project, coordinate.commit)
        execution_repositories = tuple(
            (checkout, commit) for (_source, commit), checkout in checkouts.items()
        )
        require_execution_repositories_current(
            execution_repositories,
            environment=environment,
        )
        working_directory = materialized[working_role][0]
        if gate_id == "plugin_boundaries":
            execution_roles = replace(
                roles,
                core_runtime=materialized["core_runtime"][0],
                public_text_link_filter=materialized["public_text_link_filter"][0],
                spatial_local_lexical=materialized["spatial_local_lexical"][0],
            )
        elif gate_id == "agentic_engine_test_suite":
            execution_roles = replace(
                roles,
                agentic_engine=materialized["agentic_engine"][0],
                openai_provider=materialized["openai_provider"][0],
                ollama_provider=materialized["ollama_provider"][0],
            )
        elif gate_id == WEB_SHELL_GATE_ID:
            execution_roles = web_shell_materialized_roles(roles, materialized)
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
        web_shell_child = prepare_web_shell_child(
            web_shell_inputs,
            home=Path(environment["HOME"]),
            diagnostics=diagnostics,
        )
        arguments = render_command(
            command_template,
            placeholders=placeholder_values(
                roles=execution_roles,
                compatibility_lock=lock_path,
                dependency_wheelhouse=dependency_wheelhouse,
                evidence_directory=root,
                runtime_pin=runtime_pin,
                runtime_python=runtime_executable,
                external_python=external_executable,
                installed_python=installed_executable,
                artifact_directory=artifact_directory,
                verified_rebuild_directory=verified_rebuild_directory,
                core_wheel=(artifact_snapshot.wheel if artifact_snapshot else None),
                **(web_shell_child.placeholder_kwargs() if web_shell_child is not None else {}),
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
            execution_repositories=execution_repositories,
            artifact_snapshot=artifact_snapshot,
            web_shell_inputs=web_shell_inputs,
        )
        _require_python_current(
            runtime_executable,
            lock=initial.lock,
            environment=environment,
            dependency_wheelhouse=dependency_wheelhouse,
            dependency_lock_bytes=dependency_lock_bytes,
            wheelhouse_snapshot=wheelhouse_snapshot,
        )
        web_shell_outputs = (
            web_shell_child.capture_outputs(
                lock=initial.lock,
                artifact_snapshot=artifact_snapshot,
            )
            if web_shell_child is not None
            else None
        )
        contents = direct_evidence_bytes(
            gate_id=gate_id,
            procedure=procedure,
            lock=initial.lock,
            started_at_utc=started_at_utc,
            completed_at_utc=completed_at_utc,
            final_inventory=final_inventory,
            web_shell_result=(web_shell_outputs.result if web_shell_outputs else None),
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
            execution_repositories=execution_repositories,
            artifact_snapshot=artifact_snapshot,
            web_shell_inputs=web_shell_inputs,
        )
        _require_python_current(
            runtime_executable,
            lock=initial.lock,
            environment=environment,
            dependency_wheelhouse=dependency_wheelhouse,
            dependency_lock_bytes=dependency_lock_bytes,
            wheelhouse_snapshot=wheelhouse_snapshot,
        )
        if web_shell_outputs is not None:
            web_shell_outputs.require_current()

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
    execution_repositories: Sequence[tuple[Path, str]] = (),
    artifact_snapshot: CoreArtifactSnapshot | None = None,
    web_shell_inputs: WebShellGateInputs | None = None,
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
    require_execution_repositories_current(
        execution_repositories,
        environment=environment,
    )
    if artifact_snapshot is not None:
        validate_core_artifacts_current(
            artifact_snapshot,
            runtime_pin=runtime_pin,
            compatibility_lock=current.lock,
        )
    if web_shell_inputs is not None:
        web_shell_inputs.require_current()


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


def _gate_process_environment(
    environment: Mapping[str, str],
    *,
    gate_id: str,
    roles: RolePaths,
    working_role: str,
) -> dict[str, str]:
    process_environment = dict(environment)
    for name in (
        "BRANESPACE_CORE_COMMIT",
        "BRANESPACE_CORE_ROOT",
        "BRANESPACE_REPO",
        "PYTHONHOME",
        "PYTHONPATH",
    ):
        process_environment.pop(name, None)
    repository_owned_verifiers = {
        "agentic_engine_test_suite",
        "macos_computer_test_suite",
        "memory_test_suite",
        "ollama_provider_test_suite",
        "openai_provider_test_suite",
    }
    if gate_id not in repository_owned_verifiers and working_role not in {
        "core_runtime",
        "ollama_provider",
        "openai_provider",
    }:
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


__all__ = ["run_direct_acceptance_gate"]
