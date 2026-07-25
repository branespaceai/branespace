from __future__ import annotations

import base64
import threading
import time
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import UUID

from branespace.app.services.computer_executions import challenge_packets, commands
from branespace.app.services.computer_executions.dtos import (
    ExecuteSupervisedComputerCommand,
    PrepareSupervisedComputerCommand,
    PrepareSupervisedComputerCommandState,
)
from branespace.app.services.computer_executions.persistence import (
    ComputerChallengePreparationPersistenceResult,
    ComputerChallengePreparationReceipt,
    ComputerExecutionDuplicateClassification,
    ComputerExecutionPersistenceOutcomeUnknownError,
    ComputerExecutionPersistenceUnavailableError,
    ComputerExecutionT1PersistenceState,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
    PhysicalResourceGateAcquireState,
)
from branespace.app.services.plugin_runtime.computer_mounts import (
    MountedComputerResourceIdentityDrift,
    MountedComputerResourceIdentityDriftCode,
    MountedComputerResourcesUnavailable,
)
from branespace.kernel.domain.commands import CommandRequest
from branespace.kernel.domain.computer_execution_supervision import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    ComputerExecutionChallengeToken,
    ComputerExecutionDirectResultState,
    ComputerExecutionPlan,
    ComputerExecutionPrepareResult,
    ComputerSupervisedChallenge,
    ComputerSupervisedChallengeInvalidationCode,
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    create_prepared_computer_supervised_challenge,
    expire_computer_supervised_challenge,
)
from branespace.kernel.domain.computer_resource_bindings import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    ComputerExecutionBinding,
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    ComputerResourceAffordances,
    ComputerResourceBindingValidationError,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
    seal_computer_execution_binding,
    seal_computer_execution_direct_policy,
    seal_mounted_computer_resource,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.ports.computer_executions import (
    ComputerChallengePreparationState,
)

NOW = datetime(2026, 7, 22, 12, 0, 2, tzinfo=UTC)
ISSUED_AT = "2026-07-22T12:00:00Z"
APPROVED_AT = "2026-07-22T12:00:01Z"
EXPIRES_AT = "2026-07-22T12:05:00Z"
PREPARE_ISSUED_AT = "2026-07-22T12:00:02Z"
PREPARE_EXPIRES_AT = "2026-07-22T12:05:02Z"

HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000101"
CHALLENGE_ID = "00000000-0000-4000-8000-000000000102"
RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000103"
OPERATION_ID = "00000000-0000-4000-8000-000000000104"
AUTHORITY_ID = "00000000-0000-4000-8000-000000000105"
QUARANTINING_OPERATION_ID = "00000000-0000-4000-8000-000000000106"

AUTHORITY_SCOPE = "bearer:direct-computer-service-fixture"
IDEMPOTENCY_KEY = "direct-computer-execution-fixture"
MANIFEST_DIGEST = "sha256:" + ("a" * 64)
ARTIFACT_REVISION = "sha256:" + ("b" * 64)
HOST_PRINCIPAL_REVISION = "host-current-user-service-fixture"

SECRET_TOKEN_MARKER = "token-marker-must-not-leak"
REQUEST_PATH_MARKER = "/tmp/request-path-must-not-leak"
PROVIDER_EXCEPTION_MARKER = "provider-exception-must-not-leak"
OUTPUT_MARKER = b"provider-output-must-not-leak"


def _stream(data: bytes) -> dict[str, object]:
    return {
        "data_base64": base64.b64encode(data).decode("ascii"),
        "byte_count": len(data),
        "complete": True,
    }


def _response(*, contract_id: str) -> ComputerExecutionResponse:
    return ComputerExecutionResponse.from_payload(
        {
            "schema_version": 1,
            "outcome": "completed",
            "termination": {"kind": "exit_code", "code": 0},
            "stdout": _stream(OUTPUT_MARKER),
            "stderr": _stream(b""),
        },
        contract_id=contract_id,
    )


def _resource_values(
    *,
    contract_id: str,
) -> tuple[
    ComputerExecutionLimits,
    ComputerExecutionDirectPolicy,
    ComputerExecutionBinding,
    Any,
]:
    windows = contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
    platform_family = "windows" if windows else "macos"
    contract_digest = (
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
        if windows
        else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
    )
    argument_transport_id = (
        COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT
        if windows
        else COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV
    )
    limits = ComputerExecutionLimits(
        schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        deadline_milliseconds=120_000,
        stdout_bytes=786_432,
        stderr_bytes=786_432,
        argument_count=128,
        argument_bytes=8_192,
        aggregate_argument_bytes=65_536,
        command_line_limit=32_767 if windows else None,
        command_line_unit="utf16_code_units" if windows else "none",
        concurrency=1,
    )
    declaration = ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.resource.service_test",
        provider_principal_revision="provider-principal-service-test",
        display_label="Local computer",
        target_kind="local_current_host",
        platform_family=platform_family,
        platform_release="11" if windows else "15.5",
        platform_build="26100" if windows else "24F74",
        architecture="x86_64" if windows else "arm64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="local.powershell" if windows else "local.zsh",
                executable=(
                    "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
                    if windows
                    else "/bin/zsh"
                ),
                executable_revision="fixture-shell-v1",
                dialect_id="windows.powershell" if windows else "posix.shell",
            ),
        ),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=ComputerResourceAffordances(
            filesystem="ambient",
            network="ambient",
            persistence="ambient",
            stdin="eof",
            pty="unsupported",
            streaming="buffered",
            background="unsupported",
            descendant_lifetime="unmanaged",
        ),
        limits=limits,
    )
    mounted = seal_mounted_computer_resource(
        host_generation_id=HOST_GENERATION_ID,
        declaration=declaration,
        resource_reference=RESOURCE_REFERENCE,
        provider_id="computer.local",
        provider_plugin_id="ai.branespace.computer.local",
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=ARTIFACT_REVISION,
        contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=contract_id,
        contract_digest=contract_digest,
        runtime_sidecar_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        runtime_sidecar_contract_id=contract_id,
        runtime_sidecar_contract_digest=contract_digest,
        argument_transport_id=argument_transport_id,
        host_platform_family=platform_family,
        host_platform_release=declaration.platform_release,
        host_platform_build=declaration.platform_build,
        host_architecture=declaration.architecture,
    )
    policy = seal_computer_execution_direct_policy(limits=limits)
    binding = seal_computer_execution_binding(
        mounted_resource=mounted,
        policy=policy,
        host_principal_revision=HOST_PRINCIPAL_REVISION,
    )
    return limits, policy, binding, mounted


@dataclass(frozen=True, slots=True)
class _Fixture:
    command: ExecuteSupervisedComputerCommand
    packet_payload: dict[str, object]
    token: ComputerExecutionChallengeToken
    request: ComputerExecutionRequest
    prepared_challenge: ComputerSupervisedChallenge
    approved_challenge: ComputerSupervisedChallenge
    limits: ComputerExecutionLimits
    policy: ComputerExecutionDirectPolicy
    binding: ComputerExecutionBinding
    preparation: Any
    response: ComputerExecutionResponse


def _fixture(
    *,
    origin: str = "local.http",
    request_contract_id: str = COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    binding_contract_id: str | None = None,
) -> _Fixture:
    binding_contract = binding_contract_id or request_contract_id
    limits, policy, binding, mounted = _resource_values(contract_id=binding_contract)
    windows_request = (
        request_contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
    )
    request = ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": (
                "C:\\Windows\\System32\\cmd.exe" if windows_request else REQUEST_PATH_MARKER
            ),
            "arguments": ["/c", "echo"] if windows_request else ["argument-marker"],
            "cwd": "C:\\Windows" if windows_request else "/tmp",
        },
        contract_id=request_contract_id,
    )
    token = ComputerExecutionChallengeToken(bytes(range(32)))
    plan = ComputerExecutionPlan(
        schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
        profile_id=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        challenge_id=CHALLENGE_ID,
        host_generation_id=HOST_GENERATION_ID,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        command_origin=origin,
        actor_id=COMPUTER_EXECUTION_ACTOR_ID,
        authority_scope=AUTHORITY_SCOPE,
        presenter_id=COMPUTER_EXECUTION_PRESENTER_ID,
        approval_method=COMPUTER_EXECUTION_APPROVAL_METHOD,
        resource_reference=RESOURCE_REFERENCE,
        binding_digest=binding.digest,
        policy_digest=policy.digest,
        limits_digest=limits.digest,
        issued_at=ISSUED_AT,
        expires_at=EXPIRES_AT,
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        request=request,
    )
    prepared = create_prepared_computer_supervised_challenge(
        plan=plan,
        physical_resource_lock_id=binding.physical_resource_lock_id,
        token=token,
    )
    approved = approve_computer_supervised_challenge(
        prepared,
        transitioned_at=APPROVED_AT,
    )
    packet_payload: dict[str, object] = {
        "schema_id": COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
        "challenge_id": CHALLENGE_ID,
        "challenge_token": token.to_transport_value(),
        "resource_reference": RESOURCE_REFERENCE,
        "request": {
            "schema_version": request.payload["schema_version"],
            "executable": request.payload["executable"],
            "arguments": list(request.payload["arguments"]),
            "cwd": request.payload["cwd"],
        },
    }
    command = ExecuteSupervisedComputerCommand(
        packet_payload=packet_payload,
        command_origin=origin,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=IDEMPOTENCY_KEY if origin == "local.http" else None,
    )
    preparation = SimpleNamespace(
        binding=binding,
        policy=policy,
        mounted_resource=mounted,
    )
    return _Fixture(
        command=command,
        packet_payload=packet_payload,
        token=token,
        request=request,
        prepared_challenge=prepared,
        approved_challenge=approved,
        limits=limits,
        policy=policy,
        binding=binding,
        preparation=preparation,
        response=_response(contract_id=binding_contract),
    )


def _prepare_command(
    fixture: _Fixture,
    *,
    origin: str = "local.http",
    authority_scope: str = AUTHORITY_SCOPE,
    request_payload: dict[str, object] | None = None,
) -> PrepareSupervisedComputerCommand:
    request = (
        {
            "schema_version": fixture.request.payload["schema_version"],
            "executable": fixture.request.payload["executable"],
            "arguments": list(fixture.request.payload["arguments"]),
            "cwd": fixture.request.payload["cwd"],
        }
        if request_payload is None
        else request_payload
    )
    return PrepareSupervisedComputerCommand(
        prepare_request_payload={
            "schema_id": COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
            "resource_reference": RESOURCE_REFERENCE,
            "request": request,
        },
        command_origin=origin,
        authority_scope=authority_scope,
    )


