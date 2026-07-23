from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from threading import RLock
from typing import Any, NoReturn, final
from uuid import RFC_4122, UUID, uuid4

from branespace.app.runtime.computer_host import (
    ComputerHostFacts,
    ComputerHostFactsUnavailable,
    resolve_local_macos_computer_host_facts,
)
from branespace.app.runtime.computer_supervisor import (
    ComputerProviderSupervisorLease,
    ComputerProviderSupervisorManager,
    ComputerProviderSupervisorProxy,
    ComputerProviderSupervisorUnavailableError,
)
from branespace.kernel.domain.computer_resource_bindings import (
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
    ComputerExecutionBinding,
    ComputerExecutionDirectPolicy,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceInspectionRecord,
    ComputerResourceMountedSeal,
    computer_resource_physical_lock_id,
    inspect_computer_resource,
    parse_computer_resource_descriptor_declaration,
    revalidate_computer_execution_binding_against_mounted_resource,
    revalidate_computer_execution_direct_policy,
    revalidate_mounted_computer_resource,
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


class MountedComputerResourceIdentityDriftCode(StrEnum):
    GENERATION_CHANGED = "generation_changed"
    BINDING_CHANGED = "binding_changed"
    POLICY_CHANGED = "policy_changed"
    LIMITS_CHANGED = "limits_changed"


@final
class MountedComputerResourceIdentityDrift(MountedComputerResourcesUnavailable):
    """Fixed, bounded identity-drift classification for challenge invalidation."""

    __slots__ = ("_code",)

    def __init__(self, code: MountedComputerResourceIdentityDriftCode) -> None:
        if type(code) is not MountedComputerResourceIdentityDriftCode:
            raise TypeError("computer resource identity drift code is invalid.")
        super().__init__(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
        object.__setattr__(self, "_code", code)

    @property
    def code(self) -> MountedComputerResourceIdentityDriftCode:
        return self._code

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer resource identity drift is immutable.")

    def __repr__(self) -> str:
        return "<mounted computer resource identity drift>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class ComputerResourcePreparationIdentity:
    """Closed durable identity expectation supplied by the execution service."""

    host_generation_id: str
    resource_reference: str
    physical_resource_lock_id: str
    binding_digest: str
    policy_digest: str
    limits_digest: str

    def __post_init__(self) -> None:
        _canonical_uuid(self.host_generation_id)
        _canonical_uuid(self.resource_reference)
        for value in (
            self.physical_resource_lock_id,
            self.binding_digest,
            self.policy_digest,
            self.limits_digest,
        ):
            if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
                raise ValueError("computer resource preparation identity is invalid.")

    def __repr__(self) -> str:
        return "<computer resource preparation identity redacted>"


@dataclass(slots=True, repr=False, eq=False)
class _MountedComputerResource:
    facet: ComputerProviderRuntimeFacet
    initial_declaration: ComputerResourceDescriptorDeclaration
    mounted_resource: ComputerResourceMountedSeal
    policy: ComputerExecutionDirectPolicy
    binding: ComputerExecutionBinding
    ready_proxy: ComputerProviderSupervisorProxy | None
    contribution_invalidated: bool
    identity_invalidated: bool

    def __repr__(self) -> str:
        return "<private mounted computer resource>"


@final
class _OperationPublicationMarker:
    __slots__ = ("crossed",)

    def __init__(self) -> None:
        self.crossed = False

    def mark_crossed(self) -> None:
        self.crossed = True


@final
class PreparedComputerResource:
    """Redacted process-local proof of one freshly revalidated ready resource."""

    __slots__ = (
        "_binding",
        "_catalog_token",
        "_declaration",
        "_identity",
        "_mounted_resource",
        "_policy",
        "_proxy",
        "_resource",
        "_state",
    )

    def __init__(self) -> None:
        raise TypeError("prepared computer resources must be host-created.")

    @property
    def mounted_resource(self) -> ComputerResourceMountedSeal:
        return self._mounted_resource

    @property
    def declaration(self) -> ComputerResourceDescriptorDeclaration:
        return self._declaration

    @property
    def policy(self) -> ComputerExecutionDirectPolicy:
        return self._policy

    @property
    def binding(self) -> ComputerExecutionBinding:
        return self._binding

    @property
    def resource_reference(self) -> str:
        return self._binding.resource_reference

    @property
    def physical_resource_lock_id(self) -> str:
        return self._binding.physical_resource_lock_id

    def __repr__(self) -> str:
        return "<prepared computer resource redacted>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("prepared computer resources are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("prepared computer resources are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("prepared computer resources are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("prepared computer resources are process-local.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("prepared computer resources are process-local.")


@final
class MountedComputerResourceCatalog:
    """Own safe descriptors, private bindings, and one supervisor manager."""

    __slots__ = (
        "_catalog_token",
        "_facets",
        "_host_generation_id",
        "_host_identity_invalidated",
        "_initialized",
        "_lock",
        "_operation_scope_registry",
        "_preparations",
        "_process_local_quarantine_ids",
        "_resources_by_reference",
        "_stopped",
        "_supervisor_manager",
        "_supervisor_tainted",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        facets: Iterable[ComputerProviderRuntimeFacet],
        operation_scope_registry: PluginRuntimeOperationScopeRegistry,
    ) -> None:
        facet_items = _validated_facet_snapshot(facets)
        if type(operation_scope_registry) is not PluginRuntimeOperationScopeRegistry:
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
        host_generation_id = str(uuid4())
        try:
            supervisor_manager = ComputerProviderSupervisorManager(app_home=app_home)
        except Exception:
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        self._catalog_token = object()
        self._facets = facet_items
        self._host_generation_id = host_generation_id
        self._host_identity_invalidated = False
        self._initialized = False
        self._lock = RLock()
        self._operation_scope_registry = operation_scope_registry
        self._preparations: dict[int, PreparedComputerResource] = {}
        self._process_local_quarantine_ids: set[str] = set()
        self._resources_by_reference: dict[str, _MountedComputerResource] = {}
        self._stopped = False
        self._supervisor_manager = supervisor_manager
        self._supervisor_tainted = False

    @property
    def host_generation_id(self) -> str:
        return self._host_generation_id

    def inspection_records(
        self,
        *,
        durable_quarantined_physical_resource_lock_ids: Iterable[str],
    ) -> tuple[ComputerResourceInspectionRecord, ...]:
        durable_quarantine_ids = _quarantine_snapshot(
            durable_quarantined_physical_resource_lock_ids
        )
        return self._run_in_operation_scope(
            lambda: self._inspection_records(durable_quarantine_ids=durable_quarantine_ids)
        )

    def prepare_resource(
        self,
        *,
        resource_reference: str,
        identity: ComputerResourcePreparationIdentity,
        durable_quarantined_physical_resource_lock_ids: Iterable[str],
    ) -> PreparedComputerResource:
        exact_resource_reference = _resource_reference(resource_reference)
        exact_identity = _preparation_identity(identity)
        durable_quarantine_ids = _quarantine_snapshot(
            durable_quarantined_physical_resource_lock_ids
        )
        return self._run_in_operation_scope(
            lambda: self._prepare_resource(
                resource_reference=exact_resource_reference,
                identity=exact_identity,
                durable_quarantine_ids=durable_quarantine_ids,
            )
        )

    def freeze_prepared_resource(
        self,
        *,
        preparation: PreparedComputerResource,
        operation_id: str,
        durable_quarantined_physical_resource_lock_ids: Iterable[str],
    ) -> ComputerProviderSupervisorLease:
        exact_operation_id = _resource_reference(operation_id)
        durable_quarantine_ids = _quarantine_snapshot(
            durable_quarantined_physical_resource_lock_ids
        )
        publication = _OperationPublicationMarker()
        try:
            return self._run_in_operation_scope(
                lambda: self._freeze_prepared_resource(
                    preparation=preparation,
                    operation_id=exact_operation_id,
                    durable_quarantine_ids=durable_quarantine_ids,
                    publication=publication,
                ),
                publication=publication,
            )
        except BaseException:
            if publication.crossed:
                self._fence_supervisor_after_publication_failure()
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None
            raise

    def retain_process_local_quarantine(
        self,
        preparation: PreparedComputerResource,
    ) -> None:
        try:
            if (
                type(preparation) is not PreparedComputerResource
                or object.__getattribute__(preparation, "_catalog_token") is not self._catalog_token
            ):
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            physical_resource_lock_id = preparation.physical_resource_lock_id
            if _SHA256_DIGEST_PATTERN.fullmatch(physical_resource_lock_id) is None:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
        except MountedComputerResourcesUnavailable:
            raise
        except Exception:
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        try:
            with self._lock:
                self._process_local_quarantine_ids.add(physical_resource_lock_id)
                self._supervisor_tainted = True
                self._invalidate_all_preparations_locked()
        finally:
            try:
                self._supervisor_manager.close()
            except BaseException:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None

    def stop(self) -> None:
        try:
            with self._lock:
                self._stopped = True
                try:
                    self._invalidate_all_preparations_locked()
                finally:
                    self._preparations.clear()
                    self._resources_by_reference.clear()
                    self._facets = ()
        finally:
            self._supervisor_manager.close()

    def __repr__(self) -> str:
        return "<mounted computer resource catalog>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("mounted computer resource catalogs are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("mounted computer resource catalogs are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("mounted computer resource catalogs are process-local.")

    def _run_in_operation_scope(
        self,
        work: Callable[[], Any],
        *,
        publication: _OperationPublicationMarker | None = None,
    ) -> Any:
        scope = self._operation_scope_registry.open_scope()
        no_result = object()
        result: Any = no_result

        def tracked_work() -> Any:
            nonlocal result
            result = work()
            return result

        try:
            returned = scope._run_while_active(tracked_work)
            if result is no_result or returned is not result:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
        except BaseException:
            crossed_publication = result is not no_result or (
                publication is not None and publication.crossed
            )
            if crossed_publication:
                self._fence_supervisor_after_publication_failure()
            try:
                try:
                    scope.revoke()
                finally:
                    self._close_tainted_supervisor()
            except BaseException:
                pass
            if crossed_publication:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None
            raise
        try:
            scope.revoke()
            self._close_tainted_supervisor()
        except BaseException:
            self._fence_supervisor_after_publication_failure()
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        return result

    def _fence_supervisor_after_publication_failure(self) -> None:
        try:
            try:
                with self._lock:
                    self._supervisor_tainted = True
                    try:
                        self._invalidate_all_preparations_locked()
                    finally:
                        self._preparations.clear()
            except BaseException:
                pass
        finally:
            with suppress(BaseException):
                self._supervisor_manager.close()

    def _close_tainted_supervisor(self) -> None:
        with self._lock:
            should_close = self._supervisor_tainted or self._host_identity_invalidated
        if should_close:
            try:
                self._supervisor_manager.close()
            except BaseException:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None

    def _inspection_records(
        self,
        *,
        durable_quarantine_ids: frozenset[str],
    ) -> tuple[ComputerResourceInspectionRecord, ...]:
        with self._lock:
            self._ensure_running_locked()
            self._ensure_initialized_locked()
            quarantine_ids = self._effective_quarantine_locked(durable_quarantine_ids)
            records = (
                inspect_computer_resource(
                    resource.mounted_resource.descriptor,
                    resource_quarantined=(
                        resource.binding.physical_resource_lock_id in quarantine_ids
                    ),
                    handler_present=resource.facet.handler_registered,
                    supervisor_available=(
                        not self._supervisor_tainted
                        and not self._host_identity_invalidated
                        and not resource.contribution_invalidated
                        and not resource.identity_invalidated
                        and self._observe_ready_proxy_for_inspection_locked(resource)
                    ),
                )
                for resource in self._resources_by_reference.values()
            )
            return tuple(
                sorted(
                    records,
                    key=lambda record: record.descriptor.resource_reference,
                )
            )

    def _prepare_resource(
        self,
        *,
        resource_reference: str,
        identity: ComputerResourcePreparationIdentity,
        durable_quarantine_ids: frozenset[str],
    ) -> PreparedComputerResource:
        with self._lock:
            self._ensure_running_locked()
            if (
                identity.host_generation_id != self._host_generation_id
                or identity.resource_reference != resource_reference
            ):
                _raise_identity_drift(MountedComputerResourceIdentityDriftCode.GENERATION_CHANGED)
            quarantine_ids = self._effective_quarantine_locked(durable_quarantine_ids)
            if quarantine_ids:
                self._raise_if_local_host_quarantined_locked(quarantine_ids)
            self._ensure_initialized_locked()
            resource = self._resources_by_reference.get(resource_reference)
            if resource is None:
                _raise_identity_drift(MountedComputerResourceIdentityDriftCode.GENERATION_CHANGED)
            self._raise_if_preparation_identity_drift_locked(
                resource=resource,
                resource_reference=resource_reference,
                identity=identity,
            )
            if self._host_identity_invalidated:
                _raise_identity_drift(MountedComputerResourceIdentityDriftCode.BINDING_CHANGED)
            if self._supervisor_tainted:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            if resource.binding.physical_resource_lock_id in quarantine_ids:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            if resource.contribution_invalidated:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            if resource.identity_invalidated:
                _raise_identity_drift(MountedComputerResourceIdentityDriftCode.BINDING_CHANGED)
            recipe = resource.facet.supervisor_launch_recipe
            if recipe is None:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            declaration = self._freshly_revalidate_resource_locked(resource)
            proxy = self._obtain_ready_proxy_locked(
                resource=resource,
                declaration=declaration,
            )
            preparation = _new_prepared_computer_resource(
                catalog_token=self._catalog_token,
                resource=resource,
                declaration=declaration,
                identity=identity,
                proxy=proxy,
            )
            self._replace_preparation_locked(preparation)
            return preparation

    def _raise_if_preparation_identity_drift_locked(
        self,
        *,
        resource: _MountedComputerResource,
        resource_reference: str,
        identity: ComputerResourcePreparationIdentity,
    ) -> None:
        if (
            identity.host_generation_id != self._host_generation_id
            or identity.resource_reference != resource_reference
            or resource.binding.host_generation_id != self._host_generation_id
            or resource.binding.resource_reference != resource_reference
        ):
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.GENERATION_CHANGED)
        if (
            identity.binding_digest != resource.binding.binding_digest
            or identity.physical_resource_lock_id != resource.binding.physical_resource_lock_id
        ):
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.BINDING_CHANGED)
        try:
            policy_digest = resource.policy.digest
        except BaseException:
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.POLICY_CHANGED)
        if identity.policy_digest != policy_digest:
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.POLICY_CHANGED)
        try:
            limits_digest = resource.mounted_resource.descriptor.limits.digest
        except BaseException:
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.LIMITS_CHANGED)
        if identity.limits_digest != limits_digest:
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.LIMITS_CHANGED)

    def _freeze_prepared_resource(
        self,
        *,
        preparation: PreparedComputerResource,
        operation_id: str,
        durable_quarantine_ids: frozenset[str],
        publication: _OperationPublicationMarker,
    ) -> ComputerProviderSupervisorLease:
        with self._lock:
            self._ensure_running_locked()
            resource = self._require_live_preparation_locked(preparation)
            identity = object.__getattribute__(preparation, "_identity")
            self._raise_if_preparation_identity_drift_locked(
                resource=resource,
                resource_reference=preparation.resource_reference,
                identity=identity,
            )
            if self._host_identity_invalidated or resource.identity_invalidated:
                self._invalidate_preparations_for_resource_locked(resource)
                _raise_identity_drift(MountedComputerResourceIdentityDriftCode.BINDING_CHANGED)
            if self._supervisor_tainted or resource.contribution_invalidated:
                self._invalidate_preparations_for_resource_locked(resource)
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            quarantine_ids = self._effective_quarantine_locked(durable_quarantine_ids)
            if resource.binding.physical_resource_lock_id in quarantine_ids:
                self._invalidate_preparations_for_resource_locked(resource)
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            proxy = object.__getattribute__(preparation, "_proxy")
            declaration = object.__getattribute__(preparation, "_declaration")
            recipe = resource.facet.supervisor_launch_recipe
            if recipe is None or resource.ready_proxy is not proxy:
                self._invalidate_preparations_for_resource_locked(resource)
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            try:
                proxy_recognized = self._supervisor_manager.recognizes_exact_ready_proxy(
                    proxy,
                    recipe=recipe,
                    mounted_resource=resource.mounted_resource,
                    binding=resource.binding,
                    declaration=declaration,
                )
            except BaseException:
                self._supervisor_tainted = True
                self._invalidate_preparations_for_resource_locked(resource)
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None
            if not proxy_recognized:
                self._invalidate_preparations_for_resource_locked(resource)
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            try:
                lease = proxy.freeze_for_operation(operation_id)
                publication.mark_crossed()
            except Exception:
                self._invalidate_preparations_for_resource_locked(resource)
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None
            except BaseException:
                self._supervisor_tainted = True
                self._invalidate_preparations_for_resource_locked(resource)
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None
            try:
                resource.ready_proxy = None
                self._invalidate_preparations_for_resource_locked(
                    resource,
                    consumed=preparation,
                )
                recognized = self._supervisor_manager.recognizes_exact_frozen_lease(
                    lease,
                    operation_id=operation_id,
                    recipe=recipe,
                    mounted_resource=resource.mounted_resource,
                    binding=resource.binding,
                    declaration=declaration,
                )
                if not recognized:
                    self._supervisor_tainted = True
                    lease.close()
                    raise MountedComputerResourcesUnavailable(
                        MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                    )
            except MountedComputerResourcesUnavailable:
                raise
            except Exception:
                self._supervisor_tainted = True
                with suppress(Exception):
                    lease.close()
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None
            except BaseException:
                resource.ready_proxy = None
                self._supervisor_tainted = True
                self._invalidate_preparations_for_resource_locked(resource)
                with suppress(BaseException):
                    lease.close()
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None
            return lease

    def _freshly_revalidate_resource_locked(
        self,
        resource: _MountedComputerResource,
    ) -> ComputerResourceDescriptorDeclaration:
        try:
            before_host_facts = resolve_local_macos_computer_host_facts()
        except BaseException:
            self._supervisor_tainted = True
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        if type(before_host_facts) is not ComputerHostFacts:
            self._supervisor_tainted = True
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
        if not _host_facts_match_resource(before_host_facts, resource):
            self._host_identity_invalidated = True
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.BINDING_CHANGED)
        try:
            expected_binding = seal_computer_execution_binding(
                mounted_resource=resource.mounted_resource,
                policy=resource.policy,
                host_principal_revision=before_host_facts.host_principal_revision,
            )
        except BaseException:
            resource.identity_invalidated = True
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.BINDING_CHANGED)
        if expected_binding.principal_digest != resource.binding.principal_digest:
            self._host_identity_invalidated = True
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.BINDING_CHANGED)

        resolved: object | None = None
        resolver_failed = False
        try:
            resolved = resource.facet.resource_resolver.resolve()
        except BaseException:
            resolver_failed = True

        try:
            after_host_facts = resolve_local_macos_computer_host_facts()
        except BaseException:
            self._supervisor_tainted = True
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        if type(after_host_facts) is not ComputerHostFacts:
            self._supervisor_tainted = True
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
        if _host_facts_tuple(after_host_facts) != _host_facts_tuple(before_host_facts):
            self._host_identity_invalidated = True
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.BINDING_CHANGED)
        if resolver_failed:
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)

        try:
            declaration = parse_computer_resource_descriptor_declaration(
                resolved.payload
                if type(resolved) is ComputerResourceDescriptorDeclaration
                else None
            )
        except BaseException:
            resource.contribution_invalidated = True
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        try:
            revalidate_mounted_computer_resource(
                resource.mounted_resource,
                declaration=declaration,
            )
            revalidate_computer_execution_direct_policy(resource.policy)
            expected_policy = seal_computer_execution_direct_policy(
                limits=resource.mounted_resource.descriptor.limits
            )
            if expected_policy != resource.policy:
                raise ValueError("computer resource policy drifted.")
            revalidate_computer_execution_binding_against_mounted_resource(
                resource.binding,
                mounted_resource=resource.mounted_resource,
                declaration=declaration,
            )
            if expected_binding != resource.binding:
                raise ValueError("computer resource binding drifted.")
        except BaseException:
            resource.identity_invalidated = True
            _raise_identity_drift(MountedComputerResourceIdentityDriftCode.BINDING_CHANGED)
        return declaration

    def _obtain_ready_proxy_locked(
        self,
        *,
        resource: _MountedComputerResource,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> ComputerProviderSupervisorProxy:
        recipe = resource.facet.supervisor_launch_recipe
        if recipe is None:
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
        try:
            proxy = resource.ready_proxy
            if proxy is not None and not self._recognizes_ready_proxy_locked(
                resource,
                declaration=declaration,
            ):
                try:
                    proxy = self._supervisor_manager.restart_readiness(proxy)
                except ComputerProviderSupervisorUnavailableError:
                    try:
                        proxy = self._supervisor_manager.launch(
                            recipe=recipe,
                            mounted_resource=resource.mounted_resource,
                            binding=resource.binding,
                            declaration=declaration,
                        )
                    except ComputerProviderSupervisorUnavailableError:
                        raise MountedComputerResourcesUnavailable(
                            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                        ) from None
            if proxy is None:
                try:
                    proxy = self._supervisor_manager.launch(
                        recipe=recipe,
                        mounted_resource=resource.mounted_resource,
                        binding=resource.binding,
                        declaration=declaration,
                    )
                except ComputerProviderSupervisorUnavailableError:
                    raise MountedComputerResourcesUnavailable(
                        MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                    ) from None
            resource.ready_proxy = proxy
            if not self._recognizes_ready_proxy_locked(
                resource,
                declaration=declaration,
            ):
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            return proxy
        except MountedComputerResourcesUnavailable:
            raise
        except BaseException:
            self._supervisor_tainted = True
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None

    def _recognizes_ready_proxy_locked(
        self,
        resource: _MountedComputerResource,
        *,
        declaration: ComputerResourceDescriptorDeclaration | None = None,
    ) -> bool:
        proxy = resource.ready_proxy
        recipe = resource.facet.supervisor_launch_recipe
        if proxy is None or recipe is None:
            return False
        return self._supervisor_manager.recognizes_exact_ready_proxy(
            proxy,
            recipe=recipe,
            mounted_resource=resource.mounted_resource,
            binding=resource.binding,
            declaration=declaration or resource.initial_declaration,
        )

    def _observe_ready_proxy_for_inspection_locked(
        self,
        resource: _MountedComputerResource,
    ) -> bool:
        try:
            return self._recognizes_ready_proxy_locked(resource)
        except BaseException:
            self._supervisor_tainted = True
            return False

    def _require_live_preparation_locked(
        self,
        preparation: PreparedComputerResource,
    ) -> _MountedComputerResource:
        try:
            if (
                type(preparation) is not PreparedComputerResource
                or self._preparations.get(id(preparation)) is not preparation
                or object.__getattribute__(preparation, "_catalog_token") is not self._catalog_token
                or object.__getattribute__(preparation, "_state") != "ready"
            ):
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            resource = object.__getattribute__(preparation, "_resource")
            if (
                type(resource) is not _MountedComputerResource
                or self._resources_by_reference.get(resource.binding.resource_reference)
                is not resource
                or object.__getattribute__(preparation, "_mounted_resource")
                is not resource.mounted_resource
                or type(object.__getattribute__(preparation, "_identity"))
                is not ComputerResourcePreparationIdentity
                or object.__getattribute__(preparation, "_policy") is not resource.policy
                or object.__getattribute__(preparation, "_binding") is not resource.binding
            ):
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            return resource
        except MountedComputerResourcesUnavailable:
            raise
        except Exception:
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None

    def _replace_preparation_locked(
        self,
        preparation: PreparedComputerResource,
    ) -> None:
        resource = object.__getattribute__(preparation, "_resource")
        self._invalidate_preparations_for_resource_locked(resource)
        self._preparations[id(preparation)] = preparation

    def _invalidate_preparations_for_resource_locked(
        self,
        resource: _MountedComputerResource,
        *,
        consumed: PreparedComputerResource | None = None,
    ) -> None:
        for preparation_id, candidate in tuple(self._preparations.items()):
            if object.__getattribute__(candidate, "_resource") is resource:
                object.__setattr__(
                    candidate,
                    "_state",
                    "consumed" if candidate is consumed else "invalidated",
                )
                self._preparations.pop(preparation_id, None)

    def _invalidate_all_preparations_locked(self) -> None:
        for preparation in self._preparations.values():
            object.__setattr__(preparation, "_state", "invalidated")
        self._preparations.clear()

    def _effective_quarantine_locked(
        self,
        durable_quarantine_ids: frozenset[str],
    ) -> frozenset[str]:
        return durable_quarantine_ids | self._process_local_quarantine_ids

    def _raise_if_local_host_quarantined_locked(
        self,
        quarantine_ids: frozenset[str],
    ) -> None:
        if any(
            resource.binding.physical_resource_lock_id in quarantine_ids
            for resource in self._resources_by_reference.values()
        ):
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
        if not self._initialized and computer_resource_physical_lock_id() in quarantine_ids:
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)

    def _ensure_running_locked(self) -> None:
        if self._stopped:
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)

    def _ensure_initialized_locked(self) -> None:
        if self._initialized:
            return
        try:
            self._resources_by_reference = _materialize_initial_resources(
                host_generation_id=self._host_generation_id,
                facets=self._facets,
                supervisor_manager=self._supervisor_manager,
            )
            self._initialized = True
        except BaseException:
            self._resources_by_reference = {}
            self._initialized = True
            self._supervisor_tainted = True
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None


