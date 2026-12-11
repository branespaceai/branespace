from __future__ import annotations

import hmac
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import RFC_4122, UUID

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
    ComputerResourcePreparationIdentity,
    MountedComputerResourceIdentityDrift,
    MountedComputerResourceIdentityDriftCode,
    MountedComputerResourcesUnavailable,
    PreparedComputerResource,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    computer_execution_http_idempotency_request_digest,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    ComputerExecutionDirectResultState,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionResponse,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
)

from ..approvals.packets import (
    parse_unique_computer_execution_challenge_packet,
    verify_computer_execution_challenge_packet,
)
from ..approvals.resource_preparations import (
    ComputerResourcePreparationSnapshot,
    snapshot_prepared_computer_resource,
)
from ..custody.gates import (
    ComputerExecutionProcessGateShutdownFinalizer,
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
)
from ..custody.live_challenge_owners import release_live_computer_challenge_owner
from ..persistence.operations import (
    ComputerExecutionHttpIdempotency,
    ComputerExecutionPersistenceUnavailableError,
    ComputerExecutionT1PersistenceState,
    access_durable_challenge,
    classify_http_duplicate,
    confirm_t1,
    confirm_t2,
    invalidate_approved_challenge,
    persist_t1,
    persist_t2,
    read_durable_challenge,
)
from .dtos import ExecuteSupervisedComputerCommand
from .queries import (
    durable_quarantined_computer_resource_lock_ids,
    get_quarantining_computer_execution_for_physical_resource,
)
from .results import (
    _CHALLENGE_EXPIRED_REASON,
    _CHALLENGE_NOT_APPROVED_REASON,
    _CHALLENGE_NOT_FOUND_REASON,
    _INVALID_COMMAND_REASON,
    _PERSISTENCE_UNAVAILABLE_REASON,
    _RESOURCE_BUSY_REASON,
    _RESOURCE_QUARANTINED_REASON,
    _RUNTIME_UNAVAILABLE_REASON,
    _direct_result,
    _result_from_duplicate_classification,
    _result_from_non_written_t1,
    _snapshot_provider_response,
)

_IDEMPOTENCY_TTL = timedelta(hours=24)

_MAX_SIGNED_64_BIT_INTEGER = (1 << 63) - 1

_DRIFT_INVALIDATION_CODES = {
    MountedComputerResourceIdentityDriftCode.GENERATION_CHANGED: (
        ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED
    ),
    MountedComputerResourceIdentityDriftCode.BINDING_CHANGED: (
        ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED
    ),
    MountedComputerResourceIdentityDriftCode.POLICY_CHANGED: (
        ComputerSupervisedChallengeInvalidationCode.POLICY_CHANGED
    ),
    MountedComputerResourceIdentityDriftCode.LIMITS_CHANGED: (
        ComputerSupervisedChallengeInvalidationCode.LIMITS_CHANGED
    ),
}


@dataclass(slots=True)
class _ExecutionCustody:
    challenge_id: str | None = None
    operation_id: str | None = None
    http_lease: Any | None = None
    physical_handoff: PhysicalResourceGateOperationHandoff | Any | None = None
    catalog: Any | None = None
    preparation: PreparedComputerResource | Any | None = None
    handoff: ComputerResourceOperationHandoff | Any | None = None
    response: ComputerExecutionResponse | None = None
    t1_started: bool = False
    t1_proven_rollback: bool = False
    t1_confirmed: bool = False
    provider_started: bool = False
    t2_attempted: bool = False
    t2_confirmed: bool = False
    physical_quarantine_acknowledged: bool = False
    catalog_fence_acknowledged: bool = False


