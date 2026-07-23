from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from threading import RLock
from typing import Any, NoReturn, final
from uuid import RFC_4122, UUID, uuid4

from branespace.app.runtime.computer_host import (
    ComputerHostFacts,
    ComputerHostFactsUnavailable,
    resolve_local_macos_computer_host_facts,
)
from branespace.kernel.domain.computer_resource_bindings import (
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
    ComputerExecutionBinding,
    ComputerExecutionDirectPolicy,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceInspectionRecord,
    ComputerResourceMountedSeal,
    inspect_computer_resource,
    seal_computer_execution_binding,
    seal_computer_execution_direct_policy,
    seal_mounted_computer_resource,
)

from .computer_facets import ComputerProviderRuntimeFacet
from .scopes import PluginRuntimeOperationScopeRegistry

MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON = "mounted computer resources unavailable."
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class MountedComputerResourcesUnavailable(RuntimeError):
    """Raised with a fixed diagnostic when mounted computer admission is unavailable."""


@dataclass(frozen=True, slots=True, repr=False)
class _MountedComputerResource:
    facet: ComputerProviderRuntimeFacet
    mounted_resource: ComputerResourceMountedSeal
    policy: ComputerExecutionDirectPolicy
    binding: ComputerExecutionBinding
    handler_present: bool

    def __repr__(self) -> str:
        return "<private mounted computer resource>"


@final
class MountedComputerResourceCatalog:
    """Own safe descriptors and private bindings for one mounted host generation."""

    __slots__ = (
        "_facets",
        "_host_generation_id",
        "_initialized",
        "_lock",
        "_operation_scope_registry",
        "_resources_by_reference",
        "_stopped",
    )

    def __init__(
        self,
        *,
        facets: Iterable[ComputerProviderRuntimeFacet],
        operation_scope_registry: PluginRuntimeOperationScopeRegistry,
    ) -> None:
        facet_items = _validated_facet_snapshot(facets)
        if type(operation_scope_registry) is not PluginRuntimeOperationScopeRegistry:
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
        self._facets = facet_items
        self._operation_scope_registry = operation_scope_registry
        self._host_generation_id = str(uuid4())
        self._initialized = False
        self._lock = RLock()
        self._resources_by_reference: dict[str, _MountedComputerResource] = {}
        self._stopped = False

    @property
    def host_generation_id(self) -> str:
        return self._host_generation_id

    def inspection_records(
        self,
        *,
        quarantined_physical_resource_lock_ids: Iterable[str] = (),
    ) -> tuple[ComputerResourceInspectionRecord, ...]:
        quarantine_ids = _quarantine_snapshot(quarantined_physical_resource_lock_ids)
        return self._run_in_operation_scope(
            lambda: self._inspection_records(quarantine_ids=quarantine_ids)
        )

    def prepare_resource(
        self,
        *,
        resource_reference: str,
        quarantined_physical_resource_lock_ids: Iterable[str] = (),
    ) -> NoReturn:
        """Fail closed until the typed Section-13 supervisor/proxy gate exists."""

        _resource_reference(resource_reference)
        _quarantine_snapshot(quarantined_physical_resource_lock_ids)

        def unavailable() -> NoReturn:
            with self._lock:
                self._ensure_running_locked()
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )

        return self._run_in_operation_scope(unavailable)

    def stop(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            self._resources_by_reference.clear()
            self._facets = ()

    def __repr__(self) -> str:
        return "<mounted computer resource catalog>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("mounted computer resource catalogs are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("mounted computer resource catalogs are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("mounted computer resource catalogs are process-local.")

    def _run_in_operation_scope(self, work: Callable[[], Any]) -> Any:
        scope = self._operation_scope_registry.open_scope()
        try:
            return scope._run_while_active(work)
        finally:
            scope.revoke()

    def _inspection_records(
        self,
        *,
        quarantine_ids: frozenset[str],
    ) -> tuple[ComputerResourceInspectionRecord, ...]:
        with self._lock:
            self._ensure_running_locked()
            self._ensure_initialized_locked()
            records = (
                inspect_computer_resource(
                    resource.mounted_resource.descriptor,
                    resource_quarantined=(
                        resource.binding.physical_resource_lock_id in quarantine_ids
                    ),
                    handler_present=resource.handler_present,
                    supervisor_available=False,
                )
                for resource in self._resources_by_reference.values()
            )
            return tuple(
                sorted(
                    records,
                    key=lambda record: record.descriptor.resource_reference,
                )
            )

    def _ensure_running_locked(self) -> None:
        if self._stopped:
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)

    def _ensure_initialized_locked(self) -> None:
        if self._initialized:
            return
        self._resources_by_reference = _materialize_initial_resources(
            host_generation_id=self._host_generation_id,
            facets=self._facets,
        )
        self._initialized = True


def mount_computer_resources(
    *,
    facets: Iterable[ComputerProviderRuntimeFacet],
    operation_scope_registry: PluginRuntimeOperationScopeRegistry,
) -> MountedComputerResourceCatalog:
    return MountedComputerResourceCatalog(
        facets=facets,
        operation_scope_registry=operation_scope_registry,
    )


def _validated_facet_snapshot(
    facets: Iterable[ComputerProviderRuntimeFacet],
) -> tuple[ComputerProviderRuntimeFacet, ...]:
    if isinstance(facets, str | bytes):
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    try:
        items = tuple(facets)
    except Exception:
        raise MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        ) from None
    if len(items) > COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS:
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    if any(type(facet) is not ComputerProviderRuntimeFacet for facet in items):
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    try:
        provider_ids = tuple(facet.provider_id for facet in items)
    except Exception:
        raise MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        ) from None
    if len(provider_ids) != len(set(provider_ids)):
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    return tuple(sorted(items, key=lambda facet: facet.provider_id))


