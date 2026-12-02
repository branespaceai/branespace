from __future__ import annotations

from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    seal_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    seal_computer_execution_direct_policy,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceMountedSeal,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_mounted_computer_resource,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    derive_computer_selection_id,
)
from tests.support.computer.resources.descriptors import (
    _ARTIFACT_REVISION,
    _MANIFEST_DIGEST,
    _RESOURCE_REFERENCE,
    _affordances,
    _declaration,
    _limits,
    _shell_profile,
)

_OTHER_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000006"
_HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000002"


def _request(
    *,
    arguments: list[str] | None = None,
    windows: bool = False,
) -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
            "executable": "C:\\tools\\echo.exe" if windows else "/bin/echo",
            "arguments": ["hello"] if arguments is None else arguments,
            "cwd": "C:\\work" if windows else "/tmp",
        },
        contract_id=(
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
            if windows
            else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
        ),
    )


def _windows_declaration() -> ComputerResourceDescriptorDeclaration:
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.current_host",
        provider_principal_revision="provider-windows-user-revision",
        display_label="Local Windows computer",
        target_kind="local_current_host",
        platform_family="windows",
        platform_release="11",
        platform_build="26100",
        architecture="amd64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="shell.windows.cmd.v1",
                executable="C:\\Windows\\System32\\cmd.exe",
                executable_revision="fixture-windows-shell-revision",
                dialect_id="shell.windows.cmd.v1",
            ),
        ),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=_affordances(),
        limits=_limits(
            command_line_limit=32_767,
            command_line_unit="utf16_code_units",
        ),
    )


def _linux_declaration(
    *,
    shell_profile: ComputerResourceShellProfile | None = None,
    limits: ComputerExecutionLimits | None = None,
) -> ComputerResourceDescriptorDeclaration:
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.current_host",
        provider_principal_revision="provider-linux-user-revision",
        display_label="Local Linux computer",
        target_kind="local_current_host",
        platform_family="linux",
        platform_release="6.12",
        platform_build="",
        architecture="x86_64",
        shell_profiles=(_shell_profile(),) if shell_profile is None else (shell_profile,),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=_affordances(),
        limits=_limits() if limits is None else limits,
    )


def _mounted_resource(
    *,
    declaration: ComputerResourceDescriptorDeclaration | None = None,
    host_generation_id: str = _HOST_GENERATION_ID,
    resource_reference: str = _RESOURCE_REFERENCE,
    provider_id: str = "provider.local.alpha",
    provider_plugin_id: str = "ai.branespace.computer.local",
    activated_manifest_digest: str = _MANIFEST_DIGEST,
    runtime_artifact_revision: str = _ARTIFACT_REVISION,
) -> ComputerResourceMountedSeal:
    return seal_mounted_computer_resource(
        host_generation_id=host_generation_id,
        declaration=_declaration() if declaration is None else declaration,
        resource_reference=resource_reference,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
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


def _binding(
    *,
    mounted_resource: ComputerResourceMountedSeal | None = None,
    declaration: ComputerResourceDescriptorDeclaration | None = None,
    provider_id: str = "provider.local.alpha",
    provider_plugin_id: str = "ai.branespace.computer.local",
    host_principal_revision: str = "host-user-501",
) -> ComputerExecutionBinding:
    exact_declaration = _declaration() if declaration is None else declaration
    exact_mounted_resource = (
        _mounted_resource(
            declaration=exact_declaration,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
        )
        if mounted_resource is None
        else mounted_resource
    )
    return seal_computer_execution_binding(
        mounted_resource=exact_mounted_resource,
        policy=seal_computer_execution_direct_policy(
            limits=exact_mounted_resource.descriptor.limits
        ),
        host_principal_revision=host_principal_revision,
    )


def observed_posix_resource(*, resource_reference, durable_quarantined_physical_resource_lock_ids):
    if durable_quarantined_physical_resource_lock_ids:
        raise AssertionError("unexpected resource quarantine")
    mounted = _mounted_resource(resource_reference=resource_reference)
    binding = _binding(mounted_resource=mounted)
    selection_id = derive_computer_selection_id(
        provider_id=binding.provider_id,
        provider_plugin_id=binding.provider_plugin_id,
        provider_resource_id=binding.provider_resource_id,
    )
    return selection_id, mounted.descriptor, binding