class _HttpLease:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.close_error: BaseException | None = None
        self.closed = False

    def close(self) -> None:
        self.events.append("http.close")
        if self.close_error is not None:
            raise self.close_error
        self.closed = True


class _PhysicalHandoff:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.close_error: BaseException | None = None
        self.claim_error: BaseException | None = None
        self.quarantine_error: BaseException | None = None
        self.abandon_error: BaseException | None = None
        self.published = False
        self.claimed = False
        self.closed = False
        self.quarantined = False

    def claim(self) -> None:
        self.events.append("physical.claim")
        if self.claim_error is not None:
            raise self.claim_error
        if not self.published:
            raise RuntimeError("physical handoff not published")
        self.claimed = True

    def quarantine_post_t1(self) -> None:
        self.events.append("physical.quarantine")
        if self.quarantine_error is not None:
            raise self.quarantine_error
        if not self.claimed:
            raise RuntimeError("physical handoff not claimed")
        self.quarantined = True

    def close_proven_pre_t1(self) -> None:
        self.events.append("physical.close_pre_t1")
        if self.close_error is not None:
            raise self.close_error
        self.closed = True

    def close_after_confirmed_t2(self) -> None:
        self.events.append("physical.close_confirmed_t2")
        if self.close_error is not None:
            raise self.close_error
        if not self.claimed:
            raise RuntimeError("physical handoff not claimed")
        self.closed = True

    def abandon_post_t1(self) -> None:
        self.events.append("physical.abandon")
        if self.abandon_error is not None:
            raise self.abandon_error
        if not self.quarantined:
            raise RuntimeError("physical handoff not quarantined")
        self.closed = True


class _ShutdownFinalizer:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def close_http_idempotency(self, lease: _HttpLease) -> None:
        self.events.append("shutdown.http.close")
        if lease.close_error is not None:
            raise lease.close_error
        lease.closed = True

    def close_physical_proven_pre_t1(self, handoff: _PhysicalHandoff) -> None:
        self.events.append("shutdown.physical.close_pre_t1")
        if handoff.close_error is not None:
            raise handoff.close_error
        handoff.closed = True

    def close_physical_after_confirmed_t2(self, handoff: _PhysicalHandoff) -> None:
        self.events.append("shutdown.physical.close_confirmed_t2")
        if handoff.close_error is not None:
            raise handoff.close_error
        handoff.closed = True

    def quarantine_physical_post_t1(self, handoff: _PhysicalHandoff) -> None:
        self.events.append("shutdown.physical.quarantine")
        if handoff.quarantine_error is not None:
            raise handoff.quarantine_error
        handoff.quarantined = True

    def abandon_physical_post_t1(self, handoff: _PhysicalHandoff) -> None:
        self.events.append("shutdown.physical.abandon")
        if handoff.abandon_error is not None:
            raise handoff.abandon_error
        if not handoff.quarantined:
            raise RuntimeError("physical handoff not quarantined")
        handoff.closed = True


class _Gates:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.http_lease = _HttpLease(events)
        self.physical_handoff: _PhysicalHandoff | None = None
        self.physical_state = PhysicalResourceGateAcquireState.ACQUIRED
        self.quarantining_operation_id: str | None = QUARANTINING_OPERATION_ID
        self.shutdown_finalizer = _ShutdownFinalizer(events)
        self.finish_timeouts: list[float] = []
        self.shutdown_result = ComputerExecutionProcessGateShutdownResult(
            state=ComputerExecutionProcessGateShutdownState.COMPLETE,
            active_http_leases=0,
            active_physical_leases=0,
            newly_quarantined_physical_resources=0,
        )

    def acquire_http_idempotency(self, **kwargs: object) -> _HttpLease:
        del kwargs
        self.events.append("http.acquire")
        return self.http_lease

    def try_acquire_physical_resource(self, **kwargs: object) -> Any:
        self.events.append("physical.acquire")
        self.last_physical_kwargs = kwargs
        handoff = kwargs["handoff"]
        assert isinstance(handoff, _PhysicalHandoff)
        self.physical_handoff = handoff
        handoff.published = self.physical_state is PhysicalResourceGateAcquireState.ACQUIRED
        return SimpleNamespace(state=self.physical_state)

    def quarantined_operation_id(self, **kwargs: object) -> str | None:
        del kwargs
        self.events.append("physical.quarantine_lookup")
        return self.quarantining_operation_id

    def begin_shutdown(self) -> _ShutdownFinalizer:
        self.events.append("gates.begin_shutdown")
        return self.shutdown_finalizer

    def finish_shutdown(self, **kwargs: object) -> ComputerExecutionProcessGateShutdownResult:
        self.events.append("gates.finish_shutdown")
        self.finish_timeouts.append(float(kwargs["timeout_seconds"]))
        return self.shutdown_result


class _RaiseAfterPhysicalAcquire:
    def __init__(self, gates: ComputerExecutionProcessGates) -> None:
        self._gates = gates

    def try_acquire_physical_resource(self, **kwargs: object) -> Any:
        self._gates.try_acquire_physical_resource(**kwargs)
        raise KeyboardInterrupt()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._gates, name)


class _Handoff:
    def __init__(self, events: list[str], response: object) -> None:
        self.events = events
        self.response = response
        self.invoke_error: BaseException | None = None
        self.claim_error: BaseException | None = None
        self.close_error: BaseException | None = None
        self.close_errors: list[BaseException] = []
        self.published = False
        self.invoke_count = 0

    def close_proven_pre_t1(self) -> None:
        self.events.append("handoff.close_pre_t1")
        if self.close_errors:
            raise self.close_errors.pop(0)
        if self.close_error is not None:
            raise self.close_error

    def claim(self) -> None:
        self.events.append("handoff.claim")
        if self.claim_error is not None:
            raise self.claim_error
        if not self.published:
            raise RuntimeError("handoff not published")

    def invoke(self, **kwargs: object) -> object:
        self.events.append("handoff.invoke")
        self.last_invoke_kwargs = kwargs
        self.invoke_count += 1
        if self.invoke_error is not None:
            raise self.invoke_error
        return self.response


class _Catalog:
    def __init__(
        self,
        events: list[str],
        preparation: object,
    ) -> None:
        self.events = events
        self.preparation = preparation
        self.prepare_error: BaseException | None = None
        self.freeze_error: BaseException | None = None
        self.retain_error: BaseException | None = None
        self.retain_delay_seconds = 0.0
        self.prepare_snapshots: list[tuple[str, ...]] = []
        self.challenge_prepare_snapshots: list[tuple[str, ...]] = []
        self.freeze_snapshots: list[tuple[str, ...]] = []

    def prepare_resource(self, **kwargs: object) -> object:
        self.events.append("catalog.prepare")
        self.prepare_snapshots.append(
            tuple(kwargs["durable_quarantined_physical_resource_lock_ids"])
        )
        if self.prepare_error is not None:
            raise self.prepare_error
        return self.preparation

    def prepare_resource_for_challenge(self, **kwargs: object) -> object:
        self.events.append("catalog.prepare_challenge")
        self.challenge_prepare_snapshots.append(
            tuple(kwargs["durable_quarantined_physical_resource_lock_ids"])
        )
        self.last_challenge_resource_reference = kwargs["resource_reference"]
        if self.prepare_error is not None:
            raise self.prepare_error
        return self.preparation

    def freeze_prepared_resource(self, **kwargs: object) -> None:
        self.events.append("catalog.freeze")
        self.freeze_snapshots.append(
            tuple(kwargs["durable_quarantined_physical_resource_lock_ids"])
        )
        if self.freeze_error is not None:
            raise self.freeze_error
        handoff = kwargs["handoff"]
        handoff.published = True

    def retain_process_local_quarantine(self, preparation: object) -> None:
        del preparation
        self.events.append("catalog.retain_quarantine")
        if self.retain_delay_seconds:
            time.sleep(self.retain_delay_seconds)
        if self.retain_error is not None:
            raise self.retain_error


