from __future__ import annotations

from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    create_prepared_computer_supervised_challenge,
    seal_computer_supervised_authority,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengeToken,
    ComputerExecutionPlan,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    seal_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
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
    COMPUTER_RESOURCE_CONTAINMENT_NONE,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    COMPUTER_RESOURCE_PLATFORM_MACOS,
    COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
    COMPUTER_RESOURCE_TRUSTED_HOST,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_mounted_computer_resource,
)

CHALLENGE_ID = "00000000-0000-4000-8000-000000000001"
HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000002"
AUTHORITY_ID = "00000000-0000-4000-8000-000000000003"
OPERATION_ID = "00000000-0000-4000-8000-000000000004"
RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000005"
INTENT_EVENT_ID = "00000000-0000-4000-8000-000000000006"
ISSUED_AT = "2026-07-22T12:00:00Z"
EXPIRES_AT = "2026-07-22T12:05:00Z"
DIGEST_2 = "sha256:" + ("2" * 64)
DIGEST_3 = "sha256:" + ("3" * 64)
DIGEST_6 = "sha256:" + ("6" * 64)


def _request(*, arguments: list[str] | None = None) -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": "/bin/printf",
            "arguments": ["%s", "hello"] if arguments is None else arguments,
            "cwd": "/tmp",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def _plan(
    *,
    request: ComputerExecutionRequest | None = None,
    command_origin: str = "local.cli",
    authority_scope: str = "app_home:/tmp/brane",
    binding_digest: str = DIGEST_6,
    policy_digest: str = DIGEST_3,
    limits_digest: str = DIGEST_2,
) -> ComputerExecutionPlan:
    return ComputerExecutionPlan(
        schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
        profile_id=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        challenge_id=CHALLENGE_ID,
        host_generation_id=HOST_GENERATION_ID,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        command_origin=command_origin,
        actor_id=COMPUTER_EXECUTION_ACTOR_ID,
        authority_scope=authority_scope,
        presenter_id=COMPUTER_EXECUTION_PRESENTER_ID,
        approval_method=COMPUTER_EXECUTION_APPROVAL_METHOD,
        resource_reference=RESOURCE_REFERENCE,
        binding_digest=binding_digest,
        policy_digest=policy_digest,
        limits_digest=limits_digest,
        issued_at=ISSUED_AT,
        expires_at=EXPIRES_AT,
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        request=_request() if request is None else request,
    )


def _prepared(
    *,
    plan: ComputerExecutionPlan | None = None,
    token: ComputerExecutionChallengeToken | None = None,
    physical_resource_lock_id: str = DIGEST_2,
) -> ComputerSupervisedChallenge:
    actual_plan = _plan() if plan is None else plan
    actual_token = ComputerExecutionChallengeToken(bytes(range(32))) if token is None else token
    return create_prepared_computer_supervised_challenge(
        plan=actual_plan,
        physical_resource_lock_id=physical_resource_lock_id,
        token=actual_token,
    )


def _consumed(
    *,
    plan: ComputerExecutionPlan | None = None,
    physical_resource_lock_id: str = DIGEST_2,
) -> tuple[ComputerSupervisedChallenge, ComputerSupervisedAuthority]:
    prepared = _prepared(plan=plan, physical_resource_lock_id=physical_resource_lock_id)
    approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
    consumed = consume_computer_supervised_challenge(
        approved,
        transitioned_at=ISSUED_AT,
        authority_id=AUTHORITY_ID,
        operation_id=OPERATION_ID,
    )
    return consumed, seal_computer_supervised_authority(consumed)


def _resource_values():
    limits = ComputerExecutionLimits(
        schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        deadline_milliseconds=120_000,
        stdout_bytes=786_432,
        stderr_bytes=786_432,
        argument_count=128,
        argument_bytes=8_192,
        aggregate_argument_bytes=65_536,
        command_line_limit=None,
        command_line_unit="none",
        concurrency=1,
    )
    affordances = ComputerResourceAffordances(
        filesystem="ambient",
        network="ambient",
        persistence="ambient",
        stdin="eof",
        pty="unsupported",
        streaming="buffered",
        background="unsupported",
        descendant_lifetime="unmanaged",
    )
    declaration = ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.macos.current_user",
        provider_principal_revision="provider-principal-revision",
        display_label="Local macOS computer",
        target_kind=COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
        platform_family=COMPUTER_RESOURCE_PLATFORM_MACOS,
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="local.zsh",
                executable="/bin/zsh",
                executable_revision="darwin-zsh-v1",
                dialect_id="posix.shell",
            ),
        ),
        principal_class=COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
        trust_class=COMPUTER_RESOURCE_TRUSTED_HOST,
        containment=COMPUTER_RESOURCE_CONTAINMENT_NONE,
        affordances=affordances,
        limits=limits,
    )
    mounted_resource = seal_mounted_computer_resource(
        host_generation_id=HOST_GENERATION_ID,
        declaration=declaration,
        resource_reference=RESOURCE_REFERENCE,
        provider_id="computer.local_macos",
        provider_plugin_id="ai.branespace.computer.local_macos",
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest="sha256:" + ("a" * 64),
        runtime_artifact_revision="sha256:" + ("b" * 64),
        contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        runtime_sidecar_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        runtime_sidecar_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        runtime_sidecar_contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        host_platform_family=COMPUTER_RESOURCE_PLATFORM_MACOS,
        host_platform_release="15.5",
        host_platform_build="24F74",
        host_architecture="arm64",
    )
    policy = seal_computer_execution_direct_policy(limits=limits)
    binding = seal_computer_execution_binding(
        mounted_resource=mounted_resource,
        policy=policy,
        host_principal_revision="uid:501",
    )
    return limits, policy, binding
