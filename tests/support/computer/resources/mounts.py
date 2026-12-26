from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from branespace.app.runtime.computer.host import ComputerHostFacts
from branespace.app.runtime.computer.recipe import (
    ComputerSupervisorLaunchRecipe,
)
from branespace.app.runtime.computer.supervisor import (
    ComputerProviderSupervisorOutcomeUnknownError,
    ComputerProviderSupervisorUnavailableError,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
    ComputerResourcePreparationIdentity,
    MountedComputerResourceCatalog,
    mount_computer_resources,
)
from branespace.app.services.extensions.runtime.facets.computer_facets import (
    ComputerProviderRuntimeFacet,
    ComputerResourceResolverReference,
)
from branespace.app.services.extensions.runtime.loading.dtos import ProviderContractSidecarResult
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeRegistry,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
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
    computer_resource_physical_lock_id,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

PLUGIN_ID = "ai.branespace.fixture.computer_mount_provider"
PROVIDER_ID = "ai.branespace.fixture.computer_mount_provider.local"
MANIFEST_DIGEST = "sha256:" + "a" * 64
ARTIFACT_REVISION = "sha256:" + "b" * 64
HOST_PRINCIPAL_REVISION = "sha256:" + "c" * 64

HOST_GENERATION_ONE = UUID("00000000-0000-4000-8000-000000000001")
HOST_GENERATION_TWO = UUID("00000000-0000-4000-8000-000000000002")
RESOURCE_REFERENCE_ONE = UUID("00000000-0000-4000-8000-000000000011")
RESOURCE_REFERENCE_TWO = UUID("00000000-0000-4000-8000-000000000012")


class _FakeSupervisorLease:
    def __init__(
        self,
        *,
        manager: _FakeSupervisorManager,
        proxy: _FakeSupervisorProxy,
        operation_id: str,
    ) -> None:
        self.manager = manager
        self.proxy = proxy
        self.operation_id = operation_id
        self.closed = False
        self.close_count = 0
        self.interrupt_close_once = False
        self.interrupt_invoke_once = False
        self.invocation_count = 0

    def invoke(
        self,
        *,
        request=None,
        deadline_monotonic_ns: int = 0,
        limits=None,
    ) -> object:
        del request, deadline_monotonic_ns, limits
        if self.interrupt_invoke_once:
            self.interrupt_invoke_once = False
            raise KeyboardInterrupt
        if self.closed or self.proxy.state != "frozen" or not self.proxy.alive:
            raise ComputerProviderSupervisorOutcomeUnknownError
        self.invocation_count += 1
        return object()

    def close(self) -> None:
        if self.interrupt_close_once:
            self.interrupt_close_once = False
            raise KeyboardInterrupt
        self.close_count += 1
        self.closed = True
        self.proxy.state = "closed"


