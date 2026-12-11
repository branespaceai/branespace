from __future__ import annotations

import math
import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import TIMEOUT_MAX, Lock
from typing import Any
from uuid import UUID, uuid4

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MountedComputerResourceCatalog,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    create_prepared_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengePacket,
    ComputerExecutionChallengeToken,
    ComputerExecutionPlan,
    ComputerExecutionPrepareRequest,
    ComputerExecutionPrepareResult,
    parse_computer_execution_prepare_request,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
    COMPUTER_EXECUTION_CHALLENGE_TOKEN_BYTES,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    ComputerExecutionDirectResultState,
    ComputerExecutionSupervisionValidationError,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionContractValidationError,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    revalidate_computer_execution_request_against_limits,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

from ..approvals.resource_preparations import snapshot_prepared_computer_resource
from ..custody.gates import (
    ComputerExecutionProcessGateError,
    ComputerExecutionProcessGateErrorCode,
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownFinalizer,
    ComputerExecutionProcessGateShutdownResult,
)
from ..custody.live_challenge_owners import (
    live_computer_challenge_transition,
    reconcile_live_computer_challenge_owner,
    register_direct_live_computer_challenge_owner,
)
from ..persistence.operations import prepare_durable_challenge
from .dtos import (
    ExecuteSupervisedComputerCommand,
    PrepareSupervisedComputerCommand,
    PrepareSupervisedComputerCommandResult,
    PrepareSupervisedComputerCommandState,
)
from .lifecycle import (
    _DirectSupervisedComputerExecutionLifecycle,
    _ExecutionCustody,
    _remaining_shutdown_seconds,
    _timestamp,
)
from .queries import durable_quarantined_computer_resource_lock_ids
from .results import (
    _INVALID_COMMAND_REASON,
    _OUTCOME_UNKNOWN_REASON,
    _RELEASE_UNAVAILABLE_REASON,
    _RUNTIME_UNAVAILABLE_REASON,
    _direct_result,
    _prepare_command_result,
    _result_from_challenge_preparation,
)

__all__ = (
    "COMPUTER_EXECUTION_APPROVE_COMMAND",
    "COMPUTER_EXECUTION_COMMAND_POLICY",
    "COMPUTER_EXECUTION_PREPARE_COMMAND",
    "DirectSupervisedComputerExecutionService",
    "admit_local_cli_supervised_computer_execution_approval",
    "utc_now",
)

COMPUTER_EXECUTION_PREPARE_COMMAND = "kernel.computer_executions.prepare_supervised"

COMPUTER_EXECUTION_APPROVE_COMMAND = "kernel.computer_executions.approve_supervised"

COMPUTER_EXECUTION_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=COMPUTER_EXECUTION_PREPARE_COMMAND,
            allowed_origins=(
                LOCAL_CLI_COMMAND_ORIGIN,
                LOCAL_HTTP_COMMAND_ORIGIN,
            ),
        ),
        CommandDescriptor(
            name=COMPUTER_EXECUTION_APPROVE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=COMPUTER_EXECUTION_COMMAND_NAME,
            allowed_origins=(
                LOCAL_CLI_COMMAND_ORIGIN,
                LOCAL_HTTP_COMMAND_ORIGIN,
            ),
        ),
    )
)

_SUPPORTED_PREPARE_REQUEST_CONTRACT_IDS = (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _challenge_token_entropy() -> bytes:
    return secrets.token_bytes(COMPUTER_EXECUTION_CHALLENGE_TOKEN_BYTES)


def admit_local_cli_supervised_computer_execution_approval() -> bool:
    """Admit only the host-fixed local controlling-terminal approval command."""

    return _command_origin_is_allowed(
        command_name=COMPUTER_EXECUTION_APPROVE_COMMAND,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def _command_origin_is_allowed(
    *,
    command_name: str,
    command_origin: str,
) -> bool:
    try:
        COMPUTER_EXECUTION_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
            )
        )
    except CommandPolicyDenied:
        return False
    except Exception:
        return False
    return True


