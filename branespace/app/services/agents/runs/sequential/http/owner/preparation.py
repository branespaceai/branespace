"""Authority-verified HTTP preparation entrypoints for ADR-123 sequential Runs."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.sequential.preparation.initial.preparation import (
    _CONVERSATION_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
    _GENERIC_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
    _prepare_sequential_run,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalHttpSequentialRunPreparationResult,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _http_unavailable_result,
    _local_http_surface,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeOperationScope,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

__all__ = (
    "prepare_memory_bound_local_http_sequential_run",
    "prepare_memory_disabled_local_http_sequential_run",
)


def prepare_memory_disabled_local_http_sequential_run(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    vault: SecretVault,
    verified_authority_scope: str,
    shell_origin: str | None,
    presenter_registry: InMemoryWebShellPresenterRegistry | None,
    presenter_session_id: str | None,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    resource_reference: str,
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    request_payload: Any,
) -> LocalHttpSequentialRunPreparationResult:
    """Prepare one authority-verified Memory-disabled HTTP challenge."""

    try:
        surface = _local_http_surface(
            verified_authority_scope=verified_authority_scope,
            shell_origin=shell_origin,
            presenter_registry=presenter_registry,
            presenter_session_id=presenter_session_id,
            computer_predicates=computer_predicates,
        )
    except Exception:
        return _http_unavailable_result()
    result = _prepare_sequential_run(
        surface=surface,
        request_profile_family=_GENERIC_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        runtime_scope=runtime_scope,
        vault=vault,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        memory_selectors=None,
        resource_reference=resource_reference,
        computer_cwd=computer_cwd,
        computer_predicates=computer_predicates,
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=delegation_lifetime_seconds,
        request_payload=request_payload,
    )
    if type(result) is not LocalHttpSequentialRunPreparationResult:
        raise RuntimeError("local HTTP preparation returned the wrong surface result.")
    return result


def prepare_memory_bound_local_http_sequential_run(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    vault: SecretVault,
    verified_authority_scope: str,
    shell_origin: str | None,
    presenter_registry: InMemoryWebShellPresenterRegistry | None,
    presenter_session_id: str | None,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    memory_recall_provider_id: str,
    memory_observe_provider_id: str,
    memory_scope_id: str,
    resource_reference: str,
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    request_payload: Any,
) -> LocalHttpSequentialRunPreparationResult:
    """Prepare one authority-verified correlated-Memory HTTP challenge."""

    try:
        surface = _local_http_surface(
            verified_authority_scope=verified_authority_scope,
            shell_origin=shell_origin,
            presenter_registry=presenter_registry,
            presenter_session_id=presenter_session_id,
            computer_predicates=computer_predicates,
        )
    except Exception:
        return _http_unavailable_result()
    result = _prepare_sequential_run(
        surface=surface,
        request_profile_family=_GENERIC_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        runtime_scope=runtime_scope,
        vault=vault,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        memory_selectors=(
            memory_recall_provider_id,
            memory_observe_provider_id,
            memory_scope_id,
        ),
        resource_reference=resource_reference,
        computer_cwd=computer_cwd,
        computer_predicates=computer_predicates,
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=delegation_lifetime_seconds,
        request_payload=request_payload,
    )
    if type(result) is not LocalHttpSequentialRunPreparationResult:
        raise RuntimeError("local HTTP preparation returned the wrong surface result.")
    return result


def _prepare_conversation_local_http_sequential_run(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    vault: SecretVault,
    verified_authority_scope: str,
    shell_origin: str,
    presenter_registry: InMemoryWebShellPresenterRegistry,
    presenter_session_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    memory_selectors: tuple[object, object, object] | None,
    resource_reference: str,
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    request_payload: Any,
    contextual_artifact_inputs: tuple[Mapping[str, Any], ...],
    native_tool_selectors: tuple[
        tuple[object, object, object] | None,
        tuple[object, object, object] | None,
    ]
    | None,
) -> LocalHttpSequentialRunPreparationResult:
    """Prepare one session-owned conversation request through its private route."""

    try:
        surface = _local_http_surface(
            verified_authority_scope=verified_authority_scope,
            shell_origin=shell_origin,
            presenter_registry=presenter_registry,
            presenter_session_id=presenter_session_id,
            computer_predicates=computer_predicates,
        )
    except Exception:
        return _http_unavailable_result()
    result = _prepare_sequential_run(
        surface=surface,
        request_profile_family=_CONVERSATION_SEQUENTIAL_REQUEST_PROFILE_FAMILY,
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        runtime_scope=runtime_scope,
        vault=vault,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        memory_selectors=memory_selectors,
        resource_reference=resource_reference,
        computer_cwd=computer_cwd,
        computer_predicates=computer_predicates,
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=delegation_lifetime_seconds,
        request_payload=request_payload,
        contextual_artifact_inputs=contextual_artifact_inputs,
        native_tool_selectors=native_tool_selectors,
    )
    if type(result) is not LocalHttpSequentialRunPreparationResult:
        raise RuntimeError("local HTTP preparation returned the wrong surface result.")
    return result