class _FakeSupervisorProxy:
    def __init__(
        self,
        *,
        manager: _FakeSupervisorManager,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: object,
        binding: object,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> None:
        self.manager = manager
        self.recipe = recipe
        self.mounted_resource = mounted_resource
        self.binding = binding
        self.declaration = declaration
        self.alive = True
        self.state = "ready"

    def freeze_for_operation(self, operation_id: str) -> _FakeSupervisorLease:
        if self.state != "ready" or not self.alive:
            raise ComputerProviderSupervisorUnavailableError
        self.state = "frozen"
        lease = _FakeSupervisorLease(
            manager=self.manager,
            proxy=self,
            operation_id=operation_id,
        )
        self.manager.leases.append(lease)
        return lease

    def close(self) -> None:
        self.state = "closed"
        self.alive = False


class _FakeSupervisorManager:
    def __init__(self) -> None:
        self.close_count = 0
        self.fence_count = 0
        self.interrupt_fence_once = False
        self.launch_count = 0
        self.launch_unavailable = False
        self.interrupt_close_once = False
        self.interrupt_ready_recognition = False
        self.leases: list[_FakeSupervisorLease] = []
        self.proxies: list[_FakeSupervisorProxy] = []
        self.reject_ready_recognition_once = False
        self.restart_count = 0
        self.restart_unavailable = False

    def launch(
        self,
        *,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: object,
        binding: object,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> _FakeSupervisorProxy:
        self.launch_count += 1
        if self.launch_unavailable:
            raise ComputerProviderSupervisorUnavailableError
        proxy = _FakeSupervisorProxy(
            manager=self,
            recipe=recipe,
            mounted_resource=mounted_resource,
            binding=binding,
            declaration=declaration,
        )
        self.proxies.append(proxy)
        return proxy

    def restart_readiness(
        self,
        proxy: _FakeSupervisorProxy,
    ) -> _FakeSupervisorProxy:
        self.restart_count += 1
        if (
            proxy not in self.proxies
            or proxy.state != "ready"
            or self.launch_unavailable
            or self.restart_unavailable
        ):
            raise ComputerProviderSupervisorUnavailableError
        proxy.close()
        replacement = _FakeSupervisorProxy(
            manager=self,
            recipe=proxy.recipe,
            mounted_resource=proxy.mounted_resource,
            binding=proxy.binding,
            declaration=proxy.declaration,
        )
        self.proxies.append(replacement)
        return replacement

    def recognizes_exact_ready_proxy(
        self,
        proxy: object,
        *,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: object,
        binding: object,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> bool:
        if self.interrupt_ready_recognition:
            raise KeyboardInterrupt
        if self.reject_ready_recognition_once:
            self.reject_ready_recognition_once = False
            return False
        return (
            type(proxy) is _FakeSupervisorProxy
            and proxy in self.proxies
            and proxy.manager is self
            and proxy.recipe is recipe
            and proxy.mounted_resource is mounted_resource
            and proxy.binding is binding
            and proxy.declaration == declaration
            and proxy.state == "ready"
            and proxy.alive
        )

    def recognizes_exact_frozen_lease(
        self,
        lease: object,
        *,
        operation_id: str,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: object,
        binding: object,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> bool:
        return (
            type(lease) is _FakeSupervisorLease
            and lease in self.leases
            and not lease.closed
            and lease.operation_id == operation_id
            and lease.proxy.state == "frozen"
            and lease.proxy.recipe is recipe
            and lease.proxy.mounted_resource is mounted_resource
            and lease.proxy.binding is binding
            and lease.proxy.declaration == declaration
        )

    def close(self) -> None:
        if self.interrupt_close_once:
            self.interrupt_close_once = False
            raise KeyboardInterrupt
        self.close_count += 1
        self.fence_invocation_admission()

    def fence_invocation_admission(self) -> None:
        if self.interrupt_fence_once:
            self.interrupt_fence_once = False
            raise KeyboardInterrupt
        self.fence_count += 1
        for proxy in self.proxies:
            proxy.close()


def _mount(
    facets: tuple[ComputerProviderRuntimeFacet, ...],
) -> MountedComputerResourceCatalog:
    return mount_computer_resources(
        app_home=Path("/fixture/.branespace"),
        facets=facets,
        operation_scope_registry=PluginRuntimeOperationScopeRegistry(),
    )


def _facet(
    *,
    resolver,
    provider_id: str = PROVIDER_ID,
    with_handler: bool = False,
    windows_contract: bool = False,
) -> ComputerProviderRuntimeFacet:
    provider = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=PLUGIN_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class=RiskClass.CRITICAL,
    )
    sidecar = ProviderContractSidecarResult(
        provider_id=provider_id,
        provider_plugin_id=PLUGIN_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=ARTIFACT_REVISION,
        steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=(
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
            if windows_contract
            else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
        ),
        contract_digest=(
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
            if windows_contract
            else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
        ),
    )
    return ComputerProviderRuntimeFacet(
        provider=provider,
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=ARTIFACT_REVISION,
        contract_sidecar=sidecar,
        resource_resolver=ComputerResourceResolverReference(
            provider_id=provider_id,
            provider_plugin_id=PLUGIN_ID,
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            resolver=resolver,
        ),
        supervisor_launch_recipe=(
            ComputerSupervisorLaunchRecipe(
                provider_id=provider_id,
                provider_plugin_id=PLUGIN_ID,
                capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
                activated_manifest_digest=MANIFEST_DIGEST,
                runtime_artifact_revision=ARTIFACT_REVISION,
                runtime_artifact_paths=("runtime.py",),
                runtime_entrypoint="runtime:register",
                steward_plugin_id=sidecar.steward_plugin_id,
                contract_id=sidecar.contract_id,
                contract_digest=sidecar.contract_digest,
            )
            if with_handler
            else None
        ),
    )


def _valid_resolver() -> ComputerResourceDescriptorDeclaration:
    return _declaration()


def _declaration(
    *,
    provider_resource_id: str = "private.local_resource",
    provider_principal_revision: str = "private-provider-principal-revision",
    display_label: str = "Local macOS computer",
    platform_family: str = "macos",
    declaration_type: type[ComputerResourceDescriptorDeclaration] = (
        ComputerResourceDescriptorDeclaration
    ),
) -> ComputerResourceDescriptorDeclaration:
    return declaration_type(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id=provider_resource_id,
        provider_principal_revision=provider_principal_revision,
        display_label=display_label,
        target_kind="local_current_host",
        platform_family=platform_family,
        platform_release="15.5" if platform_family == "macos" else "6.12",
        platform_build="24F74" if platform_family == "macos" else "fixture-linux",
        architecture="arm64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="shell.posix.sh.v1",
                executable="/bin/sh",
                executable_revision="fixture-shell-revision",
                dialect_id="shell.posix.v1",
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
        limits=ComputerExecutionLimits(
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
        ),
    )


def _host_facts(
    *,
    host_principal_revision: str = HOST_PRINCIPAL_REVISION,
    platform_family: str = "macos",
) -> ComputerHostFacts:
    return ComputerHostFacts(
        platform_family=platform_family,
        platform_release="15.5" if platform_family == "macos" else "6.12",
        platform_build="24F74" if platform_family == "macos" else "fixture-linux",
        architecture="arm64",
        host_principal_revision=host_principal_revision,
    )


def _patched_host_facts():
    return patch(
        "branespace.app.services.extensions.runtime.computer.computer_mount_state."
        "resolve_local_computer_host_facts",
        return_value=_host_facts(),
    )


@contextmanager
def _patched_supervisor(
    manager: _FakeSupervisorManager | None = None,
    *,
    host_facts=None,
) -> Iterator[_FakeSupervisorManager]:
    selected = _FakeSupervisorManager() if manager is None else manager
    facts_patch = (
        _patched_host_facts()
        if host_facts is None
        else patch(
            "branespace.app.services.extensions.runtime.computer.computer_mount_state."
            "resolve_local_computer_host_facts",
            side_effect=host_facts if callable(host_facts) else (lambda: host_facts),
        )
    )
    with (
        patch(
            "branespace.app.services.extensions.runtime.computer.computer_mount_state."
            "ComputerProviderSupervisorManager",
            return_value=selected,
        ),
        facts_patch,
    ):
        yield selected


def _prepare(catalog: MountedComputerResourceCatalog, record):
    return catalog.prepare_resource(
        resource_reference=record.descriptor.resource_reference,
        identity=_identity(catalog, record.descriptor.resource_reference),
        durable_quarantined_physical_resource_lock_ids=(),
    )


def _challenge(catalog: MountedComputerResourceCatalog, record):
    return catalog.prepare_resource_for_challenge(
        resource_reference=record.descriptor.resource_reference,
        durable_quarantined_physical_resource_lock_ids=(),
    )


def _freeze_resource(
    catalog: MountedComputerResourceCatalog,
    *,
    preparation,
    operation_id: str,
) -> ComputerResourceOperationHandoff:
    handoff = ComputerResourceOperationHandoff()
    catalog.freeze_prepared_resource(
        preparation=preparation,
        operation_id=operation_id,
        durable_quarantined_physical_resource_lock_ids=(),
        handoff=handoff,
    )
    return handoff


def _inspect(
    catalog: MountedComputerResourceCatalog,
    *,
    durable_quarantine_ids: tuple[str, ...] = (),
):
    return catalog.inspection_records(
        durable_quarantined_physical_resource_lock_ids=durable_quarantine_ids
    )


def _identity(
    catalog: MountedComputerResourceCatalog,
    resource_reference: str,
) -> ComputerResourcePreparationIdentity:
    resource = catalog._resources_by_reference[resource_reference]
    return ComputerResourcePreparationIdentity(
        host_generation_id=catalog.host_generation_id,
        resource_reference=resource_reference,
        physical_resource_lock_id=resource.binding.physical_resource_lock_id,
        binding_digest=resource.binding.binding_digest,
        policy_digest=resource.policy.digest,
        limits_digest=resource.mounted_resource.descriptor.limits.digest,
    )


def _synthetic_identity(
    catalog: MountedComputerResourceCatalog,
    *,
    resource_reference: str = str(RESOURCE_REFERENCE_ONE),
) -> ComputerResourcePreparationIdentity:
    return ComputerResourcePreparationIdentity(
        host_generation_id=catalog.host_generation_id,
        resource_reference=resource_reference,
        physical_resource_lock_id=computer_resource_physical_lock_id(),
        binding_digest="sha256:" + "1" * 64,
        policy_digest="sha256:" + "2" * 64,
        limits_digest="sha256:" + "3" * 64,
    )


def _provider_id(suffix: str) -> str:
    return f"{PROVIDER_ID}.{suffix}"


def _loading_result(facet: ComputerProviderRuntimeFacet) -> PluginRuntimeLoadingResult:
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(ActivePluginDescriptor(PLUGIN_ID),),
        providers=(facet.provider,),
    )
    registry.seal()
    return PluginRuntimeLoadingResult(
        plugin_results=(),
        active_capabilities=registry,
        computer_provider_runtime_facets=(facet,),
    )


def _payload_evidence(value: object) -> tuple[set[str], set[object]]:
    keys: set[str] = set()
    scalar_values: set[object] = set()

    def visit(item: object) -> None:
        if isinstance(item, Mapping):
            for key, child in item.items():
                if isinstance(key, str):
                    keys.add(key)
                visit(child)
            return
        if isinstance(item, tuple | list):
            for child in item:
                visit(child)
            return
        if isinstance(item, str | int | bool) or item is None:
            scalar_values.add(item)

    visit(value)
    return keys, scalar_values