class DirectSupervisedComputerExecutionService(_DirectSupervisedComputerExecutionLifecycle):
    """Compose one direct-supervised execution without owning provider behavior."""

    def __init__(
        self,
        *,
        app_home: Path,
        storage_provider: ConversationStorageProvider,
        catalog: MountedComputerResourceCatalog | None = None,
        catalog_source: Callable[[], MountedComputerResourceCatalog] | None = None,
        process_gates: ComputerExecutionProcessGates,
        utc_clock: Callable[[], datetime] = utc_now,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
        uuid_factory: Callable[[], UUID] = uuid4,
        challenge_token_entropy: Callable[[], bytes] = _challenge_token_entropy,
    ) -> None:
        if not isinstance(app_home, Path):
            raise TypeError("app_home must be a path.")
        if (catalog is None) == (catalog_source is None):
            raise TypeError("exactly one of catalog or catalog_source must be provided.")
        if catalog_source is not None and not callable(catalog_source):
            raise TypeError("catalog_source must be callable.")
        if (
            not callable(utc_clock)
            or not callable(monotonic_ns)
            or not callable(uuid_factory)
            or not callable(challenge_token_entropy)
        ):
            raise TypeError("computer execution service dependencies are invalid.")
        self._app_home = resolve_home(app_home)
        self._storage_provider = storage_provider
        self._static_catalog = catalog
        self._catalog_source = catalog_source
        self._process_gates = process_gates
        self._utc_clock = utc_clock
        self._monotonic_ns = monotonic_ns
        self._uuid_factory = uuid_factory
        self._challenge_token_entropy = challenge_token_entropy
        self._unfenced_custody_lock = Lock()
        self._unfenced_custodies: list[_ExecutionCustody] = []
        self._shutdown_finalizer: ComputerExecutionProcessGateShutdownFinalizer | Any | None = None

    def _current_catalog(self) -> MountedComputerResourceCatalog:
        catalog_source = getattr(self, "_catalog_source", None)
        if catalog_source is not None:
            return catalog_source()
        return self._static_catalog  # type: ignore[return-value]

    @property
    def _catalog(self) -> MountedComputerResourceCatalog:
        return self._current_catalog()

    @_catalog.setter
    def _catalog(self, value: MountedComputerResourceCatalog) -> None:
        self._catalog_source = None
        self._static_catalog = value

    def prepare_supervised(
        self,
        command: PrepareSupervisedComputerCommand,
    ) -> PrepareSupervisedComputerCommandResult:
        if type(command) is not PrepareSupervisedComputerCommand:
            return _prepare_command_result(
                state=PrepareSupervisedComputerCommandState.COMMAND_DENIED,
            )
        if not _command_origin_is_allowed(
            command_name=COMPUTER_EXECUTION_PREPARE_COMMAND,
            command_origin=command.command_origin,
        ):
            return _prepare_command_result(
                state=PrepareSupervisedComputerCommandState.COMMAND_DENIED,
            )
        try:
            return self._prepare_supervised(command=command)
        except Exception:
            return _prepare_command_result(
                state=PrepareSupervisedComputerCommandState.UNAVAILABLE,
            )

    def execute_supervised(
        self,
        command: ExecuteSupervisedComputerCommand,
    ) -> ComputerExecutionDirectResult:
        custody = _ExecutionCustody()
        if type(command) is not ExecuteSupervisedComputerCommand:
            return _direct_result(
                state=ComputerExecutionDirectResultState.COMMAND_DENIED,
                reason_code=_INVALID_COMMAND_REASON,
            )
        if not _command_origin_is_allowed(
            command_name=COMPUTER_EXECUTION_COMMAND_NAME,
            command_origin=command.command_origin,
        ):
            return _direct_result(
                state=ComputerExecutionDirectResultState.COMMAND_DENIED,
                reason_code=_INVALID_COMMAND_REASON,
            )
        try:
            return self._execute_supervised(command=command, custody=custody)
        except BaseException as error:
            cleanup_error = self._cleanup_after_failure(custody)
            if not isinstance(error, Exception):
                raise
            if cleanup_error is not None and not isinstance(cleanup_error, Exception):
                raise cleanup_error from error
            if (
                custody.t1_started
                and not custody.t1_proven_rollback
                and not custody.t2_confirmed
                and custody.operation_id is not None
            ):
                return _direct_result(
                    state=ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
                    challenge_id=custody.challenge_id,
                    operation_id=custody.operation_id,
                    reason_code=_OUTCOME_UNKNOWN_REASON,
                )
            return _direct_result(
                state=ComputerExecutionDirectResultState.UNAVAILABLE,
                challenge_id=custody.challenge_id,
                operation_id=custody.operation_id if custody.t2_confirmed else None,
                reason_code=(
                    _RELEASE_UNAVAILABLE_REASON
                    if custody.t2_confirmed
                    else _RUNTIME_UNAVAILABLE_REASON
                ),
            )
        finally:
            self._discard_released_custody(custody)

    def begin_shutdown(self) -> None:
        self._begin_shutdown()

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult:
        timeout = _shutdown_timeout(timeout_seconds)
        deadline = time.monotonic() + timeout
        finalizer = self._begin_shutdown()
        self._retry_retained_custodies(
            finalizer=finalizer,
            deadline=deadline,
        )
        return self._process_gates.finish_shutdown(
            timeout_seconds=_remaining_shutdown_seconds(deadline)
        )

    def _begin_shutdown(self) -> ComputerExecutionProcessGateShutdownFinalizer | Any:
        finalizer = self._process_gates.begin_shutdown()
        with self._unfenced_custody_lock:
            if self._shutdown_finalizer is None:
                self._shutdown_finalizer = finalizer
            elif self._shutdown_finalizer is not finalizer:
                raise RuntimeError("computer execution shutdown authority changed.")
            return self._shutdown_finalizer

    def _prepare_supervised(
        self,
        *,
        command: PrepareSupervisedComputerCommand,
    ) -> PrepareSupervisedComputerCommandResult:
        prepare_request_payload = command.prepare_request_payload
        if type(prepare_request_payload) is not dict:
            raise RuntimeError("computer execution preparation input is unavailable.")
        prepare_request = _parse_unique_computer_execution_prepare_request(prepare_request_payload)
        if prepare_request is None:
            return _prepare_command_result(
                state=PrepareSupervisedComputerCommandState.COMMAND_DENIED,
            )
        resource_reference = prepare_request.resource_reference

        durable_quarantine_snapshot = durable_quarantined_computer_resource_lock_ids(
            home=self._app_home,
            storage_provider=self._storage_provider,
        )
        catalog = self._current_catalog()
        preparation = catalog.prepare_resource_for_challenge(
            resource_reference=resource_reference,
            durable_quarantined_physical_resource_lock_ids=durable_quarantine_snapshot,
        )
        registered = False
        try:
            prepared_snapshot = snapshot_prepared_computer_resource(preparation)
            if prepared_snapshot.resource_reference != resource_reference:
                raise RuntimeError("computer execution resource preparation is unavailable.")
            if prepare_request.request.contract_id != prepared_snapshot.binding.contract_id:
                return _prepare_command_result(
                    state=PrepareSupervisedComputerCommandState.COMMAND_DENIED,
                )
            try:
                request = revalidate_computer_execution_request_against_limits(
                    prepare_request.request,
                    limits=prepared_snapshot.limits,
                )
            except ComputerResourceBindingValidationError:
                return _prepare_command_result(
                    state=PrepareSupervisedComputerCommandState.COMMAND_DENIED,
                )

            issued_at = self._timestamp_now()
            issued_at_value = datetime.strptime(issued_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            expires_at = _timestamp(
                issued_at_value
                + timedelta(seconds=prepared_snapshot.policy.challenge_lifetime_seconds)
            )
            challenge_id = self._new_uuid()
            plan = ComputerExecutionPlan(
                schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
                profile_id=prepared_snapshot.binding.profile_id,
                challenge_id=challenge_id,
                host_generation_id=prepared_snapshot.binding.host_generation_id,
                command_name=COMPUTER_EXECUTION_COMMAND_NAME,
                command_origin=command.command_origin,
                actor_id=prepared_snapshot.policy.actor_id,
                authority_scope=command.authority_scope,
                presenter_id=prepared_snapshot.policy.presenter_id,
                approval_method=prepared_snapshot.policy.approval_method,
                resource_reference=prepared_snapshot.resource_reference,
                binding_digest=prepared_snapshot.binding.binding_digest,
                policy_digest=prepared_snapshot.policy.digest,
                limits_digest=prepared_snapshot.limits.digest,
                issued_at=issued_at,
                expires_at=expires_at,
                warning_id=COMPUTER_EXECUTION_WARNING_ID,
                request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
                request=request,
            )
            token = self._new_challenge_token()
            challenge = create_prepared_computer_supervised_challenge(
                plan=plan,
                physical_resource_lock_id=prepared_snapshot.physical_resource_lock_id,
                token=token,
            )
            packet = ComputerExecutionChallengePacket(
                schema_id=COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
                challenge_id=challenge_id,
                challenge_token=token,
                resource_reference=prepared_snapshot.resource_reference,
                request=request,
            )
            prepare_result = ComputerExecutionPrepareResult(
                schema_id=COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
                challenge_packet=packet,
                plan=plan,
                plan_commitment=challenge.plan_commitment,
                fingerprint=challenge.fingerprint,
            )

            with live_computer_challenge_transition(
                app_home=self._app_home,
                authority_scope=challenge.authority_scope,
                physical_resource_lock_id=challenge.physical_resource_lock_id,
            ):
                persistence_result = prepare_durable_challenge(
                    app_home=self._app_home,
                    storage_provider=self._storage_provider,
                    challenge=challenge,
                    now=issued_at,
                )
                reconcile_live_computer_challenge_owner(
                    app_home=self._app_home,
                    storage_provider=self._storage_provider,
                    authority_scope=challenge.authority_scope,
                    physical_resource_lock_id=challenge.physical_resource_lock_id,
                )
                result = _result_from_challenge_preparation(
                    result=persistence_result,
                    expected_challenge=challenge,
                    prepare_result=prepare_result,
                )
                if result.state is not PrepareSupervisedComputerCommandState.PREPARED:
                    return result
                try:
                    register_direct_live_computer_challenge_owner(
                        app_home=self._app_home,
                        storage_provider=self._storage_provider,
                        authority_scope=challenge.authority_scope,
                        physical_resource_lock_id=challenge.physical_resource_lock_id,
                        challenge_id=challenge.challenge_id,
                        expires_at=challenge.expires_at,
                        utc_clock=self._utc_clock,
                        catalog=catalog,
                        preparation=preparation,
                    )
                except Exception:
                    return _prepare_command_result(
                        state=PrepareSupervisedComputerCommandState.UNAVAILABLE,
                    )
                registered = True
                return result
        finally:
            if not registered:
                catalog.revoke_prepared_resource_for_challenge(preparation)

    def _new_challenge_token(self) -> ComputerExecutionChallengeToken:
        value = self._challenge_token_entropy()
        if type(value) is not bytes:
            raise RuntimeError("computer execution challenge entropy is unavailable.")
        try:
            return ComputerExecutionChallengeToken(value)
        except ComputerExecutionSupervisionValidationError:
            raise RuntimeError("computer execution challenge entropy is unavailable.") from None


def _shutdown_timeout(value: float) -> float:
    if type(value) not in (int, float):
        raise ComputerExecutionProcessGateError(
            ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT
        )
    try:
        timeout = float(value)
    except OverflowError:
        raise ComputerExecutionProcessGateError(
            ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT
        ) from None
    if not math.isfinite(timeout) or timeout < 0 or timeout > TIMEOUT_MAX:
        raise ComputerExecutionProcessGateError(
            ComputerExecutionProcessGateErrorCode.INVALID_ARGUMENT
        )
    return timeout


def _parse_unique_computer_execution_prepare_request(
    payload: object,
) -> ComputerExecutionPrepareRequest | None:
    parsed: list[ComputerExecutionPrepareRequest] = []
    for contract_id in _SUPPORTED_PREPARE_REQUEST_CONTRACT_IDS:
        try:
            prepare_request = parse_computer_execution_prepare_request(
                payload,
                contract_id=contract_id,
            )
        except (
            ComputerExecutionContractValidationError,
            ComputerExecutionSupervisionValidationError,
        ):
            continue
        parsed.append(prepare_request)
    if len(parsed) != 1:
        return None
    return parsed[0]
