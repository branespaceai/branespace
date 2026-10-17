from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from contextlib import suppress
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    load_and_mount_plugin_runtime,
)
from branespace.app.services.memory.operation_authority.authority_commands import (
    MemoryOperationAuthorityOutcomeUnknown,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryOperationAuthorityCommandResult,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository

from ..core.dtos import AgentRunInvocationResult
from .authority_commands import (
    _require_memory_aware_agent_run_authority_command_allowed,
    grant_memory_aware_agent_run_observe_authority,
    grant_memory_aware_agent_run_recall_authority,
    revoke_memory_aware_agent_run_observe_authority,
    revoke_memory_aware_agent_run_recall_authority,
)
from .commands import (
    _admit_memory_aware_agent_run_command,
    invoke_memory_aware_agent_run_from_local_operator,
)
from .dtos import MemoryAwareAgentRunProfilePlan


def invoke_memory_aware_agent_run_in_foreground_from_local_operator(
    *,
    home: Path | None,
    request_payload: object,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path],
    storage_provider: PluginRuntimeStorageProvider,
    native_stats_repository: NativeStatsRepository | None = None,
    memory_native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
) -> AgentRunInvocationResult:
    if storage_provider is None:
        raise TypeError("Memory-aware invocation requires a storage provider.")
    admission = _admit_memory_aware_agent_run_command(
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        direct_http_authorized=False,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
    )
    if isinstance(admission, AgentRunInvocationResult):
        return admission
    source_roots = _snapshot_source_roots(plugin_source_roots)
    return _with_mounted_runtime(
        memory_native_vector_layouts=memory_native_vector_layouts,
        storage_provider=storage_provider,
        home=home,
        source_roots=source_roots,
        operation=lambda mounted_runtime: invoke_memory_aware_agent_run_from_local_operator(
            native_stats_repository=native_stats_repository,
            home=home,
            request_payload=request_payload,
            profile_plan=profile_plan,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            mounted_runtime=mounted_runtime,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=source_roots,
        ),
    )


def grant_memory_aware_agent_run_recall_authority_in_foreground(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    **arguments: object,
) -> MemoryOperationAuthorityCommandResult:
    return _run_memory_authority_in_foreground(
        storage_provider=storage_provider,
        operation="grant",
        command=grant_memory_aware_agent_run_recall_authority,
        arguments=arguments,
    )


def grant_memory_aware_agent_run_observe_authority_in_foreground(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    **arguments: object,
) -> MemoryOperationAuthorityCommandResult:
    return _run_memory_authority_in_foreground(
        storage_provider=storage_provider,
        operation="grant",
        command=grant_memory_aware_agent_run_observe_authority,
        arguments=arguments,
    )


def revoke_memory_aware_agent_run_recall_authority_in_foreground(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    **arguments: object,
) -> MemoryOperationAuthorityCommandResult:
    return _run_memory_authority_in_foreground(
        storage_provider=storage_provider,
        operation="revoke",
        command=revoke_memory_aware_agent_run_recall_authority,
        arguments=arguments,
    )


def revoke_memory_aware_agent_run_observe_authority_in_foreground(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    **arguments: object,
) -> MemoryOperationAuthorityCommandResult:
    return _run_memory_authority_in_foreground(
        storage_provider=storage_provider,
        operation="revoke",
        command=revoke_memory_aware_agent_run_observe_authority,
        arguments=arguments,
    )


def _run_memory_authority_in_foreground(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    operation: str,
    command: Callable[..., MemoryOperationAuthorityCommandResult],
    arguments: dict[str, object],
) -> MemoryOperationAuthorityCommandResult:
    if storage_provider is None:
        raise TypeError("Memory authority requires a storage provider.")
    _require_memory_aware_agent_run_authority_command_allowed(
        operation=operation,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id=arguments.get("actor_id"),
    )
    home = arguments.get("home")
    if home is not None and not isinstance(home, Path):
        raise ValueError("Memory-aware agent authority home is invalid.")
    source_roots = _snapshot_source_roots(arguments.pop("plugin_source_roots", ()))
    completed = False

    def run(mounted_runtime):
        nonlocal completed
        result = command(
            storage_provider=storage_provider,
            **arguments,
            mounted_runtime=mounted_runtime,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=source_roots,
        )
        completed = True
        return result

    try:
        return _with_mounted_runtime(
            storage_provider=storage_provider, home=home, source_roots=source_roots, operation=run
        )
    except MemoryOperationAuthorityOutcomeUnknown:
        raise
    except Exception:
        if completed:
            raise MemoryOperationAuthorityOutcomeUnknown(
                f"Memory operation authority {operation} outcome is unknown."
            ) from None
        raise


def _with_mounted_runtime[T](
    *,
    home: Path | None,
    source_roots: tuple[Path, ...],
    operation: Callable[[MountedPluginRuntime], T],
    storage_provider: PluginRuntimeStorageProvider,
    memory_native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
) -> T:
    mounted_runtime = load_and_mount_plugin_runtime(
        memory_native_vector_layouts=memory_native_vector_layouts,
        storage_provider=storage_provider,
        home=home,
        plugin_source_roots=source_roots,
    )
    try:
        asyncio.run(mounted_runtime.start())
        result = operation(mounted_runtime)
    except BaseException:
        # Cleanup cannot replace the operation's retained failure or uncertain outcome.
        with suppress(Exception):
            asyncio.run(mounted_runtime.stop())
        raise
    asyncio.run(mounted_runtime.stop())
    return result


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError("Plugin source roots are unavailable.")
    try:
        return tuple(Path(root).expanduser() for root in source_roots)
    except Exception:
        raise ValueError("Plugin source roots are unavailable.") from None
