from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownResult,
)
from branespace.app.services.computer_executions.direct.commands import (
    DirectSupervisedComputerExecutionService,
)
from branespace.app.services.computer_executions.direct.dtos import (
    ExecuteSupervisedComputerCommand,
    PrepareSupervisedComputerCommand,
    PrepareSupervisedComputerCommandResult,
)
from branespace.app.services.computer_executions.direct.queries import (
    inspect_computer_execution_operation,
    list_mounted_computer_resources,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
    ComputerExecutionOperationInspection,
    revalidate_computer_execution_direct_result,
    revalidate_computer_execution_operation_inspection,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionPrepareResult,
    parse_computer_execution_prepare_result,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceInspectionRecord,
    parse_computer_resource_inspection_record,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
)
from branespace.surfaces.http.features.computer_executions.contracts import (
    ComputerExecutionPreparationOutcome,
    ComputerExecutionPreparationState,
)


class AppComputerExecutionEndpoint:
    """One HTTP adapter and one execution-service identity per server generation."""

    def __init__(
        self,
        *,
        app_home: Path,
        storage_provider: ConversationStorageProvider,
        mounted_runtime: MountedPluginRuntime,
        process_gates: ComputerExecutionProcessGates,
    ) -> None:
        if type(process_gates) is not ComputerExecutionProcessGates:
            raise TypeError("process_gates must be exact computer execution process gates.")
        self._app_home = resolve_home(app_home)
        self._storage_provider = storage_provider
        self._mounted_runtime: MountedPluginRuntime | None = mounted_runtime
        self._static_catalog: Any = None
        self._process_gates = process_gates
        self._service = DirectSupervisedComputerExecutionService(
            app_home=self._app_home,
            storage_provider=self._storage_provider,
            catalog_source=lambda: self._catalog,
            process_gates=self._process_gates,
        )

    @property
    def _catalog(self) -> Any:
        mounted_runtime = getattr(self, "_mounted_runtime", None)
        if mounted_runtime is not None:
            return mounted_runtime.computer_resources
        return self._static_catalog

    @_catalog.setter
    def _catalog(self, value: Any) -> None:
        self._mounted_runtime = None
        self._static_catalog = value

    async def list_resources(self) -> tuple[ComputerResourceInspectionRecord, ...]:
        result, cancellation = await _run_sync_to_settlement(
            list_mounted_computer_resources,
            home=self._app_home,
            storage_provider=self._storage_provider,
            catalog=self._catalog,
            task_name="computer-resource-http-list",
        )
        snapshot = _revalidate_resource_inspections(result)
        if cancellation is not None:
            raise cancellation
        return snapshot

    async def prepare(
        self,
        *,
        authority_scope: str,
        prepare_request_payload: dict[str, object],
    ) -> ComputerExecutionPreparationOutcome:
        try:
            command = PrepareSupervisedComputerCommand(
                prepare_request_payload=prepare_request_payload,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=authority_scope,
            )
        except TypeError, ValueError:
            return ComputerExecutionPreparationOutcome(
                state=ComputerExecutionPreparationState.COMMAND_DENIED,
                prepare_result=None,
            )
        result, cancellation = await _run_sync_to_settlement(
            self._service.prepare_supervised,
            command,
            task_name="computer-execution-http-prepare",
        )
        outcome = _revalidate_preparation_result(result)
        if cancellation is not None:
            raise cancellation
        return outcome

    async def execute_supervised(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        packet_payload: dict[str, object],
    ) -> ComputerExecutionDirectResult:
        command = ExecuteSupervisedComputerCommand(
            packet_payload=packet_payload,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
        )
        result, cancellation = await _run_sync_to_settlement(
            self._service.execute_supervised,
            command,
            task_name="computer-execution-http-execute",
        )
        snapshot = revalidate_computer_execution_direct_result(result)
        if snapshot is not result:
            raise RuntimeError("computer execution result is unavailable.")
        if cancellation is not None:
            raise cancellation
        return snapshot

    async def inspect(
        self,
        *,
        operation_id: str,
    ) -> ComputerExecutionOperationInspection | None:
        result, cancellation = await _run_sync_to_settlement(
            inspect_computer_execution_operation,
            home=self._app_home,
            storage_provider=self._storage_provider,
            operation_id=operation_id,
            task_name="computer-execution-http-inspect",
        )
        if result is None:
            snapshot = None
        else:
            snapshot = revalidate_computer_execution_operation_inspection(result)
            if snapshot is not result:
                raise RuntimeError("computer execution inspection is unavailable.")
        if cancellation is not None:
            raise cancellation
        return snapshot

    def begin_shutdown(self) -> None:
        self._service.begin_shutdown()

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult:
        return self._service.finish_shutdown(timeout_seconds=timeout_seconds)

    def __repr__(self) -> str:
        return "<Computer execution server endpoint>"


async def _run_sync_to_settlement[**P, T](
    operation: Callable[P, T],
    /,
    *args: P.args,
    task_name: str,
    **kwargs: P.kwargs,
) -> tuple[T, asyncio.CancelledError | None]:
    """Settle exactly one thread call before propagating request cancellation."""

    operation_task = asyncio.create_task(
        asyncio.to_thread(operation, *args, **kwargs),
        name=task_name,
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


def _revalidate_preparation_result(
    value: object,
) -> ComputerExecutionPreparationOutcome:
    if type(value) is not PrepareSupervisedComputerCommandResult:
        raise RuntimeError("computer execution preparation is unavailable.")
    state = ComputerExecutionPreparationState(value.state.value)
    prepare_result = value.prepare_result
    if prepare_result is not None:
        if type(prepare_result) is not ComputerExecutionPrepareResult:
            raise RuntimeError("computer execution preparation is unavailable.")
        contract_id = prepare_result.challenge_packet.request.contract_id
        snapshot = parse_computer_execution_prepare_result(
            prepare_result.to_transport_payload(),
            contract_id=contract_id,
        )
        if snapshot != prepare_result:
            raise RuntimeError("computer execution preparation is unavailable.")
        prepare_result = snapshot
    return ComputerExecutionPreparationOutcome(
        state=state,
        prepare_result=prepare_result,
    )


def _revalidate_resource_inspections(
    value: object,
) -> tuple[ComputerResourceInspectionRecord, ...]:
    if type(value) is not tuple or len(value) > COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS:
        raise RuntimeError("computer resource inspection is unavailable.")
    snapshots: list[ComputerResourceInspectionRecord] = []
    for record in value:
        if type(record) is not ComputerResourceInspectionRecord:
            raise RuntimeError("computer resource inspection is unavailable.")
        snapshot = parse_computer_resource_inspection_record(record.payload)
        if snapshot != record:
            raise RuntimeError("computer resource inspection is unavailable.")
        snapshots.append(snapshot)
    return tuple(snapshots)
