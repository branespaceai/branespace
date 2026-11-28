from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Protocol

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeSubmissionResult,
)
from branespace.app.services.memory.revectorizations.operator.cancel import (
    _cancel_memory_revectorization_from_local_http,
)
from branespace.app.services.memory.revectorizations.operator.cancel_dtos import (
    MemoryRevectorizationCancelResult,
)
from branespace.app.services.memory.revectorizations.operator.dtos import (
    MemoryRevectorizationStartResult,
    MemoryRevectorizationStatusResult,
)
from branespace.app.services.memory.revectorizations.operator.queries import (
    get_memory_revectorization_status,
)
from branespace.app.services.memory.revectorizations.operator.start import (
    _start_memory_revectorization_from_local_http,
    preview_memory_revectorization,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.surfaces.http.features.memory.contracts import (
    MemoryRevectorizationCancelProjection,
    MemoryRevectorizationPendingRecoveryProjection,
    MemoryRevectorizationStartProjection,
    MemoryRevectorizationStatusProjection,
)

_LIVE_JOB_STATES = frozenset(("queued", "running"))


class _MemoryRevectorizationWakeSubmitter(Protocol):
    def submit_wake(self, *, job_id: str) -> MemoryRevectorizationWakeSubmissionResult: ...


class _MemoryRevectorizationWakeLifecycle(_MemoryRevectorizationWakeSubmitter, Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...


class AppMemoryRevectorizationLifespan:
    """Start the mounted runtime before recovery and stop the wake lane first."""

    def __init__(
        self,
        *,
        mounted_runtime: MountedPluginRuntime,
        wake_worker: _MemoryRevectorizationWakeLifecycle,
    ) -> None:
        self._mounted_runtime = mounted_runtime
        self._wake_worker = wake_worker

    async def start(self) -> None:
        await self._mounted_runtime.start()
        try:
            await self._wake_worker.start()
        except BaseException:
            await self._mounted_runtime.stop()
            raise

    async def stop(self) -> None:
        try:
            await self._wake_worker.stop()
        finally:
            await self._mounted_runtime.stop()

    def __repr__(self) -> str:
        return "<Memory revectorization server lifespan>"


class AppMemoryRevectorizationEndpoint:
    """Server adapter for the three dedicated Memory revectorization routes."""

    def __init__(
        self,
        *,
        storage_provider: ConversationStorageProvider,
        app_home: Path | None,
        plugin_source_roots: Iterable[str | Path],
        mounted_runtime: MountedPluginRuntime,
        wake_worker: _MemoryRevectorizationWakeSubmitter,
    ) -> None:
        if not callable(getattr(wake_worker, "submit_wake", None)):
            raise ValueError("Memory revectorization wake service is unavailable.")
        self._app_home = app_home
        self._storage_provider = storage_provider
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime
        self._wake_worker = wake_worker

    async def start(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        memory_provider_id: str,
        memory_scope_id: str,
        expected_settings_revision: str,
        approved_rebuild_digest: str | None = None,
    ) -> MemoryRevectorizationStartProjection:
        result, cancellation = await _run_sync_to_settlement(
            _start_memory_revectorization_from_local_http,
            home=self._app_home,
            mounted_runtime=self._mounted_runtime,
            memory_provider_id=memory_provider_id,
            memory_scope_id=memory_scope_id,
            expected_settings_revision=expected_settings_revision,
            plugin_source_roots=self._plugin_source_roots,
            verified_authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            approved_rebuild_digest=approved_rebuild_digest,
        )
        projection = start_projection_from_result(result)
        if (
            projection.result_state == "queued"
            and projection.job_id is not None
            and projection.job_state in _LIVE_JOB_STATES
        ):
            self._wake_worker.submit_wake(job_id=projection.job_id)
        if cancellation is not None:
            raise cancellation
        return projection

    async def preview(
        self,
        *,
        authority_scope: str,
        memory_provider_id: str,
        memory_scope_id: str,
        expected_settings_revision: str,
    ) -> MemoryRevectorizationStartProjection:
        result, cancellation = await _run_sync_to_settlement(
            preview_memory_revectorization,
            home=self._app_home,
            mounted_runtime=self._mounted_runtime,
            memory_provider_id=memory_provider_id,
            memory_scope_id=memory_scope_id,
            expected_settings_revision=expected_settings_revision,
            plugin_source_roots=self._plugin_source_roots,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            verified_http_authority_scope=authority_scope,
        )
        if cancellation is not None:
            raise cancellation
        return start_projection_from_result(result)

    async def cancel(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        job_id: str,
    ) -> MemoryRevectorizationCancelProjection:
        result, cancellation = await _run_sync_to_settlement(
            _cancel_memory_revectorization_from_local_http,
            storage_provider=self._storage_provider,
            home=self._app_home,
            job_id=job_id,
            verified_authority_scope=authority_scope,
            idempotency_key=idempotency_key,
        )
        projection = cancel_projection_from_result(result)
        if (
            projection.result_state in {"already_requested", "cancel_requested", "cutover_won"}
            and projection.job_id is not None
            and projection.job_state in _LIVE_JOB_STATES
        ):
            self._wake_worker.submit_wake(job_id=projection.job_id)
        if cancellation is not None:
            raise cancellation
        return projection

    async def status(self, *, job_id: str) -> MemoryRevectorizationStatusProjection:
        result, cancellation = await _run_sync_to_settlement(
            get_memory_revectorization_status,
            storage_provider=self._storage_provider,
            app_home=self._app_home,
            job_id=job_id,
        )
        projection = status_projection_from_result(result)
        if cancellation is not None:
            raise cancellation
        return projection


async def _run_sync_to_settlement[**P, T](
    operation: Callable[P, T],
    /,
    *args: P.args,
    **kwargs: P.kwargs,
) -> tuple[T, asyncio.CancelledError | None]:
    """Settle one thread call even when its awaiting request is cancelled."""

    operation_task = asyncio.create_task(
        asyncio.to_thread(operation, *args, **kwargs),
        name="memory-revectorization-http-operation",
    )
    cancellation: asyncio.CancelledError | None = None
    while not operation_task.done():
        try:
            await asyncio.shield(operation_task)
        except asyncio.CancelledError as error:
            if cancellation is None:
                cancellation = error
            continue
        except BaseException:
            break

    try:
        result = operation_task.result()
    except BaseException:
        if cancellation is not None:
            raise cancellation from None
        raise
    return result, cancellation


def start_projection_from_result(
    result: MemoryRevectorizationStartResult,
) -> MemoryRevectorizationStartProjection:
    return MemoryRevectorizationStartProjection(
        command_name=result.command_name,
        command_origin=result.command_origin,
        capability_name=result.capability_name,
        requested_provider_id=result.requested_provider_id,
        memory_scope_id=result.memory_scope_id,
        expected_settings_revision=result.expected_settings_revision,
        approval_digest=result.approval_digest,
        source_model_id=result.source_model_id,
        target_provider_id=result.target_provider_id,
        target_model_id=result.target_model_id,
        external_egress=result.external_egress,
        latest_job_id=result.latest_job_id,
        result_state=result.result_state,
        result_reason=result.result_reason,
        job_id=result.job_id,
        job_state=result.job_state,
        idempotency_state=result.idempotency_state,
        idempotency_reason=result.idempotency_reason,
        idempotency_record_state=result.idempotency_record_state,
    )


def cancel_projection_from_result(
    result: MemoryRevectorizationCancelResult,
) -> MemoryRevectorizationCancelProjection:
    return MemoryRevectorizationCancelProjection(
        command_name=result.command_name,
        command_origin=result.command_origin,
        capability_name=result.capability_name,
        requested_job_id=result.requested_job_id,
        requested_provider_id=result.requested_provider_id,
        memory_scope_id=result.memory_scope_id,
        result_state=result.result_state,
        result_reason=result.result_reason,
        job_id=result.job_id,
        job_state=result.job_state,
        authorization_state=result.authorization_state,
        idempotency_state=result.idempotency_state,
        idempotency_reason=result.idempotency_reason,
        idempotency_record_state=result.idempotency_record_state,
    )


def status_projection_from_result(
    result: MemoryRevectorizationStatusResult,
) -> MemoryRevectorizationStatusProjection:
    pending = result.operational_pending_recovery
    return MemoryRevectorizationStatusProjection(
        result_state=result.result_state,
        result_reason=result.result_reason,
        job_id=result.job_id,
        job_type=result.job_type,
        job_state=result.job_state,
        memory_provider_id=result.memory_provider_id,
        memory_provider_plugin_id=result.memory_provider_plugin_id,
        memory_scope_id=result.memory_scope_id,
        desired_settings_revision=result.desired_settings_revision,
        target_embedding_provider_id=result.target_embedding_provider_id,
        target_embedding_model_id=result.target_embedding_model_id,
        target_vector_space_digest=result.target_vector_space_digest,
        authorization_state=result.authorization_state,
        created_at=result.created_at,
        updated_at=result.updated_at,
        paused_reason=result.paused_reason,
        verification_state=result.verification_state,
        operational_failure_id=result.operational_failure_id,
        operational_failure_revision=result.operational_failure_revision,
        operational_recovery_action_id=result.operational_recovery_action_id,
        operational_pending_recovery=(
            None
            if pending is None
            else MemoryRevectorizationPendingRecoveryProjection(
                request_id=pending.request_id,
                action_id=pending.action_id,
                expected_revision=pending.expected_revision,
            )
        ),
        operational_last_check_status=result.operational_last_check_status,
    )
