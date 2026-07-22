from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from pathlib import Path

from branespace.app.services.memory_operations.dtos import (
    MemoryOperationAuthorityCommandResult,
)
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    load_and_mount_plugin_runtime,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN

from .dtos import AgentRunInvocationResult
from .memory_aware_authority_commands import (
    _require_memory_aware_agent_run_authority_command_allowed,
    grant_memory_aware_agent_run_observe_authority,
    grant_memory_aware_agent_run_recall_authority,
    revoke_memory_aware_agent_run_observe_authority,
    revoke_memory_aware_agent_run_recall_authority,
)
from .memory_aware_commands import (
    _admit_memory_aware_agent_run_command,
    invoke_memory_aware_agent_run_from_local_operator,
)
from .memory_aware_dtos import MemoryAwareAgentRunProfilePlan


def invoke_memory_aware_agent_run_in_foreground_from_local_operator(
    *,
    home: Path | None,
    request_payload: object,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path],
) -> AgentRunInvocationResult:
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
        home=home,
        source_roots=source_roots,
        operation=lambda mounted_runtime: invoke_memory_aware_agent_run_from_local_operator(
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
    **arguments: object,
) -> MemoryOperationAuthorityCommandResult:
    return _run_memory_authority_in_foreground(
        operation="grant",
        command=grant_memory_aware_agent_run_recall_authority,
        arguments=arguments,
    )


def grant_memory_aware_agent_run_observe_authority_in_foreground(
    **arguments: object,
) -> MemoryOperationAuthorityCommandResult:
    return _run_memory_authority_in_foreground(
        operation="grant",
        command=grant_memory_aware_agent_run_observe_authority,
        arguments=arguments,
    )


def revoke_memory_aware_agent_run_recall_authority_in_foreground(
    **arguments: object,
) -> MemoryOperationAuthorityCommandResult:
    return _run_memory_authority_in_foreground(
        operation="revoke",
        command=revoke_memory_aware_agent_run_recall_authority,
        arguments=arguments,
    )


def revoke_memory_aware_agent_run_observe_authority_in_foreground(
    **arguments: object,
) -> MemoryOperationAuthorityCommandResult:
    return _run_memory_authority_in_foreground(
        operation="revoke",
        command=revoke_memory_aware_agent_run_observe_authority,
        arguments=arguments,
    )


def _run_memory_authority_in_foreground(
    *,
    operation: str,
    command: Callable[..., MemoryOperationAuthorityCommandResult],
    arguments: dict[str, object],
) -> MemoryOperationAuthorityCommandResult:
    _require_memory_aware_agent_run_authority_command_allowed(
        operation=operation,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id=arguments.get("actor_id"),
    )
    home = arguments.get("home")
    if home is not None and not isinstance(home, Path):
        raise ValueError("Memory-aware agent authority home is invalid.")
    source_roots = _snapshot_source_roots(arguments.pop("plugin_source_roots", ()))
    return _with_mounted_runtime(
        home=home,
        source_roots=source_roots,
        operation=lambda mounted_runtime: command(
            **arguments,
            mounted_runtime=mounted_runtime,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=source_roots,
        ),
    )


def _with_mounted_runtime[T](
    *,
    home: Path | None,
    source_roots: tuple[Path, ...],
    operation: Callable[[MountedPluginRuntime], T],
) -> T:
    mounted_runtime = load_and_mount_plugin_runtime(
        home=home,
        plugin_source_roots=source_roots,
    )
    try:
        asyncio.run(mounted_runtime.start())
        return operation(mounted_runtime)
    finally:
        asyncio.run(mounted_runtime.stop())


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError("Plugin source roots are unavailable.")
    try:
        return tuple(Path(root).expanduser() for root in source_roots)
    except Exception:
        raise ValueError("Plugin source roots are unavailable.") from None
