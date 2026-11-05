"""Cohesive computer callback composition for the ADR-123 coordinator."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import Event
from typing import Any

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalCeremony,
    SequentialComputerOperationApprovalOwnerIdentity,
    SequentialComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.presenter import (
    LocalSequentialComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback import (
    SequentialAgentComputerCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.contracts import (
    SequentialComputerCallbackIdentity,
    SequentialComputerCallbackPersistence,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation_contracts import (
    SequentialAgentRunLiveCancellationRequestResult,
)
from branespace.app.services.agents.runs.sequential.http.owner.coordinator_hooks import (
    _SequentialComputerOperationApprovalPresenterFactory,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

from .preparation import (
    _SequentialPreparedExecution,
)


@dataclass(frozen=True, slots=True)
class _SequentialComputerCoordinatorComposition:
    callback: SequentialAgentComputerCallback
    approval_presenter: SequentialComputerOperationApprovalPresenter | None


def _compose_sequential_computer_callback(
    *,
    prepared: _SequentialPreparedExecution,
    metadata: Mapping[str, Any],
    lifecycle: SequentialAgentMoveLifecycleOwner,
    storage: RunStorage,
    expected_history: CoreHistoryAdmission | None = None,
    operator_interrupt_event: Event | None = None,
    operator_interrupt_resolution: (
        Callable[[], SequentialAgentRunLiveCancellationRequestResult] | None
    ) = None,
    approval_presenter_factory: (
        _SequentialComputerOperationApprovalPresenterFactory | None
    ) = None,
) -> _SequentialComputerCoordinatorComposition:
    """Compose Computer callbacks from the Run owner without retaining a session."""

    if (
        (operator_interrupt_event is not None and type(operator_interrupt_event) is not Event)
        or (
            operator_interrupt_resolution is not None
            and not callable(operator_interrupt_resolution)
        )
        or ((operator_interrupt_event is None) != (operator_interrupt_resolution is None))
        or (approval_presenter_factory is not None and not callable(approval_presenter_factory))
    ):
        raise TypeError("sequential computer operator interrupt Event is invalid.")

    if type(storage) is not RunStorage or storage.history != expected_history:
        raise ValueError("Computer composition requires its captured Run storage owner.")
    persistence = SequentialComputerCallbackPersistence(storage=storage)
    identity = _computer_identity(prepared, metadata)
    approval_identity = SequentialComputerOperationApprovalOwnerIdentity(
        invocation_id=identity.invocation_id,
        job_id=identity.job_id,
        run_id=identity.run_id,
        delegation_id=identity.delegation_id,
        worker_generation_id=identity.worker_generation_id,
    )
    approval_presenter = (
        approval_presenter_factory(prepared, approval_identity)
        if approval_presenter_factory is not None
        else (
            None
            if operator_interrupt_event is None
            else LocalSequentialComputerOperationApprovalPresenter(
                interruption_event=operator_interrupt_event,
                interrupt_resolution=operator_interrupt_resolution,
            )
        )
    )
    if approval_presenter is not None and not callable(
        getattr(approval_presenter, "present", None)
    ):
        raise TypeError("sequential computer approval presenter is invalid.")
    approval_ceremony = SequentialComputerOperationApprovalCeremony(
        identity=approval_identity,
        storage=storage,
        process_gates=prepared.computer_process_gates,
        presenter=approval_presenter,
        allow_absent_presenter=(
            approval_presenter_factory is not None and approval_presenter is None
        ),
    )

    callback = SequentialAgentComputerCallback(
        identity=identity,
        currentness=prepared.currentness,
        persistence=persistence,
        lifecycle=lifecycle,
        process_gates=prepared.computer_process_gates,
        approval_ceremony=approval_ceremony,
    )
    return _SequentialComputerCoordinatorComposition(
        callback=callback,
        approval_presenter=approval_presenter,
    )


def _computer_identity(
    prepared: _SequentialPreparedExecution,
    metadata: Mapping[str, Any],
) -> SequentialComputerCallbackIdentity:
    claim = prepared.session
    binding = claim.binding.payload
    return SequentialComputerCallbackIdentity(
        invocation_id=metadata["invocation_id"],
        job_id=claim.job.id,
        run_id=claim.run.id,
        agent_provider_id=binding["agent_provider_id"],
        agent_provider_plugin_id=binding["agent_provider_plugin_id"],
        binding_digest=claim.binding.digest,
        authority_scope_schema_id=claim.authority_scope.payload["schema_id"],
        authority_scope_digest=claim.authority_scope.digest,
        delegation_id=claim.delegation.delegation_id,
        delegation_scope_digest=claim.delegation.delegation_scope_digest,
        computer_binding_digest=claim.binding.computer_binding_digest,
        worker_generation_id=prepared.worker.worker_generation_id,
        computer_plan=prepared.computer_plan,
        execution_profile=binding["execution_profile"],
    )


__all__ = []
