from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from branespace.app.services.computer_executions.direct.dtos import (
    ExecuteSupervisedComputerCommand,
    PrepareSupervisedComputerCommand,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    create_prepared_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengeToken,
    ComputerExecutionPlan,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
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
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    seal_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    seal_computer_execution_direct_policy,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_mounted_computer_resource,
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
    shell_profiles: tuple[ComputerResourceShellProfile, ...] | None = None,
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
        shell_profiles=shell_profiles
        if shell_profiles is not None
        else (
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