class _Harness:
    def __init__(self, fixture: _Fixture) -> None:
        self.fixture = fixture
        self.events: list[str] = []
        self.gates = _Gates(self.events)
        self.catalog = _Catalog(self.events, fixture.preparation)
        self.physical_handoff = _PhysicalHandoff(self.events)
        self.handoff = _Handoff(self.events, fixture.response)
        self.read_challenge: ComputerSupervisedChallenge | None = fixture.approved_challenge
        self.accessed_challenge: ComputerSupervisedChallenge | None = fixture.approved_challenge
        self.duplicate_classifications: list[object] = [
            self._duplicate(ComputerExecutionDuplicateClassification.ABSENT),
            self._duplicate(ComputerExecutionDuplicateClassification.ABSENT),
        ]
        self.quarantine_snapshots: list[tuple[str, ...]] = [(), ()]
        self.quarantining_operation: object | None = SimpleNamespace(
            operation_id=QUARANTINING_OPERATION_ID
        )
        self.t1_result: object = SimpleNamespace(
            state=ComputerExecutionT1PersistenceState.WRITTEN,
            receipt=object(),
            idempotency_record=None,
        )
        self.confirm_t1_result: object = object()
        self.t2_receipt: object = object()
        self.confirm_t2_result: object = object()
        self.persist_t1_error: BaseException | None = None
        self.confirm_t1_error: BaseException | None = None
        self.persist_t2_error: BaseException | None = None
        self.confirm_t2_error: BaseException | None = None
        self.clock_error_after_calls: int | None = None
        self.clock_calls = 0
        self.monotonic_error: BaseException | None = None
        self.persist_t2_calls = 0
        self.invalidate_codes: list[ComputerSupervisedChallengeInvalidationCode] = []
        self.last_persist_t1: dict[str, object] | None = None
        self.last_persist_t2: dict[str, object] | None = None
        self.last_service: commands.DirectSupervisedComputerExecutionService | None = None

    @staticmethod
    def _duplicate(
        classification: ComputerExecutionDuplicateClassification,
    ) -> object:
        inspection = (
            None
            if classification
            in {
                ComputerExecutionDuplicateClassification.ABSENT,
                ComputerExecutionDuplicateClassification.CONFLICT,
            }
            else SimpleNamespace(operation=SimpleNamespace(operation_id=QUARANTINING_OPERATION_ID))
        )
        return SimpleNamespace(
            classification=classification,
            inspection=inspection,
        )

    def utc_clock(self) -> datetime:
        self.clock_calls += 1
        if (
            self.clock_error_after_calls is not None
            and self.clock_calls > self.clock_error_after_calls
        ):
            raise RuntimeError(PROVIDER_EXCEPTION_MARKER)
        return NOW

    def monotonic_ns(self) -> int:
        self.events.append("clock.monotonic")
        if self.monotonic_error is not None:
            raise self.monotonic_error
        return 1_000

    @contextmanager
    def installed(self, *, fake_physical_handoff: bool = True) -> Any:
        def read(**kwargs: object) -> object:
            del kwargs
            self.events.append("persistence.read_challenge")
            return self.read_challenge

        def classify(**kwargs: object) -> object:
            del kwargs
            self.events.append("persistence.classify")
            return self.duplicate_classifications.pop(0)

        def access(**kwargs: object) -> object:
            del kwargs
            self.events.append("persistence.access_challenge")
            return self.accessed_challenge

        def durable_snapshot(**kwargs: object) -> tuple[str, ...]:
            del kwargs
            self.events.append("query.quarantine_snapshot")
            return self.quarantine_snapshots.pop(0)

        def quarantine_operation(**kwargs: object) -> object:
            del kwargs
            self.events.append("query.quarantine_operation")
            return self.quarantining_operation

        def invalidate(**kwargs: object) -> object:
            self.events.append("persistence.invalidate")
            self.invalidate_codes.append(kwargs["invalidation_code"])
            return replace(
                kwargs["expected"],
                state=kwargs["expected"].state,
            )

        def snapshot_preparation(preparation: object) -> object:
            if preparation is not self.fixture.preparation:
                raise RuntimeError("unexpected preparation")
            return SimpleNamespace(
                binding=self.fixture.binding,
                policy=self.fixture.policy,
                limits=self.fixture.limits,
                resource_reference=self.fixture.binding.resource_reference,
                physical_resource_lock_id=(self.fixture.binding.physical_resource_lock_id),
            )

        def t1(**kwargs: object) -> object:
            self.events.append("persistence.t1")
            self.last_persist_t1 = kwargs
            if self.persist_t1_error is not None:
                raise self.persist_t1_error
            return self.t1_result

        def t1_confirm(**kwargs: object) -> object:
            del kwargs
            self.events.append("persistence.confirm_t1")
            if self.confirm_t1_error is not None:
                raise self.confirm_t1_error
            return self.confirm_t1_result

        def t2(**kwargs: object) -> object:
            self.events.append("persistence.t2")
            self.persist_t2_calls += 1
            self.last_persist_t2 = kwargs
            if self.persist_t2_error is not None:
                raise self.persist_t2_error
            return self.t2_receipt

        def t2_confirm(**kwargs: object) -> object:
            del kwargs
            self.events.append("persistence.confirm_t2")
            if self.confirm_t2_error is not None:
                raise self.confirm_t2_error
            return self.confirm_t2_result

        with ExitStack() as stack:
            replacements = {
                "read_durable_challenge": read,
                "classify_http_duplicate": classify,
                "access_durable_challenge": access,
                "durable_quarantined_computer_resource_lock_ids": durable_snapshot,
                "get_quarantining_computer_execution_for_physical_resource": (quarantine_operation),
                "invalidate_approved_challenge": invalidate,
                "snapshot_prepared_computer_resource": snapshot_preparation,
                "persist_t1": t1,
                "confirm_t1": t1_confirm,
                "persist_t2": t2,
                "confirm_t2": t2_confirm,
                "ComputerResourceOperationHandoff": lambda: self.handoff,
            }
            if fake_physical_handoff:
                replacements["PhysicalResourceGateOperationHandoff"] = lambda: self.physical_handoff
            for name, replacement in replacements.items():
                stack.enter_context(patch.object(commands, name, replacement))
            yield

    def service(
        self,
        *,
        process_gates: Any | None = None,
    ) -> commands.DirectSupervisedComputerExecutionService:
        identities = iter((UUID(OPERATION_ID), UUID(AUTHORITY_ID)))
        service = commands.DirectSupervisedComputerExecutionService(
            app_home=Path("/tmp/brane-direct-service"),
            catalog=self.catalog,
            process_gates=self.gates if process_gates is None else process_gates,
            utc_clock=self.utc_clock,
            monotonic_ns=self.monotonic_ns,
            uuid_factory=lambda: next(identities),
        )
        self.last_service = service
        return service

    def execute(
        self,
        command: ExecuteSupervisedComputerCommand | None = None,
    ) -> Any:
        with self.installed():
            return self.service().execute_supervised(command or self.fixture.command)


class _PreparationHarness:
    def __init__(self, fixture: _Fixture) -> None:
        self.fixture = fixture
        self.events: list[str] = []
        self.catalog = _Catalog(self.events, fixture.preparation)
        self.gates = _Gates(self.events)
        self.quarantine_snapshot: tuple[str, ...] = ()
        self.query_error: BaseException | None = None
        self.snapshot_error: BaseException | None = None
        self.limits_error: BaseException | None = None
        self.persistence_error: BaseException | None = None
        self.persistence_state = ComputerChallengePreparationState.PREPARED
        self.entropy_value: object = bytes(range(32))
        self.snapshot_resource_reference = fixture.binding.resource_reference
        self.last_persistence_kwargs: dict[str, object] | None = None
        self.clock_calls = 0
        self.uuid_calls = 0
        self.entropy_calls = 0

    def utc_clock(self) -> datetime:
        self.events.append("clock.utc")
        self.clock_calls += 1
        return NOW

    def uuid_factory(self) -> UUID:
        self.events.append("identity.uuid")
        self.uuid_calls += 1
        return UUID(CHALLENGE_ID)

    def challenge_token_entropy(self) -> bytes:
        self.events.append("entropy.token")
        self.entropy_calls += 1
        return self.entropy_value  # type: ignore[return-value]

    @contextmanager
    def installed(self) -> Any:
        real_parser = commands.parse_computer_execution_prepare_request
        real_limits_validator = commands.revalidate_computer_execution_request_against_limits

        def quarantine_snapshot(**kwargs: object) -> tuple[str, ...]:
            del kwargs
            self.events.append("query.quarantine_snapshot")
            if self.query_error is not None:
                raise self.query_error
            return self.quarantine_snapshot

        def snapshot(preparation: object) -> object:
            self.events.append("resource.snapshot")
            if self.snapshot_error is not None:
                raise self.snapshot_error
            if preparation is not self.fixture.preparation:
                raise RuntimeError("unexpected preparation")
            return SimpleNamespace(
                binding=self.fixture.binding,
                policy=self.fixture.policy,
                limits=self.fixture.limits,
                resource_reference=self.snapshot_resource_reference,
                physical_resource_lock_id=(self.fixture.binding.physical_resource_lock_id),
            )

        def parse(value: object, *, contract_id: str) -> object:
            self.events.append("request.parse")
            return real_parser(value, contract_id=contract_id)

        def validate(request: object, *, limits: object) -> object:
            self.events.append("request.validate_limits")
            if self.limits_error is not None:
                raise self.limits_error
            return real_limits_validator(request, limits=limits)

        def persist(**kwargs: object) -> object:
            self.events.append("persistence.prepare")
            self.last_persistence_kwargs = kwargs
            if self.persistence_error is not None:
                raise self.persistence_error
            challenge = kwargs["challenge"]
            assert isinstance(challenge, ComputerSupervisedChallenge)
            receipt = (
                ComputerChallengePreparationReceipt(challenge=challenge)
                if self.persistence_state is ComputerChallengePreparationState.PREPARED
                else None
            )
            return ComputerChallengePreparationPersistenceResult(
                state=self.persistence_state,
                receipt=receipt,
            )

        replacements = {
            "durable_quarantined_computer_resource_lock_ids": quarantine_snapshot,
            "snapshot_prepared_computer_resource": snapshot,
            "parse_computer_execution_prepare_request": parse,
            "revalidate_computer_execution_request_against_limits": validate,
            "prepare_durable_challenge": persist,
        }
        with ExitStack() as stack:
            for name, replacement in replacements.items():
                stack.enter_context(patch.object(commands, name, replacement))
            yield

    def service(self) -> commands.DirectSupervisedComputerExecutionService:
        return commands.DirectSupervisedComputerExecutionService(
            app_home=Path("/tmp/brane-direct-prepare-service"),
            catalog=self.catalog,
            process_gates=self.gates,
            utc_clock=self.utc_clock,
            monotonic_ns=lambda: 1_000,
            uuid_factory=self.uuid_factory,
            challenge_token_entropy=self.challenge_token_entropy,
        )

    def prepare(
        self,
        command: PrepareSupervisedComputerCommand | None = None,
    ) -> Any:
        with self.installed():
            return self.service().prepare_supervised(command or _prepare_command(self.fixture))


