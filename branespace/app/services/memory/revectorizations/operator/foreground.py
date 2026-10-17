from __future__ import annotations

import asyncio
from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    load_and_mount_plugin_runtime,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner

from ..execution.driver import _MemoryRevectorizationDriver
from .cancel import cancel_memory_revectorization_from_local_operator
from .cancel_dtos import MemoryRevectorizationCancelResult
from .dtos import MemoryRevectorizationStartResult, MemoryRevectorizationStatusResult
from .queries import get_memory_revectorization_status
from .start import (
    preview_memory_revectorization,
    start_memory_revectorization_from_local_operator,
)

__all__ = (
    "cancel_and_drive_memory_revectorization_from_local_operator",
    "start_and_drive_memory_revectorization_from_local_operator",
)

_LIVE_JOB_STATES = frozenset(("queued", "running"))


def start_and_drive_memory_revectorization_from_local_operator(
    *,
    storage_provider: ConversationStorageProvider,
    native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
    home: Path | None,
    memory_provider_id: str,
    memory_scope_id: str,
    expected_settings_revision: str,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None = None,
    approved_rebuild_digest: str | None = None,
    preview_only: bool = False,
) -> tuple[MemoryRevectorizationStartResult, MemoryRevectorizationStatusResult | None]:
    """Start and foreground-drive one trusted local revectorization attempt."""

    source_roots = _snapshot_source_roots(plugin_source_roots)
    mounted_runtime = load_and_mount_plugin_runtime(
        storage_provider=storage_provider,
        home=home,
        plugin_source_roots=source_roots,
    )
    result: MemoryRevectorizationStartResult | None = None
    status: MemoryRevectorizationStatusResult | None = None
    foreground_failed = False
    try:
        asyncio.run(mounted_runtime.start())
        operation = (
            preview_memory_revectorization
            if preview_only
            else start_memory_revectorization_from_local_operator
        )
        command_result = operation(
            home=home,
            mounted_runtime=mounted_runtime,
            memory_provider_id=memory_provider_id,
            memory_scope_id=memory_scope_id,
            expected_settings_revision=expected_settings_revision,
            plugin_source_roots=source_roots,
            **(
                {}
                if preview_only
                else {"actor_id": actor_id}
                | (
                    {"approved_rebuild_digest": approved_rebuild_digest}
                    if approved_rebuild_digest is not None
                    else {}
                )
            ),
        )
        if type(command_result) is not MemoryRevectorizationStartResult:
            raise RuntimeError("Memory revectorization start unavailable.")
        result = command_result
        try:
            status = _drive_live_job(
                native_vector_layouts=native_vector_layouts,
                storage_provider=storage_provider,
                result_app_home=result.app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                job_id=result.job_id,
                job_state=result.job_state,
            )
        except Exception, KeyboardInterrupt:
            foreground_failed = True
    finally:
        try:
            asyncio.run(mounted_runtime.stop())
        except Exception, KeyboardInterrupt:
            if result is None:
                raise
            foreground_failed = True

    if result is None:
        raise RuntimeError("Memory revectorization start unavailable.")
    return result, None if foreground_failed else status


def cancel_and_drive_memory_revectorization_from_local_operator(
    *,
    storage_provider: ConversationStorageProvider,
    native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
    home: Path | None,
    job_id: str,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None = None,
) -> tuple[MemoryRevectorizationCancelResult, MemoryRevectorizationStatusResult | None]:
    """Cancel and foreground-drive one trusted local revectorization attempt."""

    source_roots = _snapshot_source_roots(plugin_source_roots)
    result = cancel_memory_revectorization_from_local_operator(
        storage_provider=storage_provider,
        home=home,
        job_id=job_id,
        actor_id=actor_id,
    )
    if type(result) is not MemoryRevectorizationCancelResult:
        raise RuntimeError("Memory revectorization cancellation unavailable.")
    if result.job_id is None or result.job_state not in _LIVE_JOB_STATES:
        return result, None

    mounted_runtime: MountedPluginRuntime | None = None
    status: MemoryRevectorizationStatusResult | None = None
    foreground_failed = False
    try:
        mounted_runtime = load_and_mount_plugin_runtime(
            storage_provider=storage_provider,
            home=home,
            plugin_source_roots=source_roots,
        )
        asyncio.run(mounted_runtime.start())
        status = _drive_live_job(
            native_vector_layouts=native_vector_layouts,
            storage_provider=storage_provider,
            result_app_home=result.app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            job_id=result.job_id,
            job_state=result.job_state,
        )
    except Exception, KeyboardInterrupt:
        foreground_failed = True
    finally:
        if mounted_runtime is not None:
            try:
                asyncio.run(mounted_runtime.stop())
            except Exception, KeyboardInterrupt:
                foreground_failed = True

    return result, None if foreground_failed else status


def _drive_live_job(
    *,
    storage_provider: ConversationStorageProvider,
    native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
    result_app_home: Path | None,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    job_id: str | None,
    job_state: str | None,
) -> MemoryRevectorizationStatusResult | None:
    if job_id is None or job_state not in _LIVE_JOB_STATES:
        return None
    if result_app_home is None:
        raise RuntimeError("Memory revectorization foreground drive unavailable.")
    driver = _MemoryRevectorizationDriver(
        native_vector_layouts=native_vector_layouts,
        app_home=result_app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
    )
    driver.wake_job(job_id=job_id)
    status = get_memory_revectorization_status(
        storage_provider=storage_provider,
        app_home=result_app_home,
        job_id=job_id,
    )
    if type(status) is not MemoryRevectorizationStatusResult:
        raise RuntimeError("Memory revectorization foreground status unavailable.")
    return status


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError("Plugin source roots are unavailable.")
    try:
        return tuple(Path(root).expanduser() for root in source_roots)
    except Exception:
        raise ValueError("Plugin source roots are unavailable.") from None