def mount_computer_resources(
    *,
    app_home: Path,
    facets: Iterable[ComputerProviderRuntimeFacet],
    operation_scope_registry: PluginRuntimeOperationScopeRegistry,
) -> MountedComputerResourceCatalog:
    return MountedComputerResourceCatalog(
        app_home=app_home,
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
    supervisor_manager: ComputerProviderSupervisorManager,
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
            resolved = facet.resource_resolver.resolve()
            declaration = parse_computer_resource_descriptor_declaration(
                resolved.payload
                if type(resolved) is ComputerResourceDescriptorDeclaration
                else None
            )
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
                initial_declaration=declaration,
                mounted_resource=mounted_resource,
                policy=policy,
                binding=binding,
                ready_proxy=None,
                contribution_invalidated=False,
                identity_invalidated=False,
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

    for resource in resources.values():
        recipe = resource.facet.supervisor_launch_recipe
        if recipe is None:
            continue
        try:
            resource.ready_proxy = supervisor_manager.launch(
                recipe=recipe,
                mounted_resource=resource.mounted_resource,
                binding=resource.binding,
                declaration=resource.initial_declaration,
            )
        except Exception:
            resource.ready_proxy = None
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


def _new_prepared_computer_resource(
    *,
    catalog_token: object,
    resource: _MountedComputerResource,
    declaration: ComputerResourceDescriptorDeclaration,
    identity: ComputerResourcePreparationIdentity,
    proxy: ComputerProviderSupervisorProxy,
) -> PreparedComputerResource:
    preparation = object.__new__(PreparedComputerResource)
    object.__setattr__(preparation, "_catalog_token", catalog_token)
    object.__setattr__(preparation, "_resource", resource)
    object.__setattr__(preparation, "_mounted_resource", resource.mounted_resource)
    object.__setattr__(preparation, "_declaration", declaration)
    object.__setattr__(preparation, "_identity", identity)
    object.__setattr__(preparation, "_policy", resource.policy)
    object.__setattr__(preparation, "_binding", resource.binding)
    object.__setattr__(preparation, "_proxy", proxy)
    object.__setattr__(preparation, "_state", "ready")
    return preparation


def _host_facts_match_resource(
    facts: ComputerHostFacts,
    resource: _MountedComputerResource,
) -> bool:
    descriptor = resource.mounted_resource.descriptor
    return (
        facts.platform_family,
        facts.platform_release,
        facts.platform_build,
        facts.architecture,
    ) == (
        descriptor.platform_family,
        descriptor.platform_release,
        descriptor.platform_build,
        descriptor.architecture,
    )


def _host_facts_tuple(facts: ComputerHostFacts) -> tuple[str, str, str, str, str]:
    return (
        facts.platform_family,
        facts.platform_release,
        facts.platform_build,
        facts.architecture,
        facts.host_principal_revision,
    )


def _preparation_identity(
    value: object,
) -> ComputerResourcePreparationIdentity:
    if type(value) is not ComputerResourcePreparationIdentity:
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    try:
        snapshot = ComputerResourcePreparationIdentity(
            host_generation_id=value.host_generation_id,
            resource_reference=value.resource_reference,
            physical_resource_lock_id=value.physical_resource_lock_id,
            binding_digest=value.binding_digest,
            policy_digest=value.policy_digest,
            limits_digest=value.limits_digest,
        )
    except BaseException:
        raise MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        ) from None
    if snapshot != value:
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    return snapshot


def _raise_identity_drift(
    code: MountedComputerResourceIdentityDriftCode,
) -> NoReturn:
    raise MountedComputerResourceIdentityDrift(code)


def _canonical_uuid(value: object) -> str:
    if type(value) is not str:
        raise ValueError("value must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except ValueError, AttributeError:
        raise ValueError("value must be a canonical UUID.") from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError("value must be a canonical UUID.")
    return value


def _resource_reference(value: object) -> str:
    try:
        return _canonical_uuid(value)
    except ValueError:
        raise MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        ) from None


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