class _DirectSupervisedComputerExecutionLifecycle:
    __slots__ = ()

    def _execute_supervised(
        self,
        *,
        command: ExecuteSupervisedComputerCommand,
        custody: _ExecutionCustody,
    ) -> ComputerExecutionDirectResult:
        if type(command) is not ExecuteSupervisedComputerCommand:
            return _direct_result(
                state=ComputerExecutionDirectResultState.COMMAND_DENIED,
                reason_code=_INVALID_COMMAND_REASON,
            )

        parsed = parse_unique_computer_execution_challenge_packet(command.packet_payload)
        if parsed is None:
            return _direct_result(
                state=ComputerExecutionDirectResultState.COMMAND_DENIED,
                reason_code=_INVALID_COMMAND_REASON,
            )
        custody.challenge_id = parsed.challenge_id

        try:
            challenge = read_durable_challenge(
                app_home=self._app_home,
                storage_provider=self._storage_provider,
                challenge_id=parsed.challenge_id,
            )
        except ComputerExecutionPersistenceUnavailableError:
            return _direct_result(
                state=ComputerExecutionDirectResultState.UNAVAILABLE,
                challenge_id=parsed.challenge_id,
                reason_code=_PERSISTENCE_UNAVAILABLE_REASON,
            )
        if challenge is None:
            return _direct_result(
                state=ComputerExecutionDirectResultState.CHALLENGE_REQUIRED,
                challenge_id=parsed.challenge_id,
                reason_code=_CHALLENGE_NOT_FOUND_REASON,
            )
        verified = verify_computer_execution_challenge_packet(
            parsed=parsed,
            challenge=challenge,
        )
        if verified is None or not _command_matches_challenge(
            command=command,
            challenge=verified.challenge,
        ):
            return _direct_result(
                state=ComputerExecutionDirectResultState.COMMAND_DENIED,
                challenge_id=parsed.challenge_id,
                reason_code=_INVALID_COMMAND_REASON,
            )
        challenge = verified.challenge
        if command.idempotency_key is not None and hmac.compare_digest(
            command.idempotency_key.encode("utf-8"),
            verified.packet.challenge_token.to_transport_value().encode("ascii"),
        ):
            return _direct_result(
                state=ComputerExecutionDirectResultState.COMMAND_DENIED,
                challenge_id=challenge.challenge_id,
                reason_code=_INVALID_COMMAND_REASON,
            )

        http_idempotency: ComputerExecutionHttpIdempotency | None = None
        if command.command_origin == "local.http":
            assert command.idempotency_key is not None
            http_idempotency = self._http_idempotency(
                challenge=challenge,
                idempotency_key=command.idempotency_key,
            )
            duplicate = classify_http_duplicate(
                app_home=self._app_home,
                storage_provider=self._storage_provider,
                challenge=challenge,
                idempotency=http_idempotency,
            )
            duplicate_result = _result_from_duplicate_classification(
                challenge=challenge,
                classification=duplicate,
            )
            if duplicate_result is not None:
                return duplicate_result

            custody.http_lease = self._process_gates.acquire_http_idempotency(
                scope=http_idempotency.scope,
                idempotency_key=http_idempotency.idempotency_key,
            )
            http_idempotency = self._http_idempotency(
                challenge=challenge,
                idempotency_key=command.idempotency_key,
            )
            duplicate = classify_http_duplicate(
                app_home=self._app_home,
                storage_provider=self._storage_provider,
                challenge=challenge,
                idempotency=http_idempotency,
            )
            duplicate_result = _result_from_duplicate_classification(
                challenge=challenge,
                classification=duplicate,
            )
            if duplicate_result is not None:
                return self._finish_proven_pre_t1(
                    custody=custody,
                    result=duplicate_result,
                )

        accessed = access_durable_challenge(
            app_home=self._app_home,
            storage_provider=self._storage_provider,
            challenge_id=challenge.challenge_id,
            now=self._timestamp_now(),
        )
        if accessed is None:
            return self._finish_proven_pre_t1(
                custody=custody,
                result=_direct_result(
                    state=ComputerExecutionDirectResultState.CHALLENGE_REQUIRED,
                    challenge_id=challenge.challenge_id,
                    reason_code=_CHALLENGE_NOT_FOUND_REASON,
                ),
            )
        verified = verify_computer_execution_challenge_packet(
            parsed=parsed,
            challenge=accessed,
        )
        if verified is None or not _command_matches_challenge(
            command=command,
            challenge=verified.challenge,
        ):
            return self._finish_proven_pre_t1(
                custody=custody,
                result=_direct_result(
                    state=ComputerExecutionDirectResultState.COMMAND_DENIED,
                    challenge_id=challenge.challenge_id,
                    reason_code=_INVALID_COMMAND_REASON,
                ),
            )
        challenge = verified.challenge
        if challenge.state is ComputerSupervisedChallengeState.EXPIRED:
            return self._finish_proven_pre_t1(
                custody=custody,
                result=_direct_result(
                    state=ComputerExecutionDirectResultState.CHALLENGE_EXPIRED,
                    challenge_id=challenge.challenge_id,
                    reason_code=_CHALLENGE_EXPIRED_REASON,
                ),
            )
        if challenge.state is not ComputerSupervisedChallengeState.APPROVED:
            return self._finish_proven_pre_t1(
                custody=custody,
                result=_direct_result(
                    state=ComputerExecutionDirectResultState.APPROVAL_DENIED,
                    challenge_id=challenge.challenge_id,
                    reason_code=_CHALLENGE_NOT_APPROVED_REASON,
                ),
            )
        operation_id = self._new_uuid()
        authority_id = self._new_uuid()
        custody.operation_id = operation_id
        custody.physical_handoff = PhysicalResourceGateOperationHandoff()
        physical_acquisition = self._process_gates.try_acquire_physical_resource(
            physical_resource_lock_id=challenge.physical_resource_lock_id,
            operation_id=operation_id,
            handoff=custody.physical_handoff,
            http_idempotency_lease=custody.http_lease,
        )
        if physical_acquisition.state is PhysicalResourceGateAcquireState.BUSY:
            return self._finish_proven_pre_t1(
                custody=custody,
                result=_direct_result(
                    state=ComputerExecutionDirectResultState.UNAVAILABLE,
                    challenge_id=challenge.challenge_id,
                    reason_code=_RESOURCE_BUSY_REASON,
                ),
            )
        if physical_acquisition.state is PhysicalResourceGateAcquireState.QUARANTINED:
            quarantining_operation_id = self._process_gates.quarantined_operation_id(
                physical_resource_lock_id=challenge.physical_resource_lock_id,
            )
            if quarantining_operation_id is None:
                result = _direct_result(
                    state=ComputerExecutionDirectResultState.UNAVAILABLE,
                    challenge_id=challenge.challenge_id,
                    reason_code=_RUNTIME_UNAVAILABLE_REASON,
                )
            else:
                result = _direct_result(
                    state=ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
                    challenge_id=challenge.challenge_id,
                    operation_id=quarantining_operation_id,
                    reason_code=_RESOURCE_QUARANTINED_REASON,
                )
            return self._finish_proven_pre_t1(custody=custody, result=result)
        if physical_acquisition.state is not PhysicalResourceGateAcquireState.ACQUIRED:
            raise RuntimeError("physical-resource admission result is invalid.")
        custody.physical_handoff.claim()

        first_quarantine_snapshot = durable_quarantined_computer_resource_lock_ids(
            home=self._app_home,
            storage_provider=self._storage_provider,
        )
        quarantine_result = self._selected_durable_quarantine_result(
            challenge=challenge,
            durable_quarantine_ids=first_quarantine_snapshot,
        )
        if quarantine_result is not None:
            return self._finish_proven_pre_t1(
                custody=custody,
                result=quarantine_result,
            )

        identity = ComputerResourcePreparationIdentity(
            host_generation_id=challenge.host_generation_id,
            resource_reference=challenge.resource_reference,
            physical_resource_lock_id=challenge.physical_resource_lock_id,
            binding_digest=challenge.binding_digest,
            policy_digest=challenge.policy_digest,
            limits_digest=challenge.limits_digest,
        )
        catalog = self._current_catalog()
        custody.catalog = catalog
        try:
            preparation = catalog.prepare_resource(
                resource_reference=challenge.resource_reference,
                identity=identity,
                durable_quarantined_physical_resource_lock_ids=(first_quarantine_snapshot),
            )
        except MountedComputerResourceIdentityDrift as drift:
            return self._invalidate_drift_and_finish(
                custody=custody,
                challenge=challenge,
                code=_drift_invalidation_code(drift.code),
            )
        except MountedComputerResourcesUnavailable:
            return self._finish_proven_pre_t1(
                custody=custody,
                result=_direct_result(
                    state=ComputerExecutionDirectResultState.UNAVAILABLE,
                    challenge_id=challenge.challenge_id,
                    reason_code=_RUNTIME_UNAVAILABLE_REASON,
                ),
            )
        custody.preparation = preparation

        prepared_snapshot, observed_drift = _snapshot_preparation(
            preparation=preparation,
            challenge=challenge,
        )
        if observed_drift is not None:
            return self._invalidate_drift_and_finish(
                custody=custody,
                challenge=challenge,
                code=observed_drift,
            )
        if prepared_snapshot is None:
            raise RuntimeError("prepared computer resource snapshot is unavailable.")
        if verified.contract_id != prepared_snapshot.binding.contract_id:
            return self._finish_proven_pre_t1(
                custody=custody,
                result=_direct_result(
                    state=ComputerExecutionDirectResultState.COMMAND_DENIED,
                    challenge_id=challenge.challenge_id,
                    reason_code=_INVALID_COMMAND_REASON,
                ),
            )

        second_quarantine_snapshot = durable_quarantined_computer_resource_lock_ids(
            home=self._app_home,
            storage_provider=self._storage_provider,
        )
        quarantine_result = self._selected_durable_quarantine_result(
            challenge=challenge,
            durable_quarantine_ids=second_quarantine_snapshot,
        )
        if quarantine_result is not None:
            return self._finish_proven_pre_t1(
                custody=custody,
                result=quarantine_result,
            )

        custody.handoff = ComputerResourceOperationHandoff()
        try:
            catalog.freeze_prepared_resource(
                preparation=preparation,
                operation_id=operation_id,
                durable_quarantined_physical_resource_lock_ids=(second_quarantine_snapshot),
                handoff=custody.handoff,
            )
        except MountedComputerResourceIdentityDrift as drift:
            return self._invalidate_drift_and_finish(
                custody=custody,
                challenge=challenge,
                code=_drift_invalidation_code(drift.code),
            )
        except MountedComputerResourcesUnavailable:
            return self._finish_proven_pre_t1(
                custody=custody,
                result=_direct_result(
                    state=ComputerExecutionDirectResultState.UNAVAILABLE,
                    challenge_id=challenge.challenge_id,
                    reason_code=_RUNTIME_UNAVAILABLE_REASON,
                ),
            )
        release_live_computer_challenge_owner(
            app_home=self._app_home,
            authority_scope=challenge.authority_scope,
            physical_resource_lock_id=challenge.physical_resource_lock_id,
            challenge_id=challenge.challenge_id,
            profile="direct",
        )

        recorded_at = self._timestamp_now()
        if command.command_origin == "local.http":
            assert command.idempotency_key is not None
            http_idempotency = self._http_idempotency_at(
                challenge=challenge,
                idempotency_key=command.idempotency_key,
                now=recorded_at,
            )
        else:
            http_idempotency = None

        custody.t1_started = True
        try:
            t1_result = persist_t1(
                app_home=self._app_home,
                storage_provider=self._storage_provider,
                approved_challenge=challenge,
                authority_id=authority_id,
                operation_id=operation_id,
                binding=prepared_snapshot.binding,
                policy=prepared_snapshot.policy,
                limits=prepared_snapshot.limits,
                recorded_at=recorded_at,
                http_idempotency=http_idempotency,
            )
        except ComputerExecutionPersistenceUnavailableError:
            custody.t1_proven_rollback = True
            return self._finish_proven_pre_t1(
                custody=custody,
                result=_direct_result(
                    state=ComputerExecutionDirectResultState.UNAVAILABLE,
                    challenge_id=challenge.challenge_id,
                    reason_code=_PERSISTENCE_UNAVAILABLE_REASON,
                ),
            )

        if t1_result.state is not ComputerExecutionT1PersistenceState.WRITTEN:
            custody.t1_proven_rollback = True
            return self._finish_proven_pre_t1(
                custody=custody,
                result=_result_from_non_written_t1(
                    challenge=challenge,
                    result=t1_result,
                ),
            )
        if t1_result.receipt is None:
            raise RuntimeError("written T1 result lacks its receipt.")

        t1 = confirm_t1(
            app_home=self._app_home,
            storage_provider=self._storage_provider,
            receipt=t1_result.receipt,
        )
        custody.t1_confirmed = True

        self._close_http_lease(custody)
        assert custody.handoff is not None
        custody.handoff.claim()

        observed_monotonic_ns = self._monotonic_now()
        deadline_monotonic_ns = (
            observed_monotonic_ns + prepared_snapshot.limits.deadline_milliseconds * 1_000_000
        )
        if deadline_monotonic_ns > _MAX_SIGNED_64_BIT_INTEGER:
            raise RuntimeError("computer execution deadline is unavailable.")

        custody.provider_started = True
        response_value = custody.handoff.invoke(
            request=verified.request,
            deadline_monotonic_ns=deadline_monotonic_ns,
            limits=prepared_snapshot.limits,
        )
        custody.response = _snapshot_provider_response(
            value=response_value,
            contract_id=prepared_snapshot.binding.contract_id,
        )
        response_value = None

        t2_recorded_at = self._timestamp_now()
        if custody.t2_attempted:
            raise RuntimeError("terminal persistence has already been attempted.")
        custody.t2_attempted = True
        t2_receipt = persist_t2(
            app_home=self._app_home,
            storage_provider=self._storage_provider,
            t1=t1,
            response=custody.response,
            recorded_at=t2_recorded_at,
        )
        confirm_t2(
            app_home=self._app_home,
            storage_provider=self._storage_provider,
            receipt=t2_receipt,
        )
        custody.t2_confirmed = True

        self._close_physical_after_confirmed_t2(custody)
        response = custody.response
        custody.response = None
        assert response is not None
        return _direct_result(
            state=ComputerExecutionDirectResultState.SUCCEEDED,
            challenge_id=challenge.challenge_id,
            operation_id=operation_id,
            provider_response=response,
        )

    def _http_idempotency(
        self,
        *,
        challenge: ComputerSupervisedChallenge,
        idempotency_key: str,
    ) -> ComputerExecutionHttpIdempotency:
        return self._http_idempotency_at(
            challenge=challenge,
            idempotency_key=idempotency_key,
            now=self._timestamp_now(),
        )

    def _http_idempotency_at(
        self,
        *,
        challenge: ComputerSupervisedChallenge,
        idempotency_key: str,
        now: str,
    ) -> ComputerExecutionHttpIdempotency:
        now_value = datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        scope = CommandIdempotencyScope(
            command_name=COMPUTER_EXECUTION_COMMAND_NAME,
            command_origin="local.http",
            authority_scope=challenge.authority_scope,
            profile_namespace=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
            caller_plugin_id=None,
            capability_name=None,
            requested_provider_id=None,
        )
        request_digest = computer_execution_http_idempotency_request_digest(
            binding_digest=challenge.binding_digest,
            challenge_id=challenge.challenge_id,
            plan_commitment=challenge.plan_commitment,
            request_schema_id=challenge.request_schema_id,
            authority_scope=challenge.authority_scope,
        )
        return ComputerExecutionHttpIdempotency(
            scope=scope,
            idempotency_key=idempotency_key,
            request_digest=request_digest,
            now=now,
            expires_at=_timestamp(now_value + _IDEMPOTENCY_TTL),
        )

    def _selected_durable_quarantine_result(
        self,
        *,
        challenge: ComputerSupervisedChallenge,
        durable_quarantine_ids: tuple[str, ...],
    ) -> ComputerExecutionDirectResult | None:
        if challenge.physical_resource_lock_id not in durable_quarantine_ids:
            return None
        operation = get_quarantining_computer_execution_for_physical_resource(
            home=self._app_home,
            storage_provider=self._storage_provider,
            physical_resource_lock_id=challenge.physical_resource_lock_id,
        )
        if operation is None:
            return _direct_result(
                state=ComputerExecutionDirectResultState.UNAVAILABLE,
                challenge_id=challenge.challenge_id,
                reason_code=_RUNTIME_UNAVAILABLE_REASON,
            )
        return _direct_result(
            state=ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
            challenge_id=challenge.challenge_id,
            operation_id=operation.operation_id,
            reason_code=_RESOURCE_QUARANTINED_REASON,
        )

    def _invalidate_drift_and_finish(
        self,
        *,
        custody: _ExecutionCustody,
        challenge: ComputerSupervisedChallenge,
        code: ComputerSupervisedChallengeInvalidationCode,
    ) -> ComputerExecutionDirectResult:
        invalidate_approved_challenge(
            app_home=self._app_home,
            storage_provider=self._storage_provider,
            expected=challenge,
            transitioned_at=self._timestamp_now(),
            invalidation_code=code,
        )
        return self._finish_proven_pre_t1(
            custody=custody,
            result=_direct_result(
                state=ComputerExecutionDirectResultState.APPROVAL_DENIED,
                challenge_id=challenge.challenge_id,
                reason_code=code.value,
            ),
        )

    def _finish_proven_pre_t1(
        self,
        *,
        custody: _ExecutionCustody,
        result: ComputerExecutionDirectResult,
    ) -> ComputerExecutionDirectResult:
        cleanup_error = self._cleanup_proven_pre_t1(custody)
        if cleanup_error is not None:
            raise cleanup_error
        return result

    def _cleanup_after_failure(
        self,
        custody: _ExecutionCustody,
    ) -> BaseException | None:
        custody.response = None
        if custody.t1_started and not custody.t1_proven_rollback and not custody.t2_confirmed:
            return self._quarantine_uncertain_execution(custody)
        if custody.t2_confirmed:
            return self._cleanup_after_confirmed_t2(custody)
        return self._cleanup_proven_pre_t1(custody)

    def _cleanup_proven_pre_t1(
        self,
        custody: _ExecutionCustody,
    ) -> BaseException | None:
        first_error: BaseException | None = None
        handoff_close_acknowledged = custody.handoff is None
        if custody.handoff is not None:
            try:
                custody.handoff.close_proven_pre_t1()
                custody.handoff = None
                handoff_close_acknowledged = True
            except BaseException as error:
                first_error = error
                self._retain_unfenced_custody(custody)
        if handoff_close_acknowledged and custody.physical_handoff is not None:
            try:
                custody.physical_handoff.close_proven_pre_t1()
                custody.physical_handoff = None
            except BaseException as error:
                if first_error is None:
                    first_error = error
                self._retain_unfenced_custody(custody)
        if custody.http_lease is not None:
            try:
                custody.http_lease.close()
                custody.http_lease = None
            except BaseException as error:
                if first_error is None:
                    first_error = error
                self._retain_unfenced_custody(custody)
        return first_error

    def _quarantine_uncertain_execution(
        self,
        custody: _ExecutionCustody,
    ) -> BaseException | None:
        first_error: BaseException | None = None
        if custody.physical_handoff is not None:
            try:
                custody.physical_handoff.quarantine_post_t1()
                custody.physical_quarantine_acknowledged = True
            except BaseException as error:
                first_error = error
        if (
            custody.physical_quarantine_acknowledged
            and custody.preparation is not None
            and not custody.catalog_fence_acknowledged
        ):
            try:
                active_catalog = (
                    custody.catalog if custody.catalog is not None else self._current_catalog()
                )
                active_catalog.retain_process_local_quarantine(custody.preparation)
                custody.catalog_fence_acknowledged = True
            except BaseException as error:
                if first_error is None:
                    first_error = error
        if custody.catalog_fence_acknowledged and custody.physical_handoff is not None:
            try:
                custody.physical_handoff.abandon_post_t1()
                custody.physical_handoff = None
            except BaseException as error:
                if first_error is None:
                    first_error = error
                self._retain_unfenced_custody(custody)
        elif not custody.catalog_fence_acknowledged:
            self._retain_unfenced_custody(custody)
        if custody.http_lease is not None:
            try:
                custody.http_lease.close()
                custody.http_lease = None
            except BaseException as error:
                if first_error is None:
                    first_error = error
                self._retain_unfenced_custody(custody)
        return first_error

    def _retain_unfenced_custody(self, custody: _ExecutionCustody) -> None:
        with self._unfenced_custody_lock:
            if all(retained is not custody for retained in self._unfenced_custodies):
                self._unfenced_custodies.append(custody)

    def _retry_retained_custodies(
        self,
        *,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer | Any,
        deadline: float,
    ) -> None:
        with self._unfenced_custody_lock:
            retained_snapshot = tuple(self._unfenced_custodies)
        for custody in retained_snapshot:
            if custody.t2_confirmed:
                self._retry_confirmed_t2_custody(
                    custody,
                    finalizer=finalizer,
                )
            elif custody.t1_started and not custody.t1_proven_rollback:
                self._retry_uncertain_custody(
                    custody,
                    finalizer=finalizer,
                    deadline=deadline,
                )
            else:
                self._retry_proven_pre_t1_custody(
                    custody,
                    finalizer=finalizer,
                    deadline=deadline,
                )
            self._discard_released_custody(custody)

    def _retry_uncertain_custody(
        self,
        custody: _ExecutionCustody,
        *,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer | Any,
        deadline: float,
    ) -> None:
        if custody.physical_handoff is not None and not custody.physical_quarantine_acknowledged:
            try:
                finalizer.quarantine_physical_post_t1(custody.physical_handoff)
                custody.physical_quarantine_acknowledged = True
            except BaseException:
                pass
        if (
            custody.physical_quarantine_acknowledged
            and not custody.catalog_fence_acknowledged
            and custody.preparation is not None
            and _remaining_shutdown_seconds(deadline) > 0.0
        ):
            # This fence is synchronous and internally bounded but not
            # caller-preemptible. Never start it at zero budget; after it
            # returns, finish_shutdown forwards only the actual remainder.
            try:
                active_catalog = (
                    custody.catalog if custody.catalog is not None else self._current_catalog()
                )
                active_catalog.retain_process_local_quarantine(custody.preparation)
                custody.catalog_fence_acknowledged = True
            except BaseException:
                pass
        if custody.catalog_fence_acknowledged and custody.physical_handoff is not None:
            try:
                finalizer.abandon_physical_post_t1(custody.physical_handoff)
                custody.physical_handoff = None
            except BaseException:
                pass
        if custody.http_lease is not None:
            try:
                finalizer.close_http_idempotency(custody.http_lease)
                custody.http_lease = None
            except BaseException:
                pass

    def _retry_proven_pre_t1_custody(
        self,
        custody: _ExecutionCustody,
        *,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer | Any,
        deadline: float,
    ) -> None:
        if custody.handoff is not None and _remaining_shutdown_seconds(deadline) > 0.0:
            # Supervisor fencing has the same bounded synchronous contract as
            # the catalog fence and is charged against this deadline.
            try:
                custody.handoff.close_proven_pre_t1()
                custody.handoff = None
            except BaseException:
                pass
        if custody.handoff is None and custody.physical_handoff is not None:
            try:
                finalizer.close_physical_proven_pre_t1(custody.physical_handoff)
                custody.physical_handoff = None
            except BaseException:
                pass
        if custody.http_lease is not None:
            try:
                finalizer.close_http_idempotency(custody.http_lease)
                custody.http_lease = None
            except BaseException:
                pass

    @staticmethod
    def _retry_confirmed_t2_custody(
        custody: _ExecutionCustody,
        *,
        finalizer: ComputerExecutionProcessGateShutdownFinalizer | Any,
    ) -> None:
        if custody.physical_handoff is not None:
            try:
                finalizer.close_physical_after_confirmed_t2(custody.physical_handoff)
                custody.physical_handoff = None
            except BaseException:
                pass
        if custody.http_lease is not None:
            try:
                finalizer.close_http_idempotency(custody.http_lease)
                custody.http_lease = None
            except BaseException:
                pass

    def _cleanup_after_confirmed_t2(
        self,
        custody: _ExecutionCustody,
    ) -> BaseException | None:
        first_error: BaseException | None = None
        if custody.physical_handoff is not None:
            try:
                custody.physical_handoff.close_after_confirmed_t2()
                custody.physical_handoff = None
            except BaseException as error:
                first_error = error
                self._retain_unfenced_custody(custody)
        if custody.http_lease is not None:
            try:
                custody.http_lease.close()
                custody.http_lease = None
            except BaseException as error:
                if first_error is None:
                    first_error = error
                self._retain_unfenced_custody(custody)
        return first_error

    @staticmethod
    def _close_http_lease(custody: _ExecutionCustody) -> None:
        if custody.http_lease is None:
            return
        custody.http_lease.close()
        custody.http_lease = None

    @staticmethod
    def _close_physical_after_confirmed_t2(custody: _ExecutionCustody) -> None:
        if custody.physical_handoff is None:
            raise RuntimeError("physical-resource handoff is unavailable.")
        custody.physical_handoff.close_after_confirmed_t2()
        custody.physical_handoff = None

    @staticmethod
    def _custody_is_released(custody: _ExecutionCustody) -> bool:
        if custody.physical_handoff is not None or custody.http_lease is not None:
            return False
        if custody.t2_confirmed:
            return True
        if custody.t1_started and not custody.t1_proven_rollback:
            return custody.catalog_fence_acknowledged
        return custody.handoff is None

    def _discard_released_custody(self, custody: _ExecutionCustody) -> None:
        if not self._custody_is_released(custody):
            return
        with self._unfenced_custody_lock:
            self._unfenced_custodies = [
                retained for retained in self._unfenced_custodies if retained is not custody
            ]

    def _timestamp_now(self) -> str:
        value = self._utc_clock()
        if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
            raise RuntimeError("computer execution UTC clock is unavailable.")
        return _timestamp(value)

    def _monotonic_now(self) -> int:
        value = self._monotonic_ns()
        if type(value) is not int or not 0 <= value <= _MAX_SIGNED_64_BIT_INTEGER:
            raise RuntimeError("computer execution monotonic clock is unavailable.")
        return value

    def _new_uuid(self) -> str:
        value = self._uuid_factory()
        if type(value) is not UUID or value.variant != RFC_4122:
            raise RuntimeError("computer execution identity generation is unavailable.")
        return str(value)


