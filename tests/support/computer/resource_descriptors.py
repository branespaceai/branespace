from __future__ import annotations

from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceDescriptor,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_computer_resource_descriptor,
)

_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000005"
_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_ARTIFACT_REVISION = "sha256:" + ("2" * 64)


def _affordances() -> ComputerResourceAffordances:
    return ComputerResourceAffordances(
        filesystem="ambient",
        network="ambient",
        persistence="ambient",
        stdin="eof",
        pty="unsupported",
        streaming="buffered",
        background="unsupported",
        descendant_lifetime="unmanaged",
    )


def _limits(
    *,
    deadline_milliseconds: int = 120_000,
    stdout_bytes: int = 786_432,
    stderr_bytes: int = 786_432,
    argument_count: int = 128,
    argument_bytes: int = 8_192,
    aggregate_argument_bytes: int = 65_536,
    command_line_limit: int | None = None,
    command_line_unit: str = "none",
    concurrency: int = 1,
) -> ComputerExecutionLimits:
    return ComputerExecutionLimits(
        schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        deadline_milliseconds=deadline_milliseconds,
        stdout_bytes=stdout_bytes,
        stderr_bytes=stderr_bytes,
        argument_count=argument_count,
        argument_bytes=argument_bytes,
        aggregate_argument_bytes=aggregate_argument_bytes,
        command_line_limit=command_line_limit,
        command_line_unit=command_line_unit,
        concurrency=concurrency,
    )


def _shell_profile(
    *,
    shell_profile_id: str = "shell.posix.sh.v1",
    executable: str = "/bin/sh",
    executable_revision: str = "fixture-shell-revision",
) -> ComputerResourceShellProfile:
    return ComputerResourceShellProfile(
        shell_profile_id=shell_profile_id,
        executable=executable,
        executable_revision=executable_revision,
        dialect_id="shell.posix.v1",
    )


def _declaration(
    *,
    provider_resource_id: str = "local.current_host",
    provider_principal_revision: str = "provider-current-user-revision",
    display_label: str = "Local macOS computer",
    shell_profiles: tuple[ComputerResourceShellProfile, ...] | None = None,
    limits: ComputerExecutionLimits | None = None,
) -> ComputerResourceDescriptorDeclaration:
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id=provider_resource_id,
        provider_principal_revision=provider_principal_revision,
        display_label=display_label,
        target_kind="local_current_host",
        platform_family="macos",
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        shell_profiles=(_shell_profile(),) if shell_profiles is None else shell_profiles,
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=_affordances(),
        limits=_limits() if limits is None else limits,
    )


def _descriptor(
    *,
    declaration: ComputerResourceDescriptorDeclaration | None = None,
    resource_reference: str = _RESOURCE_REFERENCE,
    provider_id: str = "provider.local.alpha",
    provider_plugin_id: str = "ai.branespace.computer.local",
    activated_manifest_digest: str = _MANIFEST_DIGEST,
) -> ComputerResourceDescriptor:
    return seal_computer_resource_descriptor(
        declaration=_declaration() if declaration is None else declaration,
        resource_reference=resource_reference,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=_ARTIFACT_REVISION,
        contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        runtime_sidecar_steward_plugin_id=(COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID),
        runtime_sidecar_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID),
        runtime_sidecar_contract_digest=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST),
        argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        host_platform_family="macos",
        host_platform_release="15.5",
        host_platform_build="24F74",
        host_architecture="arm64",
    )
