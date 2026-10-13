from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.agents.runs.memory_aware.dtos import (
    MemoryAwareAgentRunProfilePlan,
)
from branespace.app.services.agents.runs.memory_aware.profile_preparation import (
    _prepare_agent_run_memory_aware_profile,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    current_runtime_loading_result,
)
from branespace.app.services.memory.operation_authority.authority_commands import (
    AUTHORITY_GRANT_FAILED_REASON,
    AUTHORITY_REVOKE_FAILED_REASON,
    MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
    MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
    MemoryOperationAuthorityCommandError,
    MemoryOperationAuthorityOutcomeUnknown,
    _grant_prepared_memory_operation_authority,
    _require_command_allowed,
    _revoke_prepared_memory_operation_authority,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryOperationAuthorityCommandResult,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider


def grant_memory_aware_agent_run_recall_authority(
    *,
    storage_provider: ConversationStorageProvider,
    home: Path | None,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    memory_provider_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None = None,
) -> MemoryOperationAuthorityCommandResult:
    return _change_memory_aware_agent_run_authority(
        storage_provider=storage_provider,
        operation="grant",
        role="recall",
        home=home,
        profile_plan=profile_plan,
        memory_provider_id=memory_provider_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        mounted_runtime=mounted_runtime,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        actor_id=actor_id,
    )


def revoke_memory_aware_agent_run_recall_authority(
    *,
    storage_provider: ConversationStorageProvider,
    home: Path | None,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    memory_provider_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None = None,
) -> MemoryOperationAuthorityCommandResult:
    return _change_memory_aware_agent_run_authority(
        storage_provider=storage_provider,
        operation="revoke",
        role="recall",
        home=home,
        profile_plan=profile_plan,
        memory_provider_id=memory_provider_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        mounted_runtime=mounted_runtime,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        actor_id=actor_id,
    )


def grant_memory_aware_agent_run_observe_authority(
    *,
    storage_provider: ConversationStorageProvider,
    home: Path | None,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    memory_provider_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None = None,
) -> MemoryOperationAuthorityCommandResult:
    return _change_memory_aware_agent_run_authority(
        storage_provider=storage_provider,
        operation="grant",
        role="observe",
        home=home,
        profile_plan=profile_plan,
        memory_provider_id=memory_provider_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        mounted_runtime=mounted_runtime,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        actor_id=actor_id,
    )


def revoke_memory_aware_agent_run_observe_authority(
    *,
    storage_provider: ConversationStorageProvider,
    home: Path | None,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    memory_provider_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None = None,
) -> MemoryOperationAuthorityCommandResult:
    return _change_memory_aware_agent_run_authority(
        storage_provider=storage_provider,
        operation="revoke",
        role="observe",
        home=home,
        profile_plan=profile_plan,
        memory_provider_id=memory_provider_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        mounted_runtime=mounted_runtime,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        actor_id=actor_id,
    )


def _change_memory_aware_agent_run_authority(
    *,
    storage_provider: ConversationStorageProvider,
    operation: str,
    role: str,
    home: Path | None,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    memory_provider_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None,
) -> MemoryOperationAuthorityCommandResult:
    if role not in {"recall", "observe"}:
        raise MemoryOperationAuthorityCommandError(AUTHORITY_GRANT_FAILED_REASON)
    failure_reason = _require_memory_aware_agent_run_authority_command_allowed(
        operation=operation,
        command_origin=command_origin,
        actor_id=actor_id,
    )
    prepared = None
    try:
        app_home = resolve_home(home)
        source_roots = _source_roots(plugin_source_roots)
        if (
            type(profile_plan) is not MemoryAwareAgentRunProfilePlan
            or type(mounted_runtime) is not MountedPluginRuntime
        ):
            raise ValueError
        authority_runtime = current_runtime_loading_result(mounted_runtime)
        profile_plan.__post_init__()
        prepared = _prepare_agent_run_memory_aware_profile(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            profile_plan=profile_plan,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
        )
        prepared._revalidate_for_authority()
        participant = (
            prepared._recall_participant(provider_id=memory_provider_id)
            if role == "recall"
            else prepared._observe_participant(provider_id=memory_provider_id)
        )
        prepared._revalidate_for_authority()
        if current_runtime_loading_result(mounted_runtime) is not authority_runtime:
            raise MemoryOperationAuthorityCommandError(failure_reason)
        if operation == "grant":
            result = _grant_prepared_memory_operation_authority(
                runtime_snapshot=authority_runtime,
                storage_provider=storage_provider,
                home=app_home,
                prepared=participant,
                command_origin=command_origin,
                actor_id=actor_id,
            )
        else:
            result = _revoke_prepared_memory_operation_authority(
                runtime_snapshot=authority_runtime,
                storage_provider=storage_provider,
                home=app_home,
                prepared=participant,
                command_origin=command_origin,
                actor_id=actor_id,
            )
        try:
            prepared._revalidate_for_authority()
        except Exception:
            raise MemoryOperationAuthorityOutcomeUnknown(
                f"Memory operation authority {operation} outcome is unknown."
            ) from None
        return result
    except MemoryOperationAuthorityCommandError:
        raise
    except Exception:
        raise MemoryOperationAuthorityCommandError(failure_reason) from None
    finally:
        if prepared is not None:
            prepared._revoke()


def _command_identity(operation: str) -> tuple[str, str]:
    if operation == "grant":
        return MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND, AUTHORITY_GRANT_FAILED_REASON
    if operation == "revoke":
        return MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND, AUTHORITY_REVOKE_FAILED_REASON
    raise MemoryOperationAuthorityCommandError(AUTHORITY_GRANT_FAILED_REASON)


def _require_memory_aware_agent_run_authority_command_allowed(
    *,
    operation: str,
    command_origin: str | None,
    actor_id: str | None,
) -> str:
    """Admit one authority mutation without touching home or plugin runtime."""

    command_name, failure_reason = _command_identity(operation)
    _require_command_allowed(command_name, command_origin, actor_id)
    return failure_reason


def _source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError
    roots = tuple(Path(root).expanduser() for root in source_roots)
    canonical_roots = tuple(root.resolve() for root in roots)
    if (
        not roots
        or len(canonical_roots) != len(set(canonical_roots))
        or any(not root.is_dir() for root in canonical_roots)
    ):
        raise ValueError
    return roots