def _remaining_shutdown_seconds(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


def _command_matches_challenge(
    *,
    command: ExecuteSupervisedComputerCommand,
    challenge: ComputerSupervisedChallenge,
) -> bool:
    return (
        command.command_origin == challenge.command_origin
        and command.authority_scope == challenge.authority_scope
    )


def _snapshot_preparation(
    *,
    preparation: PreparedComputerResource | Any,
    challenge: ComputerSupervisedChallenge,
) -> tuple[
    ComputerResourcePreparationSnapshot | None,
    ComputerSupervisedChallengeInvalidationCode | None,
]:
    snapshot = snapshot_prepared_computer_resource(preparation)
    binding = snapshot.binding
    policy = snapshot.policy
    limits = snapshot.limits
    if (
        binding.host_generation_id != challenge.host_generation_id
        or binding.resource_reference != challenge.resource_reference
    ):
        return None, ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED
    if (
        binding.binding_digest != challenge.binding_digest
        or binding.physical_resource_lock_id != challenge.physical_resource_lock_id
    ):
        return None, ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED
    if policy.digest != challenge.policy_digest:
        return None, ComputerSupervisedChallengeInvalidationCode.POLICY_CHANGED
    if limits.digest != challenge.limits_digest:
        return None, ComputerSupervisedChallengeInvalidationCode.LIMITS_CHANGED
    return snapshot, None


def _drift_invalidation_code(
    code: MountedComputerResourceIdentityDriftCode,
) -> ComputerSupervisedChallengeInvalidationCode:
    invalidation_code = _DRIFT_INVALIDATION_CODES.get(code)
    if invalidation_code is None:
        raise RuntimeError("computer resource identity drift is unsupported.")
    return invalidation_code


def _timestamp(value: datetime) -> str:
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.strftime("%Y-%m-%dT%H:%M:%SZ")