class DirectSupervisedComputerExecutionServiceTests(unittest.TestCase):
    def test_command_policy_origins_are_closed_per_operation(self) -> None:
        cases = (
            (commands.COMPUTER_EXECUTION_PREPARE_COMMAND, "local.cli", True),
            (commands.COMPUTER_EXECUTION_PREPARE_COMMAND, "local.http", True),
            (COMPUTER_EXECUTION_COMMAND_NAME, "local.cli", True),
            (COMPUTER_EXECUTION_COMMAND_NAME, "local.http", True),
            (commands.COMPUTER_EXECUTION_APPROVE_COMMAND, "local.cli", True),
            (commands.COMPUTER_EXECUTION_APPROVE_COMMAND, "local.http", False),
            (commands.COMPUTER_EXECUTION_PREPARE_COMMAND, "plugin.runtime", False),
            (COMPUTER_EXECUTION_COMMAND_NAME, "plugin.runtime", False),
            (commands.COMPUTER_EXECUTION_APPROVE_COMMAND, "plugin.runtime", False),
        )
        for command_name, origin, expected in cases:
            with self.subTest(command_name=command_name, origin=origin):
                decision = commands.COMPUTER_EXECUTION_COMMAND_POLICY.decide(
                    CommandRequest(
                        command_name=command_name,
                        origin=origin,
                    )
                )
                self.assertIs(decision.allowed, expected)

    def test_command_policy_denial_precedes_prepare_and_execute_effects(self) -> None:
        class _DeniedPolicy:
            def require_allowed(self, request: object) -> None:
                del request
                raise PermissionError("denied")

        fixture = _fixture(origin="local.http")
        preparation = _PreparationHarness(fixture)
        execution = _Harness(fixture)
        with patch.object(
            commands,
            "COMPUTER_EXECUTION_COMMAND_POLICY",
            _DeniedPolicy(),
        ):
            approval_admitted = commands.admit_local_cli_supervised_computer_execution_approval()
            prepare_result = preparation.prepare()
            execute_result = execution.execute()

        self.assertFalse(approval_admitted)
        self.assertIs(
            prepare_result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertIs(
            execute_result.state,
            ComputerExecutionDirectResultState.COMMAND_DENIED,
        )
        self.assertEqual(preparation.events, [])
        self.assertEqual(execution.events, [])

    def test_prepare_success_obeys_exact_validation_construction_and_persistence_order(
        self,
    ) -> None:
        fixture = _fixture(origin="local.http")
        harness = _PreparationHarness(fixture)

        result = harness.prepare()

        self.assertIs(result.state, PrepareSupervisedComputerCommandState.PREPARED)
        self.assertIs(type(result.prepare_result), ComputerExecutionPrepareResult)
        prepared = result.prepare_result
        assert isinstance(prepared, ComputerExecutionPrepareResult)
        self.assertEqual(
            harness.events,
            [
                "request.parse",
                "request.parse",
                "query.quarantine_snapshot",
                "catalog.prepare_challenge",
                "resource.snapshot",
                "request.validate_limits",
                "clock.utc",
                "identity.uuid",
                "entropy.token",
                "persistence.prepare",
            ],
        )
        self.assertEqual(
            harness.catalog.challenge_prepare_snapshots,
            [()],
        )
        self.assertEqual(
            harness.catalog.last_challenge_resource_reference,
            RESOURCE_REFERENCE,
        )
        self.assertEqual(harness.clock_calls, 1)
        self.assertEqual(harness.uuid_calls, 1)
        self.assertEqual(harness.entropy_calls, 1)
        self.assertEqual(prepared.schema_id, COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID)
        self.assertEqual(prepared.plan.challenge_id, CHALLENGE_ID)
        self.assertEqual(prepared.plan.issued_at, PREPARE_ISSUED_AT)
        self.assertEqual(prepared.plan.expires_at, PREPARE_EXPIRES_AT)
        self.assertEqual(prepared.plan.command_origin, "local.http")
        self.assertEqual(prepared.plan.authority_scope, AUTHORITY_SCOPE)
        self.assertEqual(prepared.plan.host_generation_id, HOST_GENERATION_ID)
        self.assertEqual(prepared.plan.binding_digest, fixture.binding.binding_digest)
        self.assertEqual(prepared.plan.policy_digest, fixture.policy.digest)
        self.assertEqual(prepared.plan.limits_digest, fixture.limits.digest)
        self.assertEqual(prepared.plan.request, fixture.request)
        self.assertEqual(
            prepared.challenge_packet.challenge_token.to_transport_value(),
            fixture.token.to_transport_value(),
        )
        assert harness.last_persistence_kwargs is not None
        persisted_challenge = harness.last_persistence_kwargs["challenge"]
        assert isinstance(persisted_challenge, ComputerSupervisedChallenge)
        self.assertEqual(
            prepared.plan_commitment,
            persisted_challenge.plan_commitment,
        )
        self.assertEqual(
            prepared.fingerprint,
            persisted_challenge.fingerprint,
        )
        self.assertEqual(
            harness.last_persistence_kwargs["now"],
            PREPARE_ISSUED_AT,
        )
        self.assertIs(type(persisted_challenge), ComputerSupervisedChallenge)
        durable_rendering = str(persisted_challenge.to_payload())
        self.assertNotIn(REQUEST_PATH_MARKER, durable_rendering)
        self.assertNotIn(fixture.token.to_transport_value(), durable_rendering)
        self.assertNotIn("physical.acquire", harness.events)
        self.assertNotIn("catalog.freeze", harness.events)
        self.assertNotIn("handoff.invoke", harness.events)

    def test_prepare_preflights_one_exact_contract_without_selecting_the_resource(
        self,
    ) -> None:
        for contract_id in (
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
        ):
            with self.subTest(contract_id=contract_id):
                fixture = _fixture(
                    origin="local.cli",
                    request_contract_id=contract_id,
                )
                harness = _PreparationHarness(fixture)

                result = harness.prepare(
                    _prepare_command(fixture, origin="local.cli"),
                )

                self.assertIs(
                    result.state,
                    PrepareSupervisedComputerCommandState.PREPARED,
                )
                prepared = result.prepare_result
                assert isinstance(prepared, ComputerExecutionPrepareResult)
                self.assertEqual(prepared.plan.request.contract_id, contract_id)
                self.assertEqual(prepared.plan.command_origin, "local.cli")

        mismatched = _fixture(
            request_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            binding_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID),
        )
        mismatch_harness = _PreparationHarness(mismatched)

        result = mismatch_harness.prepare(_prepare_command(mismatched))

        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertEqual(
            mismatch_harness.events,
            [
                "request.parse",
                "request.parse",
                "query.quarantine_snapshot",
                "catalog.prepare_challenge",
                "resource.snapshot",
            ],
        )
        self.assertEqual(
            mismatch_harness.catalog.last_challenge_resource_reference,
            RESOURCE_REFERENCE,
        )
        self.assertEqual(mismatch_harness.uuid_calls, 0)
        self.assertEqual(mismatch_harness.entropy_calls, 0)
        self.assertIsNone(mismatch_harness.last_persistence_kwargs)

    def test_prepare_denies_wrong_command_and_invalid_or_over_limit_request_before_ids(
        self,
    ) -> None:
        fixture = _fixture()
        wrong = _PreparationHarness(fixture)
        result = wrong.service().prepare_supervised(object())  # type: ignore[arg-type]
        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertEqual(wrong.events, [])

        invalid = _PreparationHarness(fixture)
        invalid_command = _prepare_command(
            fixture,
            request_payload={
                "schema_version": 1,
                "executable": REQUEST_PATH_MARKER,
                "arguments": ["argument-marker"],
                "cwd": "/tmp",
                "unknown": True,
            },
        )
        result = invalid.prepare(invalid_command)
        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertEqual(
            invalid.events,
            [
                "request.parse",
                "request.parse",
            ],
        )
        self.assertEqual(invalid.uuid_calls, 0)
        self.assertEqual(invalid.entropy_calls, 0)
        self.assertIsNone(invalid.last_persistence_kwargs)

        over_limit = _PreparationHarness(fixture)
        over_limit.limits_error = ComputerResourceBindingValidationError(
            "request exceeds sealed limits"
        )
        result = over_limit.prepare()
        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertEqual(over_limit.events[-1], "request.validate_limits")
        self.assertEqual(over_limit.clock_calls, 0)
        self.assertEqual(over_limit.uuid_calls, 0)
        self.assertEqual(over_limit.entropy_calls, 0)
        self.assertIsNone(over_limit.last_persistence_kwargs)

    def test_prepare_rejects_global_request_bounds_before_runtime_work(self) -> None:
        fixture = _fixture()
        cases = {
            "path_bytes": {
                "schema_version": 1,
                "executable": "/" + ("x" * 4_096),
                "arguments": [],
                "cwd": "/tmp",
            },
            "argument_count": {
                "schema_version": 1,
                "executable": REQUEST_PATH_MARKER,
                "arguments": ["x"] * 129,
                "cwd": "/tmp",
            },
            "argument_bytes": {
                "schema_version": 1,
                "executable": REQUEST_PATH_MARKER,
                "arguments": ["x" * 8_193],
                "cwd": "/tmp",
            },
            "aggregate_argument_bytes": {
                "schema_version": 1,
                "executable": REQUEST_PATH_MARKER,
                "arguments": ["x" * 8_192] * 9,
                "cwd": "/tmp",
            },
        }
        for case_name, request_payload in cases.items():
            with self.subTest(case_name=case_name):
                harness = _PreparationHarness(fixture)

                result = harness.prepare(
                    _prepare_command(
                        fixture,
                        request_payload=request_payload,
                    )
                )

                self.assertIs(
                    result.state,
                    PrepareSupervisedComputerCommandState.COMMAND_DENIED,
                )
                self.assertEqual(
                    harness.events,
                    ["request.parse", "request.parse"],
                )
                self.assertEqual(harness.uuid_calls, 0)
                self.assertEqual(harness.entropy_calls, 0)
                self.assertIsNone(harness.last_persistence_kwargs)

    def test_prepare_preflight_rejects_dual_match_and_maps_internal_failure(
        self,
    ) -> None:
        fixture = _fixture()
        command = _prepare_command(fixture)
        real_parser = commands.parse_computer_execution_prepare_request

        dual_match = _PreparationHarness(fixture)

        def parse_as_posix(value: object, *, contract_id: str) -> object:
            del contract_id
            dual_match.events.append("request.parse")
            return real_parser(
                value,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )

        with (
            dual_match.installed(),
            patch.object(
                commands,
                "parse_computer_execution_prepare_request",
                parse_as_posix,
            ),
        ):
            result = dual_match.service().prepare_supervised(command)

        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertEqual(
            dual_match.events,
            ["request.parse", "request.parse"],
        )
        self.assertEqual(dual_match.entropy_calls, 0)
        self.assertIsNone(dual_match.last_persistence_kwargs)

        internal_failure = _PreparationHarness(fixture)

        def fail_parser(value: object, *, contract_id: str) -> object:
            del value, contract_id
            internal_failure.events.append("request.parse")
            raise RuntimeError("prepare parser unavailable")

        with (
            internal_failure.installed(),
            patch.object(
                commands,
                "parse_computer_execution_prepare_request",
                fail_parser,
            ),
        ):
            result = internal_failure.service().prepare_supervised(command)

        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.UNAVAILABLE,
        )
        self.assertEqual(internal_failure.events, ["request.parse"])
        self.assertEqual(internal_failure.entropy_calls, 0)
        self.assertIsNone(internal_failure.last_persistence_kwargs)

    def test_prepare_maps_only_the_closed_persistence_states(self) -> None:
        fixture = _fixture()
        expected_states = {
            ComputerChallengePreparationState.PREPARED: (
                PrepareSupervisedComputerCommandState.PREPARED
            ),
            ComputerChallengePreparationState.RESOURCE_QUARANTINED: (
                PrepareSupervisedComputerCommandState.RESOURCE_QUARANTINED
            ),
            ComputerChallengePreparationState.APPROVED_EXISTS: (
                PrepareSupervisedComputerCommandState.APPROVED_EXISTS
            ),
            ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED: (
                PrepareSupervisedComputerCommandState.ACTIVE_LIMIT_REACHED
            ),
        }
        for persistence_state, expected_state in expected_states.items():
            with self.subTest(persistence_state=persistence_state):
                harness = _PreparationHarness(fixture)
                harness.persistence_state = persistence_state

                result = harness.prepare()

                self.assertIs(result.state, expected_state)
                if expected_state is PrepareSupervisedComputerCommandState.PREPARED:
                    self.assertIs(
                        type(result.prepare_result),
                        ComputerExecutionPrepareResult,
                    )
                else:
                    self.assertIsNone(result.prepare_result)
                self.assertEqual(harness.events.count("persistence.prepare"), 1)

    def test_prepare_discards_transient_result_on_every_persistence_uncertainty(
        self,
    ) -> None:
        fixture = _fixture()
        for persistence_error in (
            ComputerExecutionPersistenceUnavailableError(),
            ComputerExecutionPersistenceOutcomeUnknownError(
                quarantine_hint=None,
            ),
        ):
            with self.subTest(error_type=type(persistence_error).__name__):
                harness = _PreparationHarness(fixture)
                harness.persistence_error = persistence_error

                result = harness.prepare()

                self.assertIs(
                    result.state,
                    PrepareSupervisedComputerCommandState.UNAVAILABLE,
                )
                self.assertIsNone(result.prepare_result)
                self.assertEqual(harness.entropy_calls, 1)
                self.assertEqual(harness.events.count("persistence.prepare"), 1)
                rendered = repr(result)
                self.assertNotIn(
                    fixture.token.to_transport_value(),
                    rendered,
                )
                self.assertNotIn(REQUEST_PATH_MARKER, rendered)

    def test_prepare_rejects_malformed_persistence_capsules_and_propagates_base_exceptions(
        self,
    ) -> None:
        fixture = _fixture()
        malformed = _PreparationHarness(fixture)
        with (
            malformed.installed(),
            patch.object(
                commands,
                "prepare_durable_challenge",
                return_value=SimpleNamespace(
                    state=ComputerChallengePreparationState.PREPARED,
                    receipt=object(),
                ),
            ),
        ):
            result = malformed.service().prepare_supervised(_prepare_command(fixture))
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertIsNone(result.prepare_result)
        self.assertEqual(malformed.entropy_calls, 1)

        interrupted = _PreparationHarness(fixture)
        interrupted.query_error = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            interrupted.prepare()
        self.assertEqual(
            interrupted.events,
            ["request.parse", "request.parse", "query.quarantine_snapshot"],
        )
        self.assertEqual(interrupted.entropy_calls, 0)

    def test_prepare_runtime_snapshot_and_identity_failures_are_unavailable(
        self,
    ) -> None:
        fixture = _fixture()

        query_failure = _PreparationHarness(fixture)
        query_failure.query_error = RuntimeError("query unavailable")
        result = query_failure.prepare()
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertEqual(
            query_failure.events,
            ["request.parse", "request.parse", "query.quarantine_snapshot"],
        )

        catalog_failure = _PreparationHarness(fixture)
        durable_quarantine = "sha256:" + ("9" * 64)
        catalog_failure.quarantine_snapshot = (durable_quarantine,)
        catalog_failure.catalog.prepare_error = MountedComputerResourcesUnavailable(
            "runtime unavailable"
        )
        result = catalog_failure.prepare()
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertEqual(
            catalog_failure.events,
            [
                "request.parse",
                "request.parse",
                "query.quarantine_snapshot",
                "catalog.prepare_challenge",
            ],
        )
        self.assertEqual(
            catalog_failure.catalog.challenge_prepare_snapshots,
            [(durable_quarantine,)],
        )

        snapshot_failure = _PreparationHarness(fixture)
        snapshot_failure.snapshot_error = RuntimeError("snapshot unavailable")
        result = snapshot_failure.prepare()
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertEqual(snapshot_failure.events[-1], "resource.snapshot")

        mismatched_reference = _PreparationHarness(fixture)
        mismatched_reference.snapshot_resource_reference = "00000000-0000-4000-8000-000000000199"
        result = mismatched_reference.prepare()
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertEqual(
            mismatched_reference.events,
            [
                "request.parse",
                "request.parse",
                "query.quarantine_snapshot",
                "catalog.prepare_challenge",
                "resource.snapshot",
            ],
        )

    def test_prepare_validates_plan_before_entropy_and_entropy_before_persistence(
        self,
    ) -> None:
        fixture = _fixture()
        invalid_plan = _PreparationHarness(fixture)
        with (
            invalid_plan.installed(),
            patch.object(
                commands,
                "ComputerExecutionPlan",
                side_effect=RuntimeError("plan unavailable"),
            ),
        ):
            result = invalid_plan.service().prepare_supervised(_prepare_command(fixture))
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertEqual(invalid_plan.entropy_calls, 0)
        self.assertIsNone(invalid_plan.last_persistence_kwargs)

        for entropy_value in (b"short", bytearray(32), "not-bytes"):
            with self.subTest(entropy_type=type(entropy_value).__name__):
                invalid_entropy = _PreparationHarness(fixture)
                invalid_entropy.entropy_value = entropy_value
                result = invalid_entropy.prepare()
                self.assertIs(
                    result.state,
                    PrepareSupervisedComputerCommandState.UNAVAILABLE,
                )
                self.assertEqual(invalid_entropy.entropy_calls, 1)
                self.assertIsNone(invalid_entropy.last_persistence_kwargs)

    def test_prepare_result_factory_enforces_the_exact_domain_result_type(self) -> None:
        with self.assertRaises(RuntimeError):
            commands._prepare_command_result(  # type: ignore[attr-defined]
                state=PrepareSupervisedComputerCommandState.PREPARED,
                prepare_result=object(),
            )

    def test_http_success_obeys_exact_effect_and_disclosure_order(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.SUCCEEDED)
        self.assertEqual(result.operation_id, OPERATION_ID)
        self.assertEqual(result.provider_response, fixture.response)
        self.assertEqual(harness.handoff.invoke_count, 1)
        self.assertEqual(harness.persist_t2_calls, 1)
        self.assertEqual(
            harness.events,
            [
                "persistence.read_challenge",
                "persistence.classify",
                "http.acquire",
                "persistence.classify",
                "persistence.access_challenge",
                "physical.acquire",
                "physical.claim",
                "query.quarantine_snapshot",
                "catalog.prepare",
                "query.quarantine_snapshot",
                "catalog.freeze",
                "persistence.t1",
                "persistence.confirm_t1",
                "http.close",
                "handoff.claim",
                "clock.monotonic",
                "handoff.invoke",
                "persistence.t2",
                "persistence.confirm_t2",
                "physical.close_confirmed_t2",
            ],
        )
        self.assertEqual(harness.catalog.prepare_snapshots, [()])
        self.assertEqual(harness.catalog.freeze_snapshots, [()])
        self.assertIsNotNone(harness.last_persist_t1)
        assert harness.last_persist_t1 is not None
        http_idempotency = harness.last_persist_t1["http_idempotency"]
        self.assertEqual(http_idempotency.now, harness.last_persist_t1["recorded_at"])
        self.assertEqual(
            http_idempotency.scope.profile_namespace,
            COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        )
        self.assertIsNone(http_idempotency.scope.caller_plugin_id)
        self.assertIsNone(http_idempotency.scope.capability_name)
        self.assertIsNone(http_idempotency.scope.requested_provider_id)
        self.assertEqual(
            harness.handoff.last_invoke_kwargs["deadline_monotonic_ns"],
            120_000_001_000,
        )
        self.assertEqual(harness.handoff.last_invoke_kwargs["request"], fixture.request)
        self.assertEqual(harness.handoff.last_invoke_kwargs["limits"], fixture.limits)

    def test_cli_uses_same_service_without_any_idempotency_interaction(self) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.SUCCEEDED)
        self.assertNotIn("persistence.classify", harness.events)
        self.assertNotIn("http.acquire", harness.events)
        self.assertNotIn("http.close", harness.events)
        assert harness.last_persist_t1 is not None
        self.assertIsNone(harness.last_persist_t1["http_idempotency"])
        self.assertIsNone(harness.gates.last_physical_kwargs["http_idempotency_lease"])

    def test_posix_and_windows_packets_each_parse_under_exactly_one_contract(self) -> None:
        for contract_id in (
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
        ):
            with self.subTest(contract_id=contract_id):
                fixture = _fixture(request_contract_id=contract_id)
                harness = _Harness(fixture)
                result = harness.execute()
                self.assertIs(
                    result.state,
                    ComputerExecutionDirectResultState.SUCCEEDED,
                )
                self.assertEqual(
                    harness.handoff.last_invoke_kwargs["request"].contract_id,
                    contract_id,
                )

    def test_zero_or_dual_contract_parse_is_denied_before_durable_access(self) -> None:
        fixture = _fixture()
        invalid_command = ExecuteSupervisedComputerCommand(
            packet_payload={"invalid": True},
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key=IDEMPOTENCY_KEY,
        )
        invalid_harness = _Harness(fixture)
        result = invalid_harness.execute(invalid_command)
        self.assertIs(result.state, ComputerExecutionDirectResultState.COMMAND_DENIED)
        self.assertEqual(invalid_harness.events, [])

        dual_harness = _Harness(fixture)
        original_parser = challenge_packets.parse_computer_execution_challenge_packet

        def dual_parser(value: object, *, contract_id: str) -> object:
            del contract_id
            return original_parser(
                value,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )

        with (
            dual_harness.installed(),
            patch.object(
                challenge_packets,
                "parse_computer_execution_challenge_packet",
                dual_parser,
            ),
        ):
            result = dual_harness.service().execute_supervised(fixture.command)
        self.assertIs(result.state, ComputerExecutionDirectResultState.COMMAND_DENIED)
        self.assertEqual(dual_harness.events, [])

    def test_packet_mac_reference_origin_scope_and_token_key_mismatches_are_denied(
        self,
    ) -> None:
        fixture = _fixture()
        cases: list[ExecuteSupervisedComputerCommand] = []
        bad_mac = dict(fixture.packet_payload)
        bad_mac["challenge_token"] = ComputerExecutionChallengeToken(
            bytes(reversed(range(32)))
        ).to_transport_value()
        cases.append(
            ExecuteSupervisedComputerCommand(
                packet_payload=bad_mac,
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=IDEMPOTENCY_KEY,
            )
        )
        cases.append(
            ExecuteSupervisedComputerCommand(
                packet_payload=fixture.packet_payload,
                command_origin="local.http",
                authority_scope="bearer:wrong-scope",
                idempotency_key=IDEMPOTENCY_KEY,
            )
        )
        cases.append(
            ExecuteSupervisedComputerCommand(
                packet_payload=fixture.packet_payload,
                command_origin="local.cli",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=None,
            )
        )
        cases.append(
            ExecuteSupervisedComputerCommand(
                packet_payload=fixture.packet_payload,
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=fixture.token.to_transport_value(),
            )
        )
        changed_reference = dict(fixture.packet_payload)
        changed_reference["resource_reference"] = "00000000-0000-4000-8000-000000000199"
        cases.append(
            ExecuteSupervisedComputerCommand(
                packet_payload=changed_reference,
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=IDEMPOTENCY_KEY,
            )
        )

        for index, command in enumerate(cases):
            with self.subTest(index=index):
                harness = _Harness(fixture)
                result = harness.execute(command)
                self.assertIs(
                    result.state,
                    ComputerExecutionDirectResultState.COMMAND_DENIED,
                )
                self.assertEqual(harness.events, ["persistence.read_challenge"])
                self.assertEqual(harness.handoff.invoke_count, 0)

    def test_non_ascii_http_idempotency_key_is_not_mistaken_for_the_token(self) -> None:
        fixture = _fixture()
        command = ExecuteSupervisedComputerCommand(
            packet_payload=fixture.packet_payload,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="żądanie-1",
        )
        harness = _Harness(fixture)

        result = harness.execute(command)

        self.assertIs(result.state, ComputerExecutionDirectResultState.SUCCEEDED)
        assert harness.last_persist_t1 is not None
        self.assertEqual(
            harness.last_persist_t1["http_idempotency"].idempotency_key,
            "żądanie-1",
        )

    def test_missing_challenge_is_challenge_required(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.read_challenge = None

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.CHALLENGE_REQUIRED)
        self.assertEqual(result.challenge_id, CHALLENGE_ID)
        self.assertEqual(harness.events, ["persistence.read_challenge"])

    def test_packet_is_reverified_after_mutable_challenge_access(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.accessed_challenge = replace(
            fixture.approved_challenge,
            binding_digest="sha256:" + ("9" * 64),
        )

        result = harness.execute()

        self.assertIs(
            result.state,
            ComputerExecutionDirectResultState.COMMAND_DENIED,
        )
        self.assertEqual(
            harness.events,
            [
                "persistence.read_challenge",
                "persistence.classify",
                "http.acquire",
                "persistence.classify",
                "persistence.access_challenge",
                "http.close",
            ],
        )
        self.assertNotIn("physical.acquire", harness.events)
        self.assertEqual(harness.handoff.invoke_count, 0)

    def test_http_duplicate_and_conflict_return_before_catalog_or_gate(self) -> None:
        fixture = _fixture()
        for classification, expected in (
            (
                ComputerExecutionDuplicateClassification.IN_PROGRESS,
                ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
            ),
            (
                ComputerExecutionDuplicateClassification.COMPLETED,
                ComputerExecutionDirectResultState.DUPLICATE_COMPLETED,
            ),
            (
                ComputerExecutionDuplicateClassification.CONFLICT,
                ComputerExecutionDirectResultState.IDEMPOTENCY_CONFLICT,
            ),
        ):
            with self.subTest(classification=classification):
                harness = _Harness(fixture)
                harness.duplicate_classifications = [harness._duplicate(classification)]
                result = harness.execute()
                self.assertIs(result.state, expected)
                self.assertEqual(
                    harness.events,
                    ["persistence.read_challenge", "persistence.classify"],
                )
                self.assertNotIn("catalog.prepare", harness.events)
                self.assertEqual(harness.handoff.invoke_count, 0)

    def test_consumed_challenge_can_return_matching_duplicate_without_mounting(self) -> None:
        fixture = _fixture()
        consumed = consume_computer_supervised_challenge(
            fixture.approved_challenge,
            transitioned_at="2026-07-22T12:00:02Z",
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
        )
        harness = _Harness(fixture)
        harness.read_challenge = consumed
        harness.duplicate_classifications = [
            harness._duplicate(ComputerExecutionDuplicateClassification.COMPLETED)
        ]

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.DUPLICATE_COMPLETED)
        self.assertNotIn("catalog.prepare", harness.events)

    def test_http_reclassifies_under_gate_before_catalog(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.duplicate_classifications = [
            harness._duplicate(ComputerExecutionDuplicateClassification.ABSENT),
            harness._duplicate(ComputerExecutionDuplicateClassification.COMPLETED),
        ]

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.DUPLICATE_COMPLETED)
        self.assertEqual(
            harness.events,
            [
                "persistence.read_challenge",
                "persistence.classify",
                "http.acquire",
                "persistence.classify",
                "http.close",
            ],
        )

    def test_access_time_states_fail_without_provider_work(self) -> None:
        fixture = _fixture()
        expired = expire_computer_supervised_challenge(
            fixture.prepared_challenge,
            transitioned_at=EXPIRES_AT,
        )
        consumed = consume_computer_supervised_challenge(
            fixture.approved_challenge,
            transitioned_at="2026-07-22T12:00:02Z",
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
        )
        for challenge, expected in (
            (
                expired,
                ComputerExecutionDirectResultState.CHALLENGE_EXPIRED,
            ),
            (
                fixture.prepared_challenge,
                ComputerExecutionDirectResultState.APPROVAL_DENIED,
            ),
            (
                consumed,
                ComputerExecutionDirectResultState.APPROVAL_DENIED,
            ),
        ):
            with self.subTest(state=challenge.state):
                harness = _Harness(fixture)
                harness.accessed_challenge = challenge
                result = harness.execute()
                self.assertIs(result.state, expected)
                self.assertNotIn("catalog.prepare", harness.events)
                self.assertEqual(harness.handoff.invoke_count, 0)
                self.assertIn("http.close", harness.events)

    def test_physical_busy_and_process_quarantine_are_distinct(self) -> None:
        fixture = _fixture()
        busy = _Harness(fixture)
        busy.gates.physical_state = PhysicalResourceGateAcquireState.BUSY
        busy_result = busy.execute()
        self.assertIs(busy_result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertEqual(busy_result.reason_code, "resource_busy")
        self.assertNotIn("catalog.prepare", busy.events)

        quarantined = _Harness(fixture)
        quarantined.gates.physical_state = PhysicalResourceGateAcquireState.QUARANTINED
        quarantine_result = quarantined.execute()
        self.assertIs(
            quarantine_result.state,
            ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        )
        self.assertEqual(quarantine_result.operation_id, QUARANTINING_OPERATION_ID)
        self.assertNotIn("catalog.prepare", quarantined.events)

    def test_full_durable_quarantine_snapshots_guard_prepare_and_freeze(self) -> None:
        fixture = _fixture()
        lock_id = fixture.binding.physical_resource_lock_id

        first = _Harness(fixture)
        first.quarantine_snapshots = [(lock_id,)]
        first_result = first.execute()
        self.assertIs(
            first_result.state,
            ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        )
        self.assertNotIn("catalog.prepare", first.events)
        self.assertIn("query.quarantine_operation", first.events)

        second = _Harness(fixture)
        second.quarantine_snapshots = [(), (lock_id,)]
        second_result = second.execute()
        self.assertIs(
            second_result.state,
            ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        )
        self.assertIn("catalog.prepare", second.events)
        self.assertNotIn("catalog.freeze", second.events)

        unknown = _Harness(fixture)
        unknown.quarantine_snapshots = [(lock_id,)]
        unknown.quarantining_operation = None
        unknown_result = unknown.execute()
        self.assertIs(
            unknown_result.state,
            ComputerExecutionDirectResultState.UNAVAILABLE,
        )
        self.assertIsNone(unknown_result.operation_id)

    def test_each_catalog_drift_code_is_durably_invalidated_before_denial(self) -> None:
        fixture = _fixture()
        expected = {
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
        for drift_code, invalidation_code in expected.items():
            for phase in ("prepare", "freeze"):
                with self.subTest(code=drift_code, phase=phase):
                    harness = _Harness(fixture)
                    error = MountedComputerResourceIdentityDrift(drift_code)
                    if phase == "prepare":
                        harness.catalog.prepare_error = error
                    else:
                        harness.catalog.freeze_error = error
                    result = harness.execute()
                    self.assertIs(
                        result.state,
                        ComputerExecutionDirectResultState.APPROVAL_DENIED,
                    )
                    self.assertEqual(result.reason_code, invalidation_code.value)
                    self.assertEqual(harness.invalidate_codes, [invalidation_code])
                    self.assertEqual(harness.handoff.invoke_count, 0)

    def test_operational_catalog_unavailability_does_not_invalidate_challenge(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.catalog.prepare_error = MountedComputerResourcesUnavailable("fixed unavailable")

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertEqual(harness.invalidate_codes, [])
        self.assertEqual(harness.handoff.invoke_count, 0)

    def test_packet_contract_must_match_fresh_prepared_binding(self) -> None:
        fixture = _fixture(
            request_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            binding_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID),
        )
        harness = _Harness(fixture)

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.COMMAND_DENIED)
        self.assertIn("catalog.prepare", harness.events)
        self.assertNotIn("catalog.freeze", harness.events)
        self.assertEqual(harness.handoff.invoke_count, 0)

    def test_every_non_written_t1_state_closes_handoff_without_provider_work(self) -> None:
        fixture = _fixture()
        for state, expected in (
            (
                ComputerExecutionT1PersistenceState.EXPIRED,
                ComputerExecutionDirectResultState.CHALLENGE_EXPIRED,
            ),
            (
                ComputerExecutionT1PersistenceState.IDEMPOTENCY_CONFLICT,
                ComputerExecutionDirectResultState.IDEMPOTENCY_CONFLICT,
            ),
            (
                ComputerExecutionT1PersistenceState.DUPLICATE_IN_PROGRESS,
                ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
            ),
            (
                ComputerExecutionT1PersistenceState.DUPLICATE_COMPLETED,
                ComputerExecutionDirectResultState.DUPLICATE_COMPLETED,
            ),
        ):
            with self.subTest(state=state):
                harness = _Harness(fixture)
                record = (
                    SimpleNamespace(invocation_id=QUARANTINING_OPERATION_ID)
                    if state
                    in {
                        ComputerExecutionT1PersistenceState.DUPLICATE_IN_PROGRESS,
                        ComputerExecutionT1PersistenceState.DUPLICATE_COMPLETED,
                    }
                    else SimpleNamespace(invocation_id=None)
                )
                harness.t1_result = SimpleNamespace(
                    state=state,
                    receipt=None,
                    idempotency_record=record,
                )
                result = harness.execute()
                self.assertIs(result.state, expected)
                self.assertIn("handoff.close_pre_t1", harness.events)
                self.assertIn("physical.close_pre_t1", harness.events)
                self.assertEqual(harness.handoff.invoke_count, 0)
                self.assertNotIn("catalog.retain_quarantine", harness.events)

        unavailable = _Harness(fixture)
        unavailable.persist_t1_error = ComputerExecutionPersistenceUnavailableError()
        result = unavailable.execute()
        self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertIn("handoff.close_pre_t1", unavailable.events)
        self.assertNotIn("catalog.retain_quarantine", unavailable.events)

    def test_uncertainty_at_every_post_t1_boundary_quarantines_in_exact_order(self) -> None:
        fixture = _fixture()

        def cases() -> list[tuple[str, _Harness]]:
            persist = _Harness(fixture)
            persist.persist_t1_error = RuntimeError("t1 uncertainty")
            confirm = _Harness(fixture)
            confirm.confirm_t1_error = RuntimeError("t1 readback uncertainty")
            http_release = _Harness(fixture)
            http_release.gates.http_lease.close_error = RuntimeError("release failed")
            claim = _Harness(fixture)
            claim.handoff.claim_error = RuntimeError("claim failed")
            monotonic = _Harness(fixture)
            monotonic.monotonic_error = RuntimeError("clock failed")
            invoke = _Harness(fixture)
            invoke.handoff.invoke_error = RuntimeError(PROVIDER_EXCEPTION_MARKER)
            invalid_response = _Harness(fixture)
            invalid_response.handoff.response = {"invalid": True}
            before_t2 = _Harness(fixture)
            before_t2.clock_error_after_calls = 4
            t2 = _Harness(fixture)
            t2.persist_t2_error = RuntimeError("t2 uncertainty")
            confirm_t2_harness = _Harness(fixture)
            confirm_t2_harness.confirm_t2_error = RuntimeError("t2 readback uncertainty")
            return [
                ("persist_t1", persist),
                ("confirm_t1", confirm),
                ("http_release", http_release),
                ("claim", claim),
                ("monotonic", monotonic),
                ("invoke", invoke),
                ("invalid_response", invalid_response),
                ("before_t2", before_t2),
                ("persist_t2", t2),
                ("confirm_t2", confirm_t2_harness),
            ]

        for name, harness in cases():
            with self.subTest(name=name):
                result = harness.execute()
                self.assertIs(
                    result.state,
                    ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
                )
                self.assertEqual(result.operation_id, OPERATION_ID)
                self.assertIsNone(result.provider_response)
                quarantine_index = harness.events.index("physical.quarantine")
                retain_index = harness.events.index("catalog.retain_quarantine")
                abandon_index = harness.events.index("physical.abandon")
                self.assertLess(quarantine_index, retain_index)
                self.assertLess(retain_index, abandon_index)
                self.assertNotIn("handoff.close_pre_t1", harness.events)
                self.assertLessEqual(harness.persist_t2_calls, 1)

    def test_t2_is_irreversibly_attempted_once_and_output_is_never_disclosed_on_failure(
        self,
    ) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.persist_t2_error = RuntimeError("rollback was proven but retry is forbidden")

        result = harness.execute()

        self.assertEqual(harness.persist_t2_calls, 1)
        self.assertIs(result.state, ComputerExecutionDirectResultState.OUTCOME_UNKNOWN)
        self.assertIsNone(result.provider_response)
        self.assertNotIn(OUTPUT_MARKER.decode("ascii"), repr(result))
        self.assertNotIn(OUTPUT_MARKER.decode("ascii"), str(result.to_payload()))

    def test_unacknowledged_catalog_fence_retains_gate_custody_without_abandon(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError("provider outcome is uncertain")
        harness.catalog.retain_error = RuntimeError("fence acknowledgement lost")

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.OUTCOME_UNKNOWN)
        self.assertIn("physical.quarantine", harness.events)
        self.assertIn("catalog.retain_quarantine", harness.events)
        self.assertNotIn("physical.abandon", harness.events)
        self.assertFalse(harness.physical_handoff.closed)
        assert harness.last_service is not None
        retained = harness.last_service._unfenced_custodies
        self.assertEqual(len(retained), 1)
        self.assertIs(retained[0].physical_handoff, harness.physical_handoff)
        self.assertIs(retained[0].handoff, harness.handoff)

        harness.catalog.retain_error = None
        shutdown = harness.last_service.finish_shutdown(timeout_seconds=1.0)

        self.assertIs(
            shutdown.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertIn("shutdown.physical.abandon", harness.events)
        self.assertLess(
            len(harness.last_service._unfenced_custodies),
            1,
        )

    def test_physical_quarantine_acknowledgement_precedes_catalog_fence(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError("provider outcome is uncertain")
        harness.physical_handoff.quarantine_error = RuntimeError(
            "physical quarantine acknowledgement lost"
        )

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.OUTCOME_UNKNOWN)
        self.assertNotIn("catalog.retain_quarantine", harness.events)
        assert harness.last_service is not None
        self.assertEqual(len(harness.last_service._unfenced_custodies), 1)

        harness.physical_handoff.quarantine_error = None
        harness.last_service.finish_shutdown(timeout_seconds=1.0)

        quarantine_index = harness.events.index("shutdown.physical.quarantine")
        retain_index = harness.events.index("catalog.retain_quarantine")
        abandon_index = harness.events.index("shutdown.physical.abandon")
        self.assertLess(quarantine_index, retain_index)
        self.assertLess(retain_index, abandon_index)
        self.assertEqual(harness.last_service._unfenced_custodies, [])

    def test_zero_timeout_skips_external_fence_and_remaining_budget_is_forwarded(
        self,
    ) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError("provider outcome is uncertain")
        harness.catalog.retain_error = RuntimeError("fence acknowledgement lost")

        harness.execute()
        assert harness.last_service is not None
        retain_calls_before_zero = harness.events.count("catalog.retain_quarantine")

        harness.last_service.finish_shutdown(timeout_seconds=0.0)

        self.assertEqual(
            harness.events.count("catalog.retain_quarantine"),
            retain_calls_before_zero,
        )
        self.assertEqual(harness.gates.finish_timeouts[-1], 0.0)
        self.assertNotIn("shutdown.physical.abandon", harness.events)

        harness.catalog.retain_error = None
        harness.catalog.retain_delay_seconds = 0.01
        harness.last_service.finish_shutdown(timeout_seconds=0.05)

        self.assertGreaterEqual(harness.gates.finish_timeouts[-1], 0.0)
        self.assertLess(harness.gates.finish_timeouts[-1], 0.05)
        self.assertIn("shutdown.physical.abandon", harness.events)

    def test_second_wrapper_cleanup_discards_a_stale_retained_custody(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.t1_result = SimpleNamespace(
            state=ComputerExecutionT1PersistenceState.EXPIRED,
            receipt=None,
            idempotency_record=None,
        )
        harness.handoff.close_errors = [RuntimeError("one-shot close failure")]

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertEqual(harness.events.count("handoff.close_pre_t1"), 2)
        self.assertTrue(harness.physical_handoff.closed)
        assert harness.last_service is not None
        self.assertEqual(harness.last_service._unfenced_custodies, [])

    def test_failed_pre_t1_handoff_close_retains_gate_until_shutdown_retry(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.t1_result = SimpleNamespace(
            state=ComputerExecutionT1PersistenceState.EXPIRED,
            receipt=None,
            idempotency_record=None,
        )
        harness.handoff.close_error = RuntimeError("handoff close not acknowledged")

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertNotIn("physical.close_pre_t1", harness.events)
        self.assertFalse(harness.physical_handoff.closed)
        assert harness.last_service is not None
        self.assertEqual(len(harness.last_service._unfenced_custodies), 1)

        harness.handoff.close_error = None
        harness.last_service.finish_shutdown(timeout_seconds=1.0)

        self.assertIn("shutdown.physical.close_pre_t1", harness.events)
        self.assertTrue(harness.physical_handoff.closed)
        self.assertEqual(harness.last_service._unfenced_custodies, [])

    def test_confirmed_t2_release_failure_is_retryable_without_quarantine(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.physical_handoff.close_error = RuntimeError("physical release acknowledgement lost")

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertEqual(result.operation_id, OPERATION_ID)
        self.assertIsNone(result.provider_response)
        self.assertNotIn("catalog.retain_quarantine", harness.events)
        assert harness.last_service is not None
        self.assertEqual(len(harness.last_service._unfenced_custodies), 1)

        harness.physical_handoff.close_error = None
        harness.last_service.finish_shutdown(timeout_seconds=0.0)

        self.assertTrue(harness.physical_handoff.closed)
        self.assertEqual(harness.last_service._unfenced_custodies, [])
        self.assertNotIn("catalog.retain_quarantine", harness.events)

    def test_base_exceptions_are_cleaned_up_by_phase_and_propagated(self) -> None:
        fixture = _fixture()

        pre_t1 = _Harness(fixture)
        pre_t1.catalog.prepare_error = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            pre_t1.execute()
        self.assertIn("physical.close_pre_t1", pre_t1.events)
        self.assertNotIn("catalog.retain_quarantine", pre_t1.events)

        during_t1 = _Harness(fixture)
        during_t1.persist_t1_error = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            during_t1.execute()
        self.assertEqual(
            [
                event
                for event in during_t1.events
                if event
                in {
                    "physical.quarantine",
                    "catalog.retain_quarantine",
                    "physical.abandon",
                }
            ],
            [
                "physical.quarantine",
                "catalog.retain_quarantine",
                "physical.abandon",
            ],
        )

        provider = _Harness(fixture)
        provider.handoff.invoke_error = SystemExit(7)
        with self.assertRaises(SystemExit):
            provider.execute()
        self.assertIn("catalog.retain_quarantine", provider.events)

        after_t2 = _Harness(fixture)
        after_t2.physical_handoff.close_error = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            after_t2.execute()
        self.assertIn("persistence.confirm_t2", after_t2.events)
        self.assertNotIn("catalog.retain_quarantine", after_t2.events)

    def test_real_gate_call_to_store_base_exception_releases_exact_handoff(self) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)
        real_gates = ComputerExecutionProcessGates()
        raising_gates = _RaiseAfterPhysicalAcquire(real_gates)

        with harness.installed(fake_physical_handoff=False):
            service = harness.service(process_gates=raising_gates)
            with self.assertRaises(KeyboardInterrupt):
                service.execute_supervised(fixture.command)

        real_gates.begin_shutdown()
        shutdown = real_gates.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            shutdown.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(shutdown.active_physical_leases, 0)
        self.assertEqual(shutdown.newly_quarantined_physical_resources, 0)
        self.assertNotIn("catalog.prepare", harness.events)

    def test_real_gate_foreign_thread_retained_custody_drains_during_shutdown(
        self,
    ) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError("provider outcome is uncertain")
        harness.catalog.retain_error = RuntimeError("fence acknowledgement lost")
        real_gates = ComputerExecutionProcessGates()
        service = harness.service(process_gates=real_gates)
        results: list[Any] = []
        failures: list[BaseException] = []

        def execute_on_worker() -> None:
            try:
                results.append(service.execute_supervised(fixture.command))
            except BaseException as error:
                failures.append(error)

        with harness.installed(fake_physical_handoff=False):
            worker = threading.Thread(target=execute_on_worker)
            worker.start()
            worker.join(timeout=2.0)

        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(len(results), 1)
        self.assertIs(
            results[0].state,
            ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
        )
        retain_calls_before_zero = harness.events.count("catalog.retain_quarantine")
        started = time.monotonic()
        incomplete = service.finish_shutdown(timeout_seconds=0.0)
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 0.1)
        self.assertEqual(
            harness.events.count("catalog.retain_quarantine"),
            retain_calls_before_zero,
        )
        self.assertIs(
            incomplete.state,
            ComputerExecutionProcessGateShutdownState.INCOMPLETE,
        )
        self.assertEqual(incomplete.active_physical_leases, 1)

        harness.catalog.retain_error = None
        completed = service.finish_shutdown(timeout_seconds=1.0)

        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(completed.active_physical_leases, 0)
        self.assertEqual(service._unfenced_custodies, [])

    def test_real_gate_worker_pre_t1_handoff_failures_remain_safely_drained(
        self,
    ) -> None:
        fixture = _fixture(origin="local.cli")
        for failure_kind in ("one_shot", "persistent"):
            with self.subTest(failure_kind=failure_kind):
                harness = _Harness(fixture)
                harness.t1_result = SimpleNamespace(
                    state=ComputerExecutionT1PersistenceState.EXPIRED,
                    receipt=None,
                    idempotency_record=None,
                )
                if failure_kind == "one_shot":
                    harness.handoff.close_errors = [
                        RuntimeError("one-shot supervisor close failure")
                    ]
                else:
                    harness.handoff.close_error = RuntimeError(
                        "persistent supervisor close failure"
                    )
                real_gates = ComputerExecutionProcessGates()
                service = harness.service(process_gates=real_gates)
                results: list[Any] = []
                failures: list[BaseException] = []

                def execute_on_worker(
                    execution_service: commands.DirectSupervisedComputerExecutionService,
                    result_sink: list[Any],
                    failure_sink: list[BaseException],
                ) -> None:
                    try:
                        result_sink.append(execution_service.execute_supervised(fixture.command))
                    except BaseException as error:
                        failure_sink.append(error)

                with harness.installed(fake_physical_handoff=False):
                    worker = threading.Thread(
                        target=execute_on_worker,
                        args=(service, results, failures),
                    )
                    worker.start()
                    worker.join(timeout=2.0)

                self.assertFalse(worker.is_alive())
                self.assertEqual(failures, [])
                self.assertEqual(len(results), 1)
                self.assertIs(
                    results[0].state,
                    ComputerExecutionDirectResultState.UNAVAILABLE,
                )
                if failure_kind == "one_shot":
                    self.assertEqual(service._unfenced_custodies, [])
                    completed = service.finish_shutdown(timeout_seconds=0.0)
                    self.assertIs(
                        completed.state,
                        ComputerExecutionProcessGateShutdownState.COMPLETE,
                    )
                else:
                    self.assertEqual(len(service._unfenced_custodies), 1)
                    incomplete = service.finish_shutdown(timeout_seconds=0.0)
                    self.assertIs(
                        incomplete.state,
                        ComputerExecutionProcessGateShutdownState.INCOMPLETE,
                    )
                    self.assertEqual(incomplete.active_physical_leases, 1)
                    harness.handoff.close_error = None
                    completed = service.finish_shutdown(timeout_seconds=1.0)
                    self.assertIs(
                        completed.state,
                        ComputerExecutionProcessGateShutdownState.COMPLETE,
                    )
                    self.assertEqual(service._unfenced_custodies, [])

    def test_real_gate_t1_base_exception_quarantines_without_callback(self) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)
        harness.persist_t1_error = KeyboardInterrupt()
        real_gates = ComputerExecutionProcessGates()

        with harness.installed(fake_physical_handoff=False):
            service = harness.service(process_gates=real_gates)
            with self.assertRaises(KeyboardInterrupt):
                service.execute_supervised(fixture.command)

        self.assertEqual(harness.handoff.invoke_count, 0)
        self.assertEqual(harness.persist_t2_calls, 0)
        self.assertEqual(
            real_gates.quarantined_operation_id(
                physical_resource_lock_id=fixture.binding.physical_resource_lock_id
            ),
            OPERATION_ID,
        )
        completed = service.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )

    def test_real_gate_t2_interruptions_never_disclose_transient_response(self) -> None:
        fixture = _fixture(origin="local.cli")

        confirm_harness = _Harness(fixture)
        confirm_harness.confirm_t2_error = RuntimeError("T2 confirmation interrupted")
        confirm_gates = ComputerExecutionProcessGates()
        with confirm_harness.installed(fake_physical_handoff=False):
            confirm_service = confirm_harness.service(process_gates=confirm_gates)
            confirm_result = confirm_service.execute_supervised(fixture.command)

        self.assertIs(
            confirm_result.state,
            ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
        )
        self.assertIsNone(confirm_result.provider_response)
        self.assertEqual(
            confirm_gates.quarantined_operation_id(
                physical_resource_lock_id=fixture.binding.physical_resource_lock_id
            ),
            OPERATION_ID,
        )
        self.assertIs(
            confirm_service.finish_shutdown(timeout_seconds=0.0).state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )

        close_harness = _Harness(fixture)
        close_gates = ComputerExecutionProcessGates()

        def interrupted_close(
            _handoff: commands.PhysicalResourceGateOperationHandoff,
        ) -> None:
            raise RuntimeError("confirmed T2 release interrupted")

        with (
            close_harness.installed(fake_physical_handoff=False),
            patch.object(
                commands.PhysicalResourceGateOperationHandoff,
                "close_after_confirmed_t2",
                interrupted_close,
            ),
        ):
            close_service = close_harness.service(process_gates=close_gates)
            close_result = close_service.execute_supervised(fixture.command)

        self.assertIs(
            close_result.state,
            ComputerExecutionDirectResultState.UNAVAILABLE,
        )
        self.assertEqual(close_result.reason_code, "release_unavailable")
        self.assertIsNone(close_result.provider_response)
        self.assertIsNone(
            close_gates.quarantined_operation_id(
                physical_resource_lock_id=fixture.binding.physical_resource_lock_id
            )
        )
        self.assertEqual(len(close_service._unfenced_custodies), 1)
        completed = close_service.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(close_service._unfenced_custodies, [])

    def test_real_gate_failure_results_do_not_leak_sensitive_transient_values(
        self,
    ) -> None:
        fixture = _fixture(origin="local.cli")
        secret_exception = RuntimeError(
            " ".join(
                (
                    PROVIDER_EXCEPTION_MARKER,
                    fixture.token.to_transport_value(),
                    REQUEST_PATH_MARKER,
                    OUTPUT_MARKER.decode("ascii"),
                )
            )
        )
        for phase in ("t1", "provider", "t2"):
            with self.subTest(phase=phase):
                harness = _Harness(fixture)
                if phase == "t1":
                    harness.persist_t1_error = secret_exception
                elif phase == "provider":
                    harness.handoff.invoke_error = secret_exception
                else:
                    harness.persist_t2_error = secret_exception
                real_gates = ComputerExecutionProcessGates()
                with harness.installed(fake_physical_handoff=False):
                    service = harness.service(process_gates=real_gates)
                    result = service.execute_supervised(fixture.command)

                rendered = repr(result) + str(result.to_payload())
                self.assertIs(
                    result.state,
                    ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(result.provider_response)
                for marker in (
                    PROVIDER_EXCEPTION_MARKER,
                    fixture.token.to_transport_value(),
                    REQUEST_PATH_MARKER,
                    OUTPUT_MARKER.decode("ascii"),
                ):
                    self.assertNotIn(marker, rendered)
                    self.assertNotIn(marker, " ".join(harness.events))
                self.assertIs(
                    service.finish_shutdown(timeout_seconds=0.0).state,
                    ComputerExecutionProcessGateShutdownState.COMPLETE,
                )

    def test_failure_metadata_never_echoes_token_request_output_or_exception(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError(
            " ".join(
                (
                    PROVIDER_EXCEPTION_MARKER,
                    fixture.token.to_transport_value(),
                    REQUEST_PATH_MARKER,
                    OUTPUT_MARKER.decode("ascii"),
                )
            )
        )

        result = harness.execute()
        rendered = repr(result) + str(result.to_payload())

        self.assertIs(result.state, ComputerExecutionDirectResultState.OUTCOME_UNKNOWN)
        for marker in (
            PROVIDER_EXCEPTION_MARKER,
            fixture.token.to_transport_value(),
            REQUEST_PATH_MARKER,
            OUTPUT_MARKER.decode("ascii"),
        ):
            self.assertNotIn(marker, rendered)
            self.assertNotIn(marker, " ".join(harness.events))
        assert harness.last_persist_t1 is not None
        self.assertNotIn("request", harness.last_persist_t1)
        self.assertIsNone(harness.last_persist_t2)

    def test_shutdown_methods_delegate_to_the_process_gate_manager(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        service = harness.service()

        service.begin_shutdown()
        result = service.finish_shutdown(timeout_seconds=1.0)

        self.assertEqual(result, harness.gates.shutdown_result)
        self.assertEqual(
            harness.events,
            [
                "gates.begin_shutdown",
                "gates.begin_shutdown",
                "gates.finish_shutdown",
            ],
        )

    def test_monotonic_clock_has_the_host_default_when_not_injected(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)

        service = commands.DirectSupervisedComputerExecutionService(
            app_home=Path("/tmp/brane-direct-service-default-clock"),
            catalog=harness.catalog,
            process_gates=harness.gates,
        )

        self.assertIs(service._monotonic_ns, commands.time.monotonic_ns)


if __name__ == "__main__":
    unittest.main()
