"""Exact ADR-123 Run-delegated computer callback service.

The worker supplies only the closed ADR-122 request.  This parent-process
service retains delegation authority, provider/resource selection, physical
admission, durable T1/T2 custody, and the response until the worker protocol's
final callback-delivery window.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from threading import RLock, get_ident
from typing import Any, NoReturn

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalCancelled,
    SequentialComputerOperationApprovalCeremony,
    SequentialComputerOperationApprovalCustody,
    SequentialComputerOperationApprovalDenied,
    SequentialComputerOperationApprovalExpired,
    SequentialComputerOperationApprovalOutcomeUnknown,
    SequentialComputerOperationApprovalOwnerIdentity,
    SequentialComputerOperationApprovalUnavailable,
    SequentialComputerOperationDelegationExpired,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleUnavailable,
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.computer_executions.custody.primitives import (
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    expire_sequential_run_delegation_at_access,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
    SequentialRunComputerOperationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalState,
    invalidate_sequential_computer_operation_approval,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    revalidate_computer_execution_request_against_limits,
)
from branespace.kernel.domain.extensions.runtime import Move
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)

from .contracts import (
    SEQUENTIAL_COMPUTER_CALLBACK_RESULT_MAX_CANONICAL_BYTES,
    SEQUENTIAL_COMPUTER_CALLBACK_RESULT_SCHEMA_ID,
    SequentialComputerCallbackIdentity,
    SequentialComputerCallbackPersistence,
    SequentialComputerCallbackUnavailable,
    SequentialComputerMoveLifecycle,
    SequentialComputerOperationCurrentness,
    SequentialComputerOperationPreparation,
    computer_move_metadata,
    require_delegation_matches_identity,
    validate_run_delegated_request,
)
from .facts import (
    SequentialComputerMoveFacts,
)
from .validation import (
    monotonic_ns as _monotonic_ns,
)
from .validation import (
    new_uuid as _uuid,
)
from .validation import (
    require_known_result as _require_known_result,
)
from .validation import (
    require_preparation_matches_callback as _require_preparation_matches_callback,
)
from .validation import (
    require_timestamp as _require_timestamp,
)
from .validation import (
    require_uuid as _require_uuid,
)
from .validation import (
    timestamp_value as _timestamp_value,
)
from .validation import (
    utc_timestamp as _utc_timestamp,
)


class SequentialComputerDeferredResult:
    """One-use response custody materialized only under delivery currentness."""

    __slots__ = (
        "_delegation",
        "_operation",
        "_owner_thread_id",
        "_persistence",
        "_response",
        "_used",
        "_delivery_observer",
    )

    def __init__(
        self,
        *,
        persistence: SequentialComputerCallbackPersistence,
        delegation: SequentialRunDelegation,
        operation: SequentialRunComputerOperationRecord,
        response: ComputerExecutionResponse,
    ) -> None:
        if (
            type(persistence) is not SequentialComputerCallbackPersistence
            or type(delegation) is not SequentialRunDelegation
            or type(operation) is not SequentialRunComputerOperationRecord
            or operation.state is not SequentialRunComputerOperationState.TERMINAL_RECORDED
            or type(response) is not ComputerExecutionResponse
            or operation.provider_outcome != response.outcome
            or operation.payload["delegation_id"] != delegation.delegation_id
            or operation.payload["delegation_scope_digest"] != delegation.delegation_scope_digest
        ):
            raise TypeError("sequential computer delivery custody is invalid.")
        self._persistence = persistence
        self._delegation = delegation
        self._operation = operation
        self._response = response
        self._owner_thread_id = get_ident()
        self._used = False
        self._delivery_observer = None

    def observe_delivery(self, observer):
        if self._used or self._delivery_observer is not None or not callable(observer):
            raise RuntimeError("Computer delivery observer is unavailable.")
        self._delivery_observer = observer

    def materialize_for_callback_delivery(self) -> Mapping[str, Any]:
        """Strictly reread T2 facts and create the sole worker-visible copy."""

        if get_ident() != self._owner_thread_id or self._used:
            raise RuntimeError("sequential computer result custody is unavailable.")
        self._used = True
        operation = self._persistence.operations.get_operation(self._operation.operation_id)
        delegation = self._persistence.delegations.get(self._delegation.delegation_id)
        if operation != self._operation or delegation != self._delegation:
            raise RuntimeError("sequential computer result currentness is unavailable.")
        allowance_ordinal = operation.payload["allowance_ordinal"]
        allowance_total = delegation.scope.allowance_total
        allowance_remaining = allowance_total - allowance_ordinal
        if (
            delegation.active_operation_id is not None
            or delegation.allowance_reserved != allowance_ordinal
            or delegation.next_allowance_ordinal != allowance_ordinal + 1
            or allowance_remaining < 0
            or delegation.state
            not in {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
            }
            or (delegation.state is SequentialRunDelegationState.EXHAUSTED)
            != (allowance_remaining == 0)
        ):
            raise RuntimeError("sequential computer delivery allowance is invalid.")
        value = freeze_json_like(
            {
                "schema_id": SEQUENTIAL_COMPUTER_CALLBACK_RESULT_SCHEMA_ID,
                "schema_version": 1,
                "allowance_ordinal": allowance_ordinal,
                "allowance_remaining": allowance_remaining,
                "delegation_state": delegation.state.value,
                "response": self._response.payload,
            }
        )
        if len(canonical_json_bytes(value)) > (
            SEQUENTIAL_COMPUTER_CALLBACK_RESULT_MAX_CANONICAL_BYTES
        ):
            raise RuntimeError("sequential computer callback result exceeds its limit.")
        if self._delivery_observer is not None:
            self._delivery_observer(value)
            self._delivery_observer = None
        return value

    def __repr__(self) -> str:
        return "<SequentialComputerDeferredResult redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential computer delivery custody is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("sequential computer delivery custody is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential computer delivery custody is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("sequential computer delivery custody is nonserializable.")


class SequentialAgentComputerCallback:
    """Repeatable, owner-thread-affine computer callback for one live Run."""

    __slots__ = (
        "_active_operation_handoff",
        "_active_operation_id",
        "_approval_ceremony",
        "_currentness",
        "_frozen",
        "_identity",
        "_in_flight",
        "_lifecycle",
        "_lock",
        "_monotonic_now",
        "_new_uuid",
        "_owner_thread_id",
        "_persistence",
        "_poisoned",
        "_process_gates",
        "_retained_custody",
        "_terminal_move",
        "_timestamp_now",
    )

    def __init__(
        self,
        *,
        identity: SequentialComputerCallbackIdentity,
        currentness: SequentialComputerOperationCurrentness,
        persistence: SequentialComputerCallbackPersistence,
        lifecycle: SequentialComputerMoveLifecycle,
        process_gates: ComputerExecutionProcessGates,
        approval_ceremony: SequentialComputerOperationApprovalCeremony | None = None,
        timestamp_now: Callable[[], str] | None = None,
        monotonic_now: Callable[[], int] | None = None,
        new_uuid: Callable[[], str] | None = None,
    ) -> None:
        if type(identity) is not SequentialComputerCallbackIdentity:
            raise TypeError("identity must be exact sequential computer callback identity.")
        if type(persistence) is not SequentialComputerCallbackPersistence:
            raise TypeError("persistence must be exact sequential computer persistence.")
        if type(process_gates) is not ComputerExecutionProcessGates:
            raise TypeError("process_gates must be ComputerExecutionProcessGates.")
        if approval_ceremony is not None and (
            type(approval_ceremony) is not SequentialComputerOperationApprovalCeremony
        ):
            raise TypeError("approval_ceremony must be exact when supplied.")
        if approval_ceremony is not None and not approval_ceremony.owns_live_callback(
            identity=SequentialComputerOperationApprovalOwnerIdentity(
                invocation_id=identity.invocation_id,
                job_id=identity.job_id,
                run_id=identity.run_id,
                delegation_id=identity.delegation_id,
                worker_generation_id=identity.worker_generation_id,
            ),
            process_gates=process_gates,
        ):
            raise TypeError("approval_ceremony belongs to another callback owner.")
        if not callable(getattr(currentness, "prepare_computer_operation", None)):
            raise TypeError("computer currentness is incomplete.")
        if not callable(getattr(lifecycle, "invoke_computer_execution", None)):
            raise TypeError("computer Move lifecycle is incomplete.")
        self._identity = identity
        self._currentness = currentness
        self._persistence = persistence
        self._lifecycle = lifecycle
        self._process_gates = process_gates
        self._approval_ceremony = approval_ceremony
        self._timestamp_now = _utc_timestamp if timestamp_now is None else timestamp_now
        self._monotonic_now = _monotonic_ns if monotonic_now is None else monotonic_now
        self._new_uuid = _uuid if new_uuid is None else new_uuid
        if not all(
            callable(candidate)
            for candidate in (self._timestamp_now, self._monotonic_now, self._new_uuid)
        ):
            raise TypeError("sequential computer callback clocks are invalid.")
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._active_operation_handoff: ComputerResourceOperationHandoff | None = None
        self._active_operation_id: str | None = None
        self._frozen = False
        self._poisoned = False
        self._in_flight = False
        self._terminal_move: Move | None = None
        self._retained_custody: list[tuple[object, ...]] = []

    @property
    def terminal_move(self) -> Move | None:
        with self._lock:
            self._require_owner_thread()
            return self._terminal_move

    def invoke(
        self,
        payload: Mapping[str, Any],
        *,
        callback_ordinal: int | None = None,
    ) -> SequentialComputerDeferredResult:
        """Execute one request matching an already Run-delegated predicate."""

        self._begin_callback()
        physical: PhysicalResourceGateOperationHandoff | None = None
        resource: ComputerResourceOperationHandoff | None = None
        preparation: SequentialComputerOperationPreparation | None = None
        approval_custody: SequentialComputerOperationApprovalCustody | None = None
        approval_invalidation_code = (
            SequentialComputerOperationApprovalInvalidationCode.WORKER_UNAVAILABLE
        )
        facts: SequentialComputerMoveFacts | None = None
        operation_id: str | None = None
        try:
            if callback_ordinal is not None and (
                type(callback_ordinal) is not int or callback_ordinal < 1
            ):
                raise SequentialComputerCallbackUnavailable(
                    "protocol_invalid", "computer_admission_invalid"
                )
            request, predicate = validate_run_delegated_request(
                payload,
                plan=self._identity.computer_plan,
            )
            approval_requirement = predicate["approval_requirement"]
            if approval_requirement not in {"run_delegated", "per_operation"}:
                raise SequentialComputerCallbackUnavailable(
                    "protocol_invalid", "computer_admission_invalid"
                )
            observed_at = _require_timestamp(self._timestamp_now())
            delegation = self._delegation_at_access(observed_at)
            operation_id = _require_uuid(self._new_uuid())
            preparation = self._currentness.prepare_computer_operation(
                delegation=delegation,
                run_id=self._identity.run_id,
                operation_id=operation_id,
            )
            _require_preparation_matches_callback(
                preparation,
                identity=self._identity,
                delegation=delegation,
            )
            try:
                request = revalidate_computer_execution_request_against_limits(
                    request,
                    limits=preparation.provider_limits,
                )
            except Exception as exc:
                raise SequentialComputerCallbackUnavailable(
                    "protocol_invalid", "computer_admission_invalid"
                ) from exc
            if approval_requirement == "per_operation":
                if callback_ordinal is None or self._approval_ceremony is None:
                    raise SequentialComputerCallbackUnavailable(
                        "unavailable", "binding_or_authority_changed"
                    )
                approval_custody = self._approval_ceremony.approve_operation(
                    delegation=delegation,
                    preparation=preparation,
                    request=request,
                    callback_ordinal=callback_ordinal,
                    predicate_ordinal=predicate["predicate_ordinal"],
                )
                approval_invalidation_code = (
                    SequentialComputerOperationApprovalInvalidationCode.DELEGATION_CHANGED
                )
                pre_t1_observed_at = _require_timestamp(self._timestamp_now())
                delegation = self._delegation_at_access(
                    pre_t1_observed_at,
                    approval_custody=approval_custody,
                )
                approval_invalidation_code = (
                    SequentialComputerOperationApprovalInvalidationCode.BINDING_CHANGED
                )
                preparation = self._currentness.prepare_computer_operation(
                    delegation=delegation,
                    run_id=self._identity.run_id,
                    operation_id=operation_id,
                )
                _require_preparation_matches_callback(
                    preparation,
                    identity=self._identity,
                    delegation=delegation,
                )
                try:
                    request = revalidate_computer_execution_request_against_limits(
                        request,
                        limits=preparation.provider_limits,
                    )
                except Exception as exc:
                    raise SequentialComputerCallbackUnavailable(
                        "protocol_invalid", "computer_admission_invalid"
                    ) from exc
            allowance_ordinal = delegation.next_allowance_ordinal
            request_commitment = preparation.operation_request_commitment(
                request=request,
                allowance_ordinal=allowance_ordinal,
            )
            if approval_custody is not None and (
                approval_custody.operation_id != operation_id
                or approval_custody.callback_ordinal != callback_ordinal
                or approval_custody.predicate_ordinal != predicate["predicate_ordinal"]
                or approval_custody.prospective_allowance_ordinal != allowance_ordinal
                or approval_custody.operation_request_commitment != request_commitment
            ):
                raise SequentialComputerOperationApprovalUnavailable(
                    "computer operation approval changed before T1."
                )
            approval_invalidation_code = (
                SequentialComputerOperationApprovalInvalidationCode.WORKER_UNAVAILABLE
            )
            physical = PhysicalResourceGateOperationHandoff()
            acquired = self._process_gates.try_acquire_physical_resource(
                physical_resource_lock_id=delegation.scope.payload["physical_resource_lock_id"],
                operation_id=operation_id,
                handoff=physical,
            )
            if acquired.state is not PhysicalResourceGateAcquireState.ACQUIRED:
                physical.close_proven_pre_t1()
                physical = None
                if acquired.state not in {
                    PhysicalResourceGateAcquireState.BUSY,
                    PhysicalResourceGateAcquireState.QUARANTINED,
                }:
                    raise RuntimeError("computer physical admission result is invalid.")
                raise SequentialComputerCallbackUnavailable(
                    "unavailable", "computer_resource_unavailable"
                )
            physical.claim()
            resource = ComputerResourceOperationHandoff()
            approval_invalidation_code = (
                SequentialComputerOperationApprovalInvalidationCode.BINDING_CHANGED
            )
            preparation.freeze_into(handoff=resource)
            self._publish_active_operation_handoff(
                operation_id=operation_id,
                handoff=resource,
            )
            metadata = computer_move_metadata(
                identity=self._identity,
                binding=preparation.binding,
                delegation_revision_at_admission=delegation.revision + 1,
                allowance_ordinal=allowance_ordinal,
            )
            facts = SequentialComputerMoveFacts(
                identity=self._identity,
                persistence=self._persistence,
                preparation=preparation,
                handoff=resource,
                expected_delegation=delegation,
                expected_callback_ordinal=callback_ordinal,
                approval_custody=approval_custody,
                operation_id=operation_id,
                operation_request_commitment=request_commitment,
                expected_metadata=metadata,
                request=request,
                timestamp_now=self._timestamp_now,
                monotonic_now=self._monotonic_now,
            )
            approval_invalidation_code = (
                SequentialComputerOperationApprovalInvalidationCode.DELEGATION_CHANGED
            )
            result = self._lifecycle.invoke_computer_execution(
                move_metadata=metadata,
                facts=facts,
                execute_effect=facts.execute_effect,
            )
            _require_known_result(
                result,
                facts=facts,
                expected_callback_ordinal=callback_ordinal,
            )
            self._close_confirmed_t2(physical, resource, preparation)
            physical = None
            self._terminal_move = result.move
            assert facts.terminal_delegation is not None
            assert facts.terminal_operation is not None
            return SequentialComputerDeferredResult(
                persistence=self._persistence,
                delegation=facts.terminal_delegation,
                operation=facts.terminal_operation,
                response=result.value.response,
            )
        except SequentialComputerOperationApprovalDenied as exc:
            self._cleanup_proven_pre_t1(
                physical=physical,
                resource=resource,
                preparation=preparation,
            )
            raise SequentialComputerCallbackUnavailable(
                "authority_denied", "computer_operation_approval_denied"
            ) from exc
        except SequentialComputerOperationDelegationExpired as exc:
            self._cleanup_proven_pre_t1(
                physical=physical,
                resource=resource,
                preparation=preparation,
            )
            raise SequentialComputerCallbackUnavailable(
                "protocol_invalid", "computer_delegation_expired"
            ) from exc
        except SequentialComputerOperationApprovalExpired as exc:
            self._cleanup_proven_pre_t1(
                physical=physical,
                resource=resource,
                preparation=preparation,
            )
            raise SequentialComputerCallbackUnavailable(
                "unavailable", "computer_operation_approval_expired"
            ) from exc
        except SequentialComputerOperationApprovalCancelled as exc:
            self._cleanup_proven_pre_t1(
                physical=physical,
                resource=resource,
                preparation=preparation,
            )
            raise SequentialComputerCallbackUnavailable(
                "cancelled", "binding_or_authority_changed"
            ) from exc
        except SequentialComputerOperationApprovalUnavailable as exc:
            self._cleanup_proven_pre_t1(
                physical=physical,
                resource=resource,
                preparation=preparation,
            )
            self._invalidate_known_pre_t1_approval(
                approval_custody,
                facts=facts,
                invalidation_code=approval_invalidation_code,
            )
            raise SequentialComputerCallbackUnavailable(
                "unavailable", "binding_or_authority_changed"
            ) from exc
        except SequentialComputerOperationApprovalOutcomeUnknown as exc:
            self._poisoned = True
            self._cleanup_proven_pre_t1(
                physical=physical,
                resource=resource,
                preparation=preparation,
            )
            raise SequentialMoveOutcomeUnknown(
                "sequential computer operation approval outcome is uncertain."
            ) from exc
        except SequentialMoveOutcomeUnknown:
            self._poisoned = True
            if facts is not None and facts.t2_confirmed:
                self._close_confirmed_t2(physical, resource, preparation)
            else:
                self._quarantine_outcome_unknown(
                    physical=physical,
                    resource=resource,
                    preparation=preparation,
                )
            raise
        except SequentialMoveLifecycleUnavailable as exc:
            self._poisoned = True
            if facts is not None and facts.t2_confirmed:
                self._close_confirmed_t2(physical, resource, preparation)
                raise SequentialComputerCallbackUnavailable(
                    "cancelled", "binding_or_authority_changed"
                ) from exc
            self._cleanup_proven_pre_t1(
                physical=physical,
                resource=resource,
                preparation=preparation,
            )
            if facts is not None and facts.failure_code == "computer_delegation_expired":
                t1_recorded_at = facts.t1_recorded_at
                if t1_recorded_at is None:
                    raise SequentialMoveOutcomeUnknown(
                        "sequential computer T1 expiry time is uncertain."
                    ) from exc
                self._delegation_at_access(
                    t1_recorded_at,
                    approval_custody=approval_custody,
                )
            self._invalidate_known_pre_t1_approval(
                approval_custody,
                facts=facts,
                invalidation_code=(
                    SequentialComputerOperationApprovalInvalidationCode.WORKER_UNAVAILABLE
                    if facts is not None and facts.failure_code == "computer_resource_unavailable"
                    else approval_invalidation_code
                ),
                transitioned_at=(
                    facts.t1_recorded_at
                    if facts is not None
                    and facts.failure_code == "computer_operation_approval_expired"
                    else None
                ),
            )
            raise SequentialComputerCallbackUnavailable(
                "unavailable",
                facts.failure_code
                if facts is not None and facts.failure_code is not None
                else "binding_or_authority_changed",
            ) from exc
        except SequentialComputerCallbackUnavailable:
            self._poisoned = True
            self._cleanup_proven_pre_t1(
                physical=physical,
                resource=resource,
                preparation=preparation,
            )
            self._invalidate_known_pre_t1_approval(
                approval_custody,
                facts=facts,
                invalidation_code=approval_invalidation_code,
            )
            raise
        except Exception as exc:
            self._poisoned = True
            if facts is not None and (
                facts.t1_confirmed or facts.provider_started or facts.t2_attempted
            ):
                self._quarantine_outcome_unknown(
                    physical=physical,
                    resource=resource,
                    preparation=preparation,
                )
                raise SequentialMoveOutcomeUnknown(
                    "sequential computer callback outcome is uncertain."
                ) from exc
            self._cleanup_proven_pre_t1(
                physical=physical,
                resource=resource,
                preparation=preparation,
            )
            self._invalidate_known_pre_t1_approval(
                approval_custody,
                facts=facts,
                invalidation_code=approval_invalidation_code,
            )
            raise SequentialComputerCallbackUnavailable(
                "unavailable", "computer_resource_unavailable"
            ) from exc
        finally:
            with self._lock:
                if (
                    operation_id is not None
                    and self._active_operation_id == operation_id
                    and self._active_operation_handoff is resource
                ):
                    self._active_operation_id = None
                    self._active_operation_handoff = None
                elif self._active_operation_id is not None:
                    self._poisoned = True
                self._in_flight = False

    def request_active_operation_cancellation(self, *, operation_id: str) -> bool:
        """Best-effort exact-operation signal without releasing retained custody."""

        with self._lock:
            if (
                type(operation_id) is not str
                or self._active_operation_id != operation_id
                or self._active_operation_handoff is None
            ):
                return False
            handoff = self._active_operation_handoff
        try:
            result = handoff.request_cancellation(operation_id=operation_id)
        except BaseException:
            return False
        return result if type(result) is bool else False

    def freeze(self) -> None:
        with self._lock:
            self._require_owner_thread()
            if self._in_flight:
                self._poisoned = True
                raise SequentialComputerCallbackUnavailable(
                    "unavailable", "binding_or_authority_changed"
                )
            self._frozen = True

    def _invalidate_known_pre_t1_approval(
        self,
        custody: SequentialComputerOperationApprovalCustody | None,
        *,
        facts: SequentialComputerMoveFacts | None,
        invalidation_code: SequentialComputerOperationApprovalInvalidationCode,
        transitioned_at: str | None = None,
    ) -> None:
        if custody is None or (facts is not None and facts.t1_confirmed):
            return
        try:
            custody.invalidate_before_t1(
                invalidation_code=invalidation_code,
                transitioned_at=(
                    _require_timestamp(self._timestamp_now())
                    if transitioned_at is None
                    else _require_timestamp(transitioned_at)
                ),
            )
        except SequentialComputerOperationApprovalExpired as exc:
            raise SequentialComputerCallbackUnavailable(
                "unavailable", "computer_operation_approval_expired"
            ) from exc
        except SequentialComputerOperationApprovalCancelled as exc:
            raise SequentialComputerCallbackUnavailable(
                "cancelled", "binding_or_authority_changed"
            ) from exc
        except SequentialComputerOperationApprovalOutcomeUnknown as exc:
            raise SequentialMoveOutcomeUnknown(
                "sequential computer operation approval outcome is uncertain."
            ) from exc

    def _delegation_at_access(
        self,
        observed_at: str,
        *,
        approval_custody: SequentialComputerOperationApprovalCustody | None = None,
    ) -> SequentialRunDelegation:
        current = self._persistence.delegations.get(self._identity.delegation_id)
        if current is None:
            raise SequentialComputerCallbackUnavailable(
                "binding_changed", "binding_or_authority_changed"
            )
        require_delegation_matches_identity(current, identity=self._identity)
        if current.state is SequentialRunDelegationState.ACTIVE and (
            _timestamp_value(observed_at) >= _timestamp_value(current.scope.expires_at)
        ):
            current = self._expire_delegation_once(
                current,
                observed_at=observed_at,
                approval_custody=approval_custody,
            )
        if current.state is SequentialRunDelegationState.EXPIRED:
            raise SequentialComputerCallbackUnavailable(
                "protocol_invalid", "computer_delegation_expired"
            )
        if current.state is SequentialRunDelegationState.EXHAUSTED:
            raise SequentialComputerCallbackUnavailable(
                "protocol_invalid", "computer_delegation_exhausted"
            )
        if current.state is SequentialRunDelegationState.QUARANTINED:
            raise SequentialMoveOutcomeUnknown("sequential computer delegation is quarantined.")
        if current.state in {
            SequentialRunDelegationState.REVOKED,
            SequentialRunDelegationState.CLOSED,
        }:
            raise SequentialComputerCallbackUnavailable("cancelled", "binding_or_authority_changed")
        if (
            current.state is not SequentialRunDelegationState.ACTIVE
            or current.active_operation_id is not None
            or current.allowance_reserved >= current.scope.allowance_total
            or current.next_allowance_ordinal != current.allowance_reserved + 1
        ):
            raise SequentialComputerCallbackUnavailable(
                "unavailable", "binding_or_authority_changed"
            )
        return current

    def _expire_delegation_once(
        self,
        current: SequentialRunDelegation,
        *,
        observed_at: str,
        approval_custody: SequentialComputerOperationApprovalCustody | None,
    ) -> SequentialRunDelegation:
        replacement = expire_sequential_run_delegation_at_access(
            current,
            expected_revision=current.revision,
            observed_at=observed_at,
        )
        scope = None
        terminal_approval: SequentialComputerOperationApproval | None = None
        try:
            with runtime_currentness_transaction(self._persistence.transactions) as scope:
                terminal_approval = self._invalidate_pending_approval_for_expiry(
                    scope=scope,
                    current=current,
                    approval_custody=approval_custody,
                    transitioned_at=observed_at,
                )
                persisted = self._persistence.delegations.compare_and_set(
                    scope=scope,
                    expected_revision=current.revision,
                    expected_state=current.state,
                    replacement=replacement,
                )
                if persisted != replacement:
                    raise ValueError("delegation expiry RETURNING value is invalid.")
        except TransactionOutcomeUnknownError as exc:
            raise SequentialMoveOutcomeUnknown(
                "sequential computer expiry outcome is uncertain."
            ) from exc
        except Exception as exc:
            try:
                self._persistence.transactions.require_rolled_back(scope)
            except Exception as rollback_error:
                raise SequentialMoveOutcomeUnknown(
                    "sequential computer expiry outcome is uncertain."
                ) from rollback_error
            raise SequentialComputerCallbackUnavailable(
                "unavailable", "binding_or_authority_changed"
            ) from exc
        if self._persistence.delegations.get(current.delegation_id) != replacement:
            raise SequentialMoveOutcomeUnknown("sequential computer expiry readback is uncertain.")
        if terminal_approval is not None and (
            self._persistence.approvals.get_by_id(terminal_approval.approval_id)
            != terminal_approval
        ):
            raise SequentialMoveOutcomeUnknown(
                "sequential computer approval expiry readback is uncertain."
            )
        return replacement

    def _invalidate_pending_approval_for_expiry(
        self,
        *,
        scope: TransactionScope,
        current: SequentialRunDelegation,
        approval_custody: SequentialComputerOperationApprovalCustody | None,
        transitioned_at: str,
    ) -> SequentialComputerOperationApproval | None:
        pending = self._persistence.approvals.get_nonterminal_for_run(self._identity.run_id)
        if pending is None:
            if approval_custody is not None:
                raise ValueError("approved computer operation disappeared before expiry.")
            return None
        payload = pending.payload
        if (
            pending.state is not SequentialComputerOperationApprovalState.APPROVED
            or payload["invocation_id"] != self._identity.invocation_id
            or payload["job_id"] != self._identity.job_id
            or payload["run_id"] != self._identity.run_id
            or payload["delegation_id"] != current.delegation_id
            or payload["worker_generation_id"] != self._identity.worker_generation_id
            or payload["expected_delegation_revision"] != current.revision
            or payload["prospective_allowance_ordinal"] != current.next_allowance_ordinal
            or (
                approval_custody is not None
                and (
                    pending.approval_id != approval_custody.approval_id
                    or payload["operation_id"] != approval_custody.operation_id
                    or payload["callback_ordinal"] != approval_custody.callback_ordinal
                    or payload["predicate_ordinal"] != approval_custody.predicate_ordinal
                )
            )
        ):
            raise ValueError("pending computer approval lineage is invalid at expiry.")
        replacement = invalidate_sequential_computer_operation_approval(
            pending,
            invalidation_code=(
                SequentialComputerOperationApprovalInvalidationCode.DELEGATION_CHANGED
            ),
            transitioned_at=transitioned_at,
        )
        persisted = self._persistence.approvals.compare_and_set(
            scope=scope,
            expected=pending,
            replacement=replacement,
        )
        if persisted != replacement:
            raise ValueError("computer approval expiry RETURNING value is invalid.")
        return replacement

    def _cleanup_proven_pre_t1(
        self,
        *,
        physical: PhysicalResourceGateOperationHandoff | None,
        resource: ComputerResourceOperationHandoff | None,
        preparation: SequentialComputerOperationPreparation | None,
    ) -> None:
        resource_closed = resource is None
        try:
            if resource is not None:
                resource.close_proven_pre_t1()
                resource_closed = True
            if resource_closed and physical is not None:
                physical.close_proven_pre_t1()
        except BaseException:
            self._retained_custody.append((physical, resource, preparation))

    def _close_confirmed_t2(
        self,
        physical: PhysicalResourceGateOperationHandoff | None,
        resource: ComputerResourceOperationHandoff | None,
        preparation: SequentialComputerOperationPreparation | None,
    ) -> None:
        if physical is None:
            return
        try:
            physical.close_after_confirmed_t2()
        except BaseException:
            self._retained_custody.append((physical, resource, preparation))

    def _quarantine_outcome_unknown(
        self,
        *,
        physical: PhysicalResourceGateOperationHandoff | None,
        resource: ComputerResourceOperationHandoff | None,
        preparation: SequentialComputerOperationPreparation | None,
    ) -> None:
        physical_quarantined = False
        catalog_fenced = False
        physical_abandoned = physical is None
        try:
            if physical is not None:
                physical.quarantine_post_t1()
                physical_quarantined = True
            if physical_quarantined and preparation is not None:
                preparation.retain_process_local_quarantine()
                catalog_fenced = True
            if catalog_fenced and physical is not None:
                physical.abandon_post_t1()
                physical_abandoned = True
        except BaseException:
            pass
        if physical is not None and not (
            physical_quarantined and catalog_fenced and physical_abandoned
        ):
            self._retained_custody.append((physical, resource, preparation))

    def _begin_callback(self) -> None:
        with self._lock:
            self._require_owner_thread()
            if self._frozen or self._poisoned or self._in_flight:
                self._poisoned = True
                raise SequentialComputerCallbackUnavailable(
                    "unavailable", "binding_or_authority_changed"
                )
            self._in_flight = True

    def _publish_active_operation_handoff(
        self,
        *,
        operation_id: str,
        handoff: ComputerResourceOperationHandoff,
    ) -> None:
        """Publish the frozen supervisor custody before any durable T1 can exist."""

        with self._lock:
            if (
                not self._in_flight
                or self._active_operation_id is not None
                or self._active_operation_handoff is not None
                or type(handoff) is not ComputerResourceOperationHandoff
            ):
                self._poisoned = True
                raise SequentialComputerCallbackUnavailable(
                    "unavailable", "binding_or_authority_changed"
                )
            self._active_operation_id = _require_uuid(operation_id)
            self._active_operation_handoff = handoff

    def _require_owner_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            self._poisoned = True
            raise SequentialComputerCallbackUnavailable(
                "unavailable", "binding_or_authority_changed"
            )


__all__ = [
    "SequentialAgentComputerCallback",
    "SequentialComputerDeferredResult",
]