def _materialize_initial_resources(
    *,
    host_generation_id: str,
    facets: tuple[ComputerProviderRuntimeFacet, ...],
) -> dict[str, _MountedComputerResource]:
    if not facets:
        return {}
    try:
        initial_host_facts = resolve_local_macos_computer_host_facts()
    except ComputerHostFactsUnavailable:
        return {}
    if type(initial_host_facts) is not ComputerHostFacts:
        return {}

    resources: dict[str, _MountedComputerResource] = {}
    for facet in facets:
        try:
            declaration = facet.resource_resolver.resolve()
            if type(declaration) is not ComputerResourceDescriptorDeclaration:
                continue
            resource_reference = str(uuid4())
            if resource_reference in resources:
                continue
            mounted_resource = _seal_resource(
                host_generation_id=host_generation_id,
                resource_reference=resource_reference,
                facet=facet,
                declaration=declaration,
                host_facts=initial_host_facts,
            )
            policy = seal_computer_execution_direct_policy(
                limits=mounted_resource.descriptor.limits
            )
            binding = seal_computer_execution_binding(
                mounted_resource=mounted_resource,
                policy=policy,
                host_principal_revision=initial_host_facts.host_principal_revision,
            )
            resources[resource_reference] = _MountedComputerResource(
                facet=facet,
                mounted_resource=mounted_resource,
                policy=policy,
                binding=binding,
                handler_present=facet.handler_registered,
            )
        except Exception:
            continue

    try:
        final_host_facts = resolve_local_macos_computer_host_facts()
    except ComputerHostFactsUnavailable:
        return {}
    if type(final_host_facts) is not ComputerHostFacts or _host_facts_tuple(
        final_host_facts
    ) != _host_facts_tuple(initial_host_facts):
        return {}
    return resources


def _seal_resource(
    *,
    host_generation_id: str,
    resource_reference: str,
    facet: ComputerProviderRuntimeFacet,
    declaration: ComputerResourceDescriptorDeclaration,
    host_facts: ComputerHostFacts,
) -> ComputerResourceMountedSeal:
    sidecar = facet.contract_sidecar
    return seal_mounted_computer_resource(
        host_generation_id=host_generation_id,
        declaration=declaration,
        resource_reference=resource_reference,
        provider_id=facet.provider_id,
        provider_plugin_id=facet.provider_plugin_id,
        capability_name=facet.capability_name,
        risk_class=facet.provider.risk_class.value,
        activated_manifest_digest=facet.activated_manifest_digest,
        runtime_artifact_revision=facet.runtime_artifact_revision,
        contract_steward_plugin_id=sidecar.steward_plugin_id,
        contract_id=sidecar.contract_id,
        contract_digest=sidecar.contract_digest,
        runtime_sidecar_steward_plugin_id=sidecar.steward_plugin_id,
        runtime_sidecar_contract_id=sidecar.contract_id,
        runtime_sidecar_contract_digest=sidecar.contract_digest,
        argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        host_platform_family=host_facts.platform_family,
        host_platform_release=host_facts.platform_release,
        host_platform_build=host_facts.platform_build,
        host_architecture=host_facts.architecture,
    )


def _host_facts_tuple(facts: ComputerHostFacts) -> tuple[str, str, str, str, str]:
    return (
        facts.platform_family,
        facts.platform_release,
        facts.platform_build,
        facts.architecture,
        facts.host_principal_revision,
    )


def _resource_reference(value: object) -> str:
    if type(value) is not str:
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    try:
        parsed = UUID(value)
    except ValueError, AttributeError:
        raise MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        ) from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    return value


def _quarantine_snapshot(values: Iterable[str]) -> frozenset[str]:
    if isinstance(values, str | bytes):
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    try:
        snapshot = tuple(values)
    except Exception:
        raise MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        ) from None
    if any(
        type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None
        for value in snapshot
    ):
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    return frozenset(snapshot)
