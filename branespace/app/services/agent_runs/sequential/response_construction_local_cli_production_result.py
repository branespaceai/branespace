"""Guarded local.cli result and cleanup custody for selected-v2 execution."""

from __future__ import annotations

from typing import NoReturn

from branespace.app.services.agent_runs.sequential.foreground_execution import (
    _SequentialAgentForegroundExecutionOwner,
)
from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_cleanup import (
    _LocalCliSequentialResponseConstructionProductionCleanupCustody,
    _open_local_cli_response_construction_cleanup,
    _settle_local_cli_response_construction_cleanup_after_runtime_fence,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_result_contracts import (
    LocalCliSequentialResponseConstructionProductionExecutionResult,
    _mint_local_cli_response_construction_result,  # noqa: F401
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_publication_journal import (
    _LocalCliSequentialResponseConstructionPublicationJournal,
    _mint_local_cli_publication_journal,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_result_retention import (
    _LocalCliSequentialResponseConstructionResultRetentionPublisher,
    _LocalCliSequentialResponseConstructionResultRetentionVerifier,
    _RuntimeFenceResultRetainedReceipt,
    _same_identities,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_result_retention_facade import (
    _install_result_retention_pair_into_exact_destination,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_terminal_publication import (
    _claim_local_cli_terminal_result,
    _complete_local_cli_terminal_result_retention,
    _deposit_local_cli_terminal_result,
    _publish_local_cli_terminal_result,
    _require_exact_local_cli_terminal_result_deposit,
    _resume_local_cli_terminal_result_publication,
    _retained_local_cli_terminal_result,
    _terminal_result_phase,
)
from branespace.app.services.agent_runs.sequential.response_construction_operation import (
    _PreparedSequentialResponseConstructionOperation,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
)
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
)

_HANDOFF_GUARD = object()
_UNAVAILABLE = "selected v2 local.cli sequential production execution is unavailable."


class _LocalCliSequentialResponseConstructionProductionResultHandoff:
    """Caller-retained terminal result and operation publication root."""

    __slots__ = (
        "_foreground",
        "_foreground_publication",
        "_gates",
        "_cleanup",
        "_cleanup_projection",
        "_live",
        "_lock",
        "_operation_publication",
        "_operation_publication_seal",
        "_thread_guard",
        "_result_publication",
        "_result_ack_source_seal",
        "_result_transfer_seal",
        "_result_retained_receipt",
        "_result_retention_pair",
        "_runtime_bind_input",
        "_runtime_fence_material",
        "_source_ack_seal",
        "_source",
        "_state",
    )
    __hash__ = None

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _HANDOFF_GUARD:
            raise TypeError(_UNAVAILABLE) from None
        self._source = None
        self._live = None
        self._foreground = None
        self._foreground_publication = None
        self._gates = None
        self._cleanup = None
        self._cleanup_projection = None
        self._operation_publication = None
        self._operation_publication_seal = object()
        self._result_publication = None
        self._result_transfer_seal = None
        self._result_ack_source_seal = None
        self._result_retention_pair = None
        self._runtime_bind_input = None
        self._runtime_fence_material = None
        self._result_retained_receipt = None
        self._source_ack_seal = None
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=False,
        )
        self._state = "new"
        _install_result_retention_pair_into_exact_destination(self)

    def _bind(
        self,
        *,
        source: object,
        live: SequentialRunResponseConstructionConsumedLiveCustody,
        foreground: _SequentialAgentForegroundExecutionOwner,
        gates: ComputerExecutionProcessGates,
    ) -> None:
        from branespace.app.services.agent_runs.sequential.response_construction_production_execution import (
            LocalCliSequentialResponseConstructionProductionExecutionOwner,
        )

        if (
            type(source) is not LocalCliSequentialResponseConstructionProductionExecutionOwner
            or type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(foreground) is not _SequentialAgentForegroundExecutionOwner
            or type(gates) is not ComputerExecutionProcessGates
        ):
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        foreground._require_exact_local_cli_owner()
        with self._lock:
            runtime_binding, destination_binding = self._require_runtime_fence_material()
        from branespace.app.services.agent_runs.sequential.response_construction_local_cli_runtime_fence import (
            _require_local_cli_sequential_response_construction_process_gates,
        )

        expected_gates = _require_local_cli_sequential_response_construction_process_gates(
            runtime_binding,
            destination_binding=destination_binding,
        )
        if gates is not expected_gates:
            raise RuntimeError(_UNAVAILABLE) from None
        with self._lock:
            self._require_thread()
            if self._state == "new" and self._result_transfer_seal is None:
                self._source = source
                self._source_ack_seal = source._result_ack_seal
                self._live = live
                self._foreground = foreground
                self._gates = gates
                self._state = "bound"
                return
            if (
                self._state not in {"bound", "cleanup_pending", "cleanup_required"}
                or source is not self._source
                or source._result_ack_seal is not self._source_ack_seal
                or live is not self._live
                or foreground is not self._foreground
                or gates is not self._gates
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    @property
    def _result(self):
        return _retained_local_cli_terminal_result(self)

    def _operation_value(self):
        publication = self._operation_publication
        if (
            type(publication) is _LocalCliSequentialResponseConstructionPublicationJournal
            and publication.kind == "operation"
        ):
            return publication.value
        return None

    def _bound_inputs(self, *, source: object):
        self._require_thread()
        with self._lock:
            self._require_thread()
            if source is not self._source or self._state == "new":
                raise RuntimeError(_UNAVAILABLE) from None
            return self._foreground, self._gates

    def _bind_runtime_fence(self, *, runtime_binding: object) -> None:
        from branespace.app.services.agent_runs.sequential.response_construction_local_cli_runtime_fence import (
            _bind_local_cli_sequential_response_construction_result_destination,
        )

        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state != "new":
                raise RuntimeError(_UNAVAILABLE) from None
            retained_input = self._runtime_bind_input
            if retained_input is None:
                self._runtime_bind_input = runtime_binding
            elif retained_input is not runtime_binding:
                raise RuntimeError(_UNAVAILABLE) from None
            material = self._runtime_fence_material
            if material is not None:
                if (
                    type(material) is not tuple
                    or len(material) != 2
                    or material[0] is not runtime_binding
                ):
                    raise RuntimeError(_UNAVAILABLE) from None
                return
        destination_binding = _bind_local_cli_sequential_response_construction_result_destination(
            runtime_binding,
            destination=self,
        )
        candidate = (runtime_binding, destination_binding)
        with self._lock:
            self._require_thread()
            if self._state != "new":
                raise RuntimeError(_UNAVAILABLE) from None
            material = self._runtime_fence_material
            if material is None:
                self._runtime_fence_material = candidate
                return
            if not _same_identities(material, candidate):
                raise RuntimeError(_UNAVAILABLE) from None

    def _result_retention_verifier_for_runtime_fence(
        self,
        *,
        runtime_binding: object,
    ) -> _LocalCliSequentialResponseConstructionResultRetentionVerifier:
        self._require_thread()
        with self._lock:
            self._require_thread()
            pair = self._result_retention_pair
            if (
                self._state != "new"
                or runtime_binding is not self._runtime_bind_input
                or type(pair) is not tuple
                or len(pair) != 2
                or type(pair[0])
                is not _LocalCliSequentialResponseConstructionResultRetentionPublisher
                or type(pair[1])
                is not _LocalCliSequentialResponseConstructionResultRetentionVerifier
                or pair[0]._state is not pair[1]._state
                or pair[0]._state._result_destination is not self
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            return pair[1]

    def _acknowledge_result_retention_verifier_transfer(
        self,
        *,
        runtime_binding: object,
        destination_binding: object,
        bootstrap_verifier: object,
    ) -> None:
        self._require_thread()
        fence_owner = getattr(destination_binding, "_owner", None)
        bootstrap_verifier._require_transferred_to_runtime_fence(
            runtime_binding=runtime_binding,
            fence_owner=fence_owner,
            destination_binding=destination_binding,
        )
        with self._lock:
            self._require_thread()
            pair = self._result_retention_pair
            if (
                self._state != "new"
                or runtime_binding is not self._runtime_bind_input
                or destination_binding._binding is not runtime_binding
                or type(pair) is not tuple
                or len(pair) != 2
                or type(pair[0])
                is not _LocalCliSequentialResponseConstructionResultRetentionPublisher
                or (pair[1] is not bootstrap_verifier and pair[1] is not None)
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._result_retention_pair = (pair[0], None)

    def _require_retained_result_publication(
        self,
        *,
        publisher: object,
        destination_binding: object,
    ) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            pair = self._result_retention_pair
            result = self._result
            if (
                _terminal_result_phase(self) not in {"published", "claimed"}
                or type(result)
                is not LocalCliSequentialResponseConstructionProductionExecutionResult
                or type(pair) is not tuple
                or len(pair) != 2
                or pair[0] is not publisher
                or pair[1] is not None
                or destination_binding is not self._require_runtime_fence_material()[1]
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _claim_runtime_fence_result_retained_receipt(
        self,
    ) -> _RuntimeFenceResultRetainedReceipt:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if _terminal_result_phase(self) != "claimed" and self._state != "acknowledged":
                raise RuntimeError(_UNAVAILABLE) from None
            receipt = self._result_retained_receipt
            if type(receipt) is not _RuntimeFenceResultRetainedReceipt:
                raise RuntimeError(_UNAVAILABLE) from None
            return receipt

    def _runtime_fence_destination_binding(self):
        self._require_thread()
        with self._lock:
            self._require_thread()
            return self._require_runtime_fence_material()[1]

    def _require_runtime_fence_material(self) -> tuple[object, object]:
        material = self._runtime_fence_material
        if type(material) is not tuple or len(material) != 2:
            raise RuntimeError(_UNAVAILABLE) from None
        return material

    def _require_foreground_destination(self, *, foreground: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state == "new" or foreground is not self._foreground:
                raise RuntimeError(_UNAVAILABLE) from None

    def _require_cleanup_context(self, *, source: object, foreground: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state == "new"
                or source is not self._source
                or (foreground is not None and foreground is not self._foreground)
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _deposit_foreground_outcome(
        self,
        *,
        foreground: object,
        execution: object,
        failed: bool,
    ) -> None:
        if type(failed) is not bool or (execution is None) is not failed:
            raise TypeError(_UNAVAILABLE) from None
        if execution is not None:
            from branespace.app.services.agent_runs.sequential.coordinator_results import (
                SequentialAgentRunExecutionResult,
            )

            if type(execution) is not SequentialAgentRunExecutionResult:
                raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._foreground_publication
            if publication is None and foreground is self._foreground:
                self._foreground_publication = _mint_local_cli_publication_journal(
                    kind="foreground",
                    phase="deposited",
                    source=foreground,
                    value=execution,
                    extra=failed,
                )
                return
            if (
                type(publication) is not _LocalCliSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="foreground",
                    source=foreground,
                    value=execution,
                    extra=failed,
                    phases={"deposited", "published", "claimed"},
                )
                or foreground is not self._foreground
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _publish_foreground_outcome(self, *, foreground: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._foreground_publication
            if (
                type(publication) is not _LocalCliSequentialResponseConstructionPublicationJournal
                or publication.kind != "foreground"
                or publication.phase not in {"deposited", "published", "claimed"}
                or publication.source is not foreground
                or foreground is not self._foreground
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            if publication.phase == "deposited":
                self._foreground_publication = publication._advance("published")

    def _claim_foreground_outcome(self, *, source: object):
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._foreground_publication
            if (
                source is not self._source
                or type(publication)
                is not _LocalCliSequentialResponseConstructionPublicationJournal
                or publication.kind != "foreground"
                or publication.phase not in {"published", "claimed"}
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._foreground_publication = publication._advance("claimed")
            return publication.value

    def _require_foreground_outcome_claimed(
        self,
        *,
        foreground: object,
        execution: object,
    ) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._foreground_publication
            if (
                type(publication) is not _LocalCliSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="foreground",
                    source=foreground,
                    value=execution,
                    extra=execution is None,
                    phases={"claimed"},
                )
                or foreground is not self._foreground
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _deposit_operation(self, *, live: object, operation: object) -> None:
        if (
            type(operation) is not _PreparedSequentialResponseConstructionOperation
            or operation._publication_destination_seal is not self._operation_publication_seal
        ):
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._operation_publication
            if publication is None and self._state == "bound" and live is self._live:
                self._operation_publication = _mint_local_cli_publication_journal(
                    kind="operation",
                    phase="deposited",
                    source=live,
                    value=operation,
                )
                return
            if (
                type(publication) is not _LocalCliSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="operation",
                    source=live,
                    value=operation,
                    extra=None,
                    phases={"deposited", "published", "claimed"},
                )
                or live is not self._live
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _operation_factory_seal(self, *, live: object) -> object:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state != "bound"
                or live is not self._live
                or self._operation_publication is not None
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            return self._operation_publication_seal

    def _publish_operation(self, *, live: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._operation_publication
            if (
                type(publication) is not _LocalCliSequentialResponseConstructionPublicationJournal
                or publication.kind != "operation"
                or publication.phase not in {"deposited", "published", "claimed"}
                or publication.source is not live
                or live is not self._live
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            if publication.phase == "deposited":
                self._operation_publication = publication._advance("published")

    def _recover_operation_publication(self, *, live: object, operation: object) -> bool:
        try:
            self._require_thread()
            self._deposit_operation(live=live, operation=operation)
            self._publish_operation(live=live)
            return True
        except BaseException:
            return False

    def _claim_operation(
        self, *, source: object
    ) -> _PreparedSequentialResponseConstructionOperation:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._operation_publication
            if (
                source is not self._source
                or type(publication)
                is not _LocalCliSequentialResponseConstructionPublicationJournal
                or publication.kind != "operation"
                or publication.phase not in {"published", "claimed"}
                or type(publication.value) is not _PreparedSequentialResponseConstructionOperation
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._operation_publication = publication._advance("claimed")
            return publication.value

    def _begin_cleanup(
        self,
        *,
        source: object,
        projection: AgentRunSequentialResponseConstructionCommandResult,
    ) -> None:
        if (
            type(projection) is not AgentRunSequentialResponseConstructionCommandResult
            or projection.state
            is not AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
            or projection.disclosure is not None
        ):
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state == "bound" and source is self._source:
                if self._cleanup_projection is None:
                    self._cleanup_projection = projection
                elif projection is not self._cleanup_projection:
                    raise RuntimeError(_UNAVAILABLE) from None
                self._state = "cleanup_pending"
                return
            if (
                self._state not in {"cleanup_pending", "cleanup_required"}
                or source is not self._source
                or projection is not self._cleanup_projection
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _deposit_cleanup(self, *, source: object, cleanup: object) -> None:
        if type(cleanup) is not _LocalCliSequentialResponseConstructionProductionCleanupCustody:
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state == "bound"
                and type(self._cleanup_projection)
                is AgentRunSequentialResponseConstructionCommandResult
            ):
                self._state = "cleanup_pending"
            if self._state in {"cleanup_pending", "cleanup_required"} and source is self._source:
                if self._cleanup is None:
                    self._cleanup = cleanup
                    return
                if cleanup is self._cleanup:
                    return
            raise RuntimeError(_UNAVAILABLE) from None

    def _publish_cleanup_required(
        self,
        *,
        source: object,
    ) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state in {"cleanup_pending", "cleanup_required"}
                and source is self._source
                and type(self._cleanup)
                is _LocalCliSequentialResponseConstructionProductionCleanupCustody
                and type(self._cleanup_projection)
                is AgentRunSequentialResponseConstructionCommandResult
            ):
                self._state = "cleanup_required"
                return
            raise RuntimeError(_UNAVAILABLE) from None

    def _ensure_cleanup_custody(self, *, source: object):
        self._require_thread()
        with self._lock:
            self._require_thread()
            if source is not self._source or self._state not in {
                "cleanup_pending",
                "cleanup_required",
            }:
                raise RuntimeError(_UNAVAILABLE) from None
            cleanup = self._cleanup
            if type(cleanup) is _LocalCliSequentialResponseConstructionProductionCleanupCustody:
                return cleanup
            live = self._live
            foreground = self._foreground
            launch = source._launch_destination
        if (
            foreground is not None
            and not foreground._retains_response_construction_cleanup_authority()
        ):
            foreground = None
        cleanup = _open_local_cli_response_construction_cleanup(
            live=live,
            production=None,
            foreground=foreground,
            launch=launch,
            source=source,
            terminal=self,
        )
        self._deposit_cleanup(source=source, cleanup=cleanup)
        return cleanup

    def _settle_cleanup_after_runtime_fence(
        self,
        *,
        source: object,
        evidence: object,
    ) -> None:
        self._require_thread()
        _settle_local_cli_response_construction_cleanup_after_runtime_fence(
            terminal=self,
            source=source,
            evidence=evidence,
        )

    def _terminal_publication_state(self, *, source: object) -> str:
        self._resume_terminal_result_publication(source=source)
        self._complete_result_retention()
        with self._lock:
            self._require_thread()
            if source is not self._source:
                raise RuntimeError(_UNAVAILABLE) from None
            if (
                self._state == "bound"
                and type(self._cleanup_projection)
                is AgentRunSequentialResponseConstructionCommandResult
            ):
                self._state = "cleanup_pending"
            if _terminal_result_phase(self) in {"published", "claimed"} or self._state == (
                "acknowledged"
            ):
                return "result_ready"
            if self._state in {"cleanup_pending", "cleanup_required"}:
                return "cleanup_required"
            return "pending"

    def _deposit_result(self, *, source: object, result: object) -> None:
        _deposit_local_cli_terminal_result(self, source=source, result=result)

    def _require_exact_terminal_result_deposit(
        self,
        *,
        source: object,
        source_journal: object,
    ) -> None:
        _require_exact_local_cli_terminal_result_deposit(
            self,
            source=source,
            source_journal=source_journal,
        )

    def _publish_result(self, *, source: object) -> None:
        _publish_local_cli_terminal_result(self, source=source)

    def _resume_terminal_result_publication(self, *, source: object) -> None:
        _resume_local_cli_terminal_result_publication(self, source=source)

    def _complete_result_retention(self) -> None:
        _complete_local_cli_terminal_result_retention(self)

    def _claim_result(self, *, source: object):
        return _claim_local_cli_terminal_result(self, source=source)

    def _acknowledge_result(self, *, source: object, result: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state == "acknowledged":
                if (
                    type(result)
                    is not LocalCliSequentialResponseConstructionProductionExecutionResult
                    or result._claim_seal is not self._result_transfer_seal
                    or getattr(source, "_result_ack_seal", None) is not self._result_ack_source_seal
                ):
                    raise RuntimeError(_UNAVAILABLE) from None
                self._scrub_acknowledged_result()
                return
            if (
                _terminal_result_phase(self) != "claimed"
                or source is not self._source
                or result is not self._result
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            receipt = self._result_retained_receipt
            _runtime_binding, destination_binding = self._require_runtime_fence_material()
        from branespace.app.services.agent_runs.sequential.response_construction_local_cli_runtime_fence import (
            _require_local_cli_sequential_response_construction_runtime_fence_acknowledged,
        )

        _require_local_cli_sequential_response_construction_runtime_fence_acknowledged(
            destination_binding,
            result_retained_receipt=receipt,
        )
        with self._lock:
            self._require_thread()
            if (
                _terminal_result_phase(self) != "claimed"
                or result is not self._result
                or source is not self._source
                or source._result_ack_seal is not self._source_ack_seal
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._result_transfer_seal = result._claim_seal
            self._result_ack_source_seal = self._source_ack_seal
            self._state = "acknowledged"
            self._scrub_acknowledged_result()

    def _scrub_acknowledged_result(self) -> None:
        result = self._result
        if type(result) is LocalCliSequentialResponseConstructionProductionExecutionResult:
            object.__setattr__(result, "_command_result", None)
            object.__setattr__(result, "_operation", None)
            object.__setattr__(result, "state", "acknowledged")
        self._operation_publication = None
        self._operation_publication_seal = None
        self._cleanup = None
        self._cleanup_projection = None
        self._result_publication = None
        self._live = None
        self._foreground = None
        self._foreground_publication = None
        self._gates = None
        self._result_retention_pair = None
        self._result_retained_receipt = None
        self._runtime_bind_input = None
        self._runtime_fence_material = None
        self._source_ack_seal = None
        self._source = None

    def _require_thread(self) -> None:
        self._thread_guard.require_current()

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 local.cli result handoff material=redacted>"


def _open_local_cli_response_construction_result_handoff() -> (
    _LocalCliSequentialResponseConstructionProductionResultHandoff
):
    return _LocalCliSequentialResponseConstructionProductionResultHandoff(
        _guard=_HANDOFF_GUARD,
    )


__all__: tuple[str, ...] = ()
