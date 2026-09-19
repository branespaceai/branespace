from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from contextlib import suppress
from pathlib import Path
from threading import RLock
from typing import Any, NoReturn, final

from branespace.app.runtime.computer.supervisor import (
    ComputerProviderSupervisorLease,
    ComputerProviderSupervisorProxy,
    ComputerProviderSupervisorUnavailableError,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceInspectionRecord,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
    revalidate_computer_selection_id,
)

from ..facets.computer_facets import ComputerProviderRuntimeFacet
from ..mounted.scopes import PluginRuntimeOperationScopeRegistry, _PluginRuntimeStopEvidence
from .computer_challenge_preparation_handoff import (
    _deposit_prepared_computer_resource_from_catalog,
    _prepare_computer_resource_challenge_into_handoff,
    _PreparedComputerResourceChallengeHandoff,
    _publish_prepared_computer_resource_from_catalog,
)
from .computer_mount_state import (
    _SHA256_DIGEST_PATTERN,
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    ComputerResourcePreparationIdentity,
    MountedComputerResourceIdentityDriftCode,
    MountedComputerResourcesUnavailable,
    PreparedComputerResource,
    _canonical_uuid,
    _ComputerMountCatalogState,
    _MountedComputerResource,
    _OperationPublicationMarker,
    _raise_identity_drift,
)
from .computer_mount_state import (
    MountedComputerResourceIdentityDrift as MountedComputerResourceIdentityDrift,
)
from .computer_stop_evidence import (
    _MountedComputerResourceCatalogStopOwner,
    _open_mounted_computer_resource_catalog_stop_owner,
    _require_mounted_computer_resource_catalog_evidence_for_catalog,
    _stop_mounted_computer_resource_catalog_with_evidence,
)

COMPUTER_RESOURCE_OPERATION_OUTCOME_UNKNOWN_REASON = (
    "computer resource operation outcome is unknown."
)
_CURRENT_PROCESS_ID = os.getpid


class ComputerResourceOperationOutcomeUnknown(RuntimeError):
    """Raised with a fixed diagnostic after operation certainty is lost."""


@final
class ComputerResourceOperationHandoff:
    """Caller-retained one-use custody for one exact frozen supervisor lease.

    The caller must construct and retain this object before asking the catalog
    to freeze a resource.  The raw supervisor lease never crosses a return
    boundary: the catalog publishes it into this object, the caller claims it
    only after exact T1 confirmation, and invocation remains mediated by this
    same already-stored object.  A proven pre-T1 rollback has an explicitly
    named close path; there is no generic close operation.
    """

    __slots__ = (
        "_catalog_token",
        "_creator_pid",
        "_fence",
        "_freeze_token",
        "_lease",
        "_lock",
        "_operation_id",
        "_state",
    )

    def __init__(self) -> None:
        object.__setattr__(self, "_catalog_token", None)
        object.__setattr__(self, "_creator_pid", _CURRENT_PROCESS_ID())
        object.__setattr__(self, "_fence", None)
        object.__setattr__(self, "_freeze_token", None)
        object.__setattr__(self, "_lease", None)
        object.__setattr__(self, "_lock", RLock())
        object.__setattr__(self, "_operation_id", None)
        object.__setattr__(self, "_state", "new")

    def claim(self) -> None:
        """Claim the published lease for invocation after exact T1 confirmation."""
        self._require_creator_process()
        with self._lock:
            if self._state != "published" or self._lease is None:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            object.__setattr__(self, "_state", "claimed")

    def invoke(
        self,
        *,
        request: ComputerExecutionRequest,
        deadline_monotonic_ns: int,
        limits: ComputerExecutionLimits,
    ) -> ComputerExecutionResponse:
        """Consume the claimed exact lease once."""
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            raise ComputerResourceOperationOutcomeUnknown(
                COMPUTER_RESOURCE_OPERATION_OUTCOME_UNKNOWN_REASON
            ) from None
        with self._lock:
            lease = self._lease
            if self._state != "claimed" or lease is None:
                raise ComputerResourceOperationOutcomeUnknown(
                    COMPUTER_RESOURCE_OPERATION_OUTCOME_UNKNOWN_REASON
                ) from None
            object.__setattr__(self, "_state", "consumed")
        try:
            return lease.invoke(
                request=request, deadline_monotonic_ns=deadline_monotonic_ns, limits=limits
            )
        except Exception:
            raise ComputerResourceOperationOutcomeUnknown(
                COMPUTER_RESOURCE_OPERATION_OUTCOME_UNKNOWN_REASON
            ) from None

    __call__ = invoke

    def request_cancellation(self, operation_id: str) -> bool:
        """Best-effort cancellation for this handoff's exact operation only."""

        try:
            exact_operation_id = _canonical_uuid(operation_id)
        except TypeError, ValueError:
            return False
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return False
        with self._lock:
            lease = self._lease
            if (
                exact_operation_id != self._operation_id
                or self._state not in {"published", "claimed", "consumed"}
                or lease is None
            ):
                return False
            try:
                result = lease.request_cancellation(exact_operation_id)
            except BaseException:
                return False
            return result is True

    def close_proven_pre_t1(self) -> None:
        """Close only while the caller proves no durable T1 intent can exist."""
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return
        with self._lock:
            if self._state == "closed":
                return
            if self._state not in {
                "new",
                "bound",
                "deposited",
                "published",
                "closing_catalog_failure",
                "closing_pre_t1",
            }:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            lease = self._lease
            fence = self._fence
            object.__setattr__(self, "_state", "closing_pre_t1")
        self._close_exact_lease(lease=lease, fence=fence)

    def _close_exact_lease(
        self, *, lease: ComputerProviderSupervisorLease | None, fence: Callable[[], None] | None
    ) -> None:
        failed = False
        if lease is not None:
            try:
                lease.close()
            except BaseException:
                failed = True
        fenced = False
        if failed and fence is not None:
            try:
                fence()
                fenced = True
            except BaseException:
                fenced = False
        if not failed or fenced:
            with self._lock:
                object.__setattr__(self, "_state", "closed")
        if failed:
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None

    def _bind_catalog_freeze(
        self,
        *,
        catalog_token: object,
        freeze_token: object,
        operation_id: str,
        fence: Callable[[], None],
    ) -> None:
        self._require_creator_process()
        with self._lock:
            if (
                self._state != "new"
                or self._catalog_token is not None
                or self._freeze_token is not None
                or (self._lease is not None)
                or (self._operation_id is not None)
                or (self._fence is not None)
            ):
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            object.__setattr__(self, "_catalog_token", catalog_token)
            object.__setattr__(self, "_freeze_token", freeze_token)
            object.__setattr__(self, "_operation_id", operation_id)
            object.__setattr__(self, "_fence", fence)
            object.__setattr__(self, "_state", "bound")

    def _deposit_catalog_lease(
        self,
        *,
        catalog_token: object,
        freeze_token: object,
        operation_id: str,
        lease: ComputerProviderSupervisorLease,
    ) -> None:
        self._require_creator_process()
        with self._lock:
            if (
                self._state != "bound"
                or self._catalog_token is not catalog_token
                or self._freeze_token is not freeze_token
                or (self._operation_id != operation_id)
                or (self._lease is not None)
            ):
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            object.__setattr__(self, "_lease", lease)
            object.__setattr__(self, "_state", "deposited")

    def _publish_catalog_deposit(
        self, *, catalog_token: object, freeze_token: object, operation_id: str
    ) -> None:
        self._require_creator_process()
        with self._lock:
            if (
                self._state != "deposited"
                or self._catalog_token is not catalog_token
                or self._freeze_token is not freeze_token
                or (self._operation_id != operation_id)
                or (self._lease is None)
            ):
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            object.__setattr__(self, "_state", "published")

    def _close_catalog_freeze(self, *, freeze_token: object) -> None:
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return
        with self._lock:
            if self._freeze_token is not freeze_token:
                return
            if self._state == "closed":
                return
            lease = self._lease
            fence = self._fence
            object.__setattr__(self, "_state", "closing_catalog_failure")
        self._close_exact_lease(lease=lease, fence=fence)

    def _is_creator_process(self) -> bool:
        return self._creator_pid == _CURRENT_PROCESS_ID()

    def _require_creator_process(self) -> None:
        if self._is_creator_process():
            return
        self._invalidate_after_fork_without_locks()
        raise MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        ) from None

    def _invalidate_after_fork_without_locks(self) -> None:
        lease = object.__getattribute__(self, "_lease")
        if lease is not None:
            with suppress(BaseException):
                lease.close()
        object.__setattr__(self, "_lease", None)
        object.__setattr__(self, "_state", "forked")

    def __repr__(self) -> str:
        return "<computer resource operation handoff redacted>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer resource operation handoffs are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer resource operation handoffs are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer resource operation handoffs are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer resource operation handoffs are process-local.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("computer resource operation handoffs are process-local.")


@final
class MountedComputerResourceCatalog(_ComputerMountCatalogState):
    """Own safe descriptors, private bindings, and one supervisor manager."""

    __slots__ = ("_stop_owner",)

    def inspection_records(
        self, *, durable_quarantined_physical_resource_lock_ids: Iterable[str]
    ) -> tuple[ComputerResourceInspectionRecord, ...]:
        durable_quarantine_ids = _quarantine_snapshot(
            durable_quarantined_physical_resource_lock_ids
        )
        return self._run_in_operation_scope(
            lambda: self._inspection_records(durable_quarantine_ids=durable_quarantine_ids)
        )

    def resolve_current_selection_id_for_resource_reference(
        self,
        *,
        resource_reference: str,
        durable_quarantined_physical_resource_lock_ids: Iterable[str],
    ) -> ComputerSelectionId:
        """Resolve one current ready reference to non-authorizing durable intent."""

        exact_resource_reference = _resource_reference(resource_reference)
        durable_quarantine_ids = _quarantine_snapshot(
            durable_quarantined_physical_resource_lock_ids
        )
        return self._run_in_operation_scope(
            lambda: self._resolve_current_selection_id_for_resource_reference(
                resource_reference=exact_resource_reference,
                durable_quarantine_ids=durable_quarantine_ids,
            )
        )

    def resolve_current_resource_reference_for_selection(
        self,
        *,
        selection_id: ComputerSelectionId,
        durable_quarantined_physical_resource_lock_ids: Iterable[str],
    ) -> str:
        """Resolve durable intent uniquely to one ready current-generation reference."""

        exact_selection_id = _computer_selection_id(selection_id)
        durable_quarantine_ids = _quarantine_snapshot(
            durable_quarantined_physical_resource_lock_ids
        )
        return self._run_in_operation_scope(
            lambda: self._resolve_current_resource_reference_for_selection(
                selection_id=exact_selection_id,
                durable_quarantine_ids=durable_quarantine_ids,
            )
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

    def prepare_resource_for_challenge(
        self,
        *,
        resource_reference: str,
        durable_quarantined_physical_resource_lock_ids: Iterable[str],
    ) -> PreparedComputerResource:
        """Prepare one current resource without accepting durable identity input."""
        exact_resource_reference = _resource_reference(resource_reference)
        durable_quarantine_ids = _quarantine_snapshot(
            durable_quarantined_physical_resource_lock_ids
        )
        publication = _OperationPublicationMarker()
        try:
            return self._run_in_operation_scope(
                lambda: self._prepare_resource_for_challenge(
                    resource_reference=exact_resource_reference,
                    durable_quarantine_ids=durable_quarantine_ids,
                    publication=publication,
                    publication_handoff=None,
                ),
                publication=publication,
            )
        except MountedComputerResourcesUnavailable as exception:
            if type(exception) is MountedComputerResourcesUnavailable:
                raise
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        except Exception:
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        except BaseException:
            if publication.crossed:
                self._fence_supervisor_after_publication_failure()
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None
            raise

    def _prepare_resource_for_challenge_into_response_construction_handoff(
        self,
        *,
        resource_reference: str,
        durable_quarantined_physical_resource_lock_ids: Iterable[str],
        handoff: _PreparedComputerResourceChallengeHandoff,
    ) -> PreparedComputerResource:
        return _prepare_computer_resource_challenge_into_handoff(
            catalog=self,
            resource_reference=resource_reference,
            durable_quarantined_physical_resource_lock_ids=(
                durable_quarantined_physical_resource_lock_ids
            ),
            handoff=handoff,
        )

    def revoke_prepared_resource_for_challenge(
        self,
        preparation: PreparedComputerResource,
    ) -> None:
        """Prove one exact challenge preparation is no longer live.

        This is the process-local counterpart of durable challenge replacement
        and expiry. It never invalidates a newer preparation for the same
        mounted resource.
        """

        self._revoke_prepared_resource(preparation, required_purpose="challenge")

    def revoke_prepared_resource(
        self,
        preparation: PreparedComputerResource,
    ) -> None:
        """Release one exact unconsumed inspection or operation preparation."""

        self._revoke_prepared_resource(preparation, required_purpose=None)

    def freeze_prepared_resource(
        self,
        *,
        preparation: PreparedComputerResource,
        operation_id: str,
        durable_quarantined_physical_resource_lock_ids: Iterable[str],
        handoff: ComputerResourceOperationHandoff,
    ) -> None:
        if type(handoff) is not ComputerResourceOperationHandoff:
            raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
        exact_operation_id = _resource_reference(operation_id)
        durable_quarantine_ids = _quarantine_snapshot(
            durable_quarantined_physical_resource_lock_ids
        )
        freeze_token = object()
        publication = _OperationPublicationMarker()
        try:
            handoff._bind_catalog_freeze(
                catalog_token=self._catalog_token,
                freeze_token=freeze_token,
                operation_id=exact_operation_id,
                fence=self._acknowledge_supervisor_invocation_fence,
            )
            self._run_in_operation_scope(
                lambda: self._freeze_prepared_resource(
                    preparation=preparation,
                    operation_id=exact_operation_id,
                    durable_quarantine_ids=durable_quarantine_ids,
                    publication=publication,
                    freeze_token=freeze_token,
                    handoff=handoff,
                ),
                publication=publication,
            )
            handoff._publish_catalog_deposit(
                catalog_token=self._catalog_token,
                freeze_token=freeze_token,
                operation_id=exact_operation_id,
            )
        except BaseException:
            with suppress(BaseException):
                handoff._close_catalog_freeze(freeze_token=freeze_token)
            if publication.crossed:
                self._fence_supervisor_after_publication_failure()
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                ) from None
            raise

    def retain_process_local_quarantine(self, preparation: PreparedComputerResource) -> None:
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

    def _open_stop_owner(
        self,
        *,
        operation_scope_registry: PluginRuntimeOperationScopeRegistry,
    ) -> _MountedComputerResourceCatalogStopOwner:
        return _open_mounted_computer_resource_catalog_stop_owner(
            catalog=self,
            operation_scope_registry=operation_scope_registry,
        )

    def _stop_with_evidence(
        self,
        *,
        stop_owner: _MountedComputerResourceCatalogStopOwner,
    ) -> _PluginRuntimeStopEvidence | None:
        return _stop_mounted_computer_resource_catalog_with_evidence(
            self,
            stop_owner=stop_owner,
        )

    def _require_stop_evidence(
        self,
        *,
        stop_owner: _MountedComputerResourceCatalogStopOwner,
        evidence: object,
    ) -> None:
        _require_mounted_computer_resource_catalog_evidence_for_catalog(
            self,
            stop_owner=stop_owner,
            evidence=evidence,
        )

    def __repr__(self) -> str:
        return "<mounted computer resource catalog>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("mounted computer resource catalogs are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("mounted computer resource catalogs are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("mounted computer resource catalogs are process-local.")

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
                resource=resource, resource_reference=resource_reference, identity=identity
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
            proxy = self._obtain_ready_proxy_locked(resource=resource, declaration=declaration)
            preparation = _new_prepared_computer_resource(
                catalog_token=self._catalog_token,
                resource=resource,
                declaration=declaration,
                identity=identity,
                proxy=proxy,
                purpose="operation",
            )
            self._replace_preparation_locked(preparation)
            return preparation

    def _prepare_resource_for_challenge(
        self,
        *,
        resource_reference: str,
        durable_quarantine_ids: frozenset[str],
        publication: _OperationPublicationMarker,
        publication_handoff: _PreparedComputerResourceChallengeHandoff | None,
    ) -> PreparedComputerResource:
        with self._lock:
            self._ensure_running_locked()
            quarantine_ids = self._effective_quarantine_locked(durable_quarantine_ids)
            if quarantine_ids:
                self._raise_if_local_host_quarantined_locked(quarantine_ids)
            self._ensure_initialized_locked()
            resource = self._resources_by_reference.get(resource_reference)
            if resource is None:
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            if (
                self._host_identity_invalidated
                or self._supervisor_tainted
                or resource.contribution_invalidated
                or resource.identity_invalidated
                or (resource.binding.physical_resource_lock_id in quarantine_ids)
            ):
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            self._require_current_challenge_runtime_identity_locked(resource)
            declaration = self._freshly_revalidate_resource_locked(resource)
            proxy = self._obtain_ready_proxy_locked(resource=resource, declaration=declaration)
            self._require_current_challenge_runtime_identity_locked(resource)
            identity = self._current_preparation_identity_locked(resource)
            preparation = _new_prepared_computer_resource(
                catalog_token=self._catalog_token,
                resource=resource,
                declaration=declaration,
                identity=identity,
                proxy=proxy,
                purpose="challenge",
            )
            publication.mark_crossed()
            self._replace_preparation_locked(preparation)
            if publication_handoff is not None and (
                not _deposit_prepared_computer_resource_from_catalog(
                    publication_handoff,
                    catalog=self,
                    preparation=preparation,
                )
                or not _publish_prepared_computer_resource_from_catalog(
                    publication_handoff,
                    catalog=self,
                    preparation=preparation,
                )
            ):
                object.__setattr__(preparation, "_state", "invalidated")
                self._preparations.pop(id(preparation), None)
                raise MountedComputerResourcesUnavailable(
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
                )
            return preparation

    def _revoke_prepared_resource(
        self,
        preparation: PreparedComputerResource,
        *,
        required_purpose: str | None,
    ) -> None:
        try:
            if (
                type(preparation) is not PreparedComputerResource
                or object.__getattribute__(preparation, "_catalog_token") is not self._catalog_token
                or (
                    required_purpose is not None
                    and object.__getattribute__(preparation, "_purpose") != required_purpose
                )
            ):
                raise ValueError
            with self._lock:
                state = object.__getattribute__(preparation, "_state")
                current = self._preparations.get(id(preparation))
                if state == "ready":
                    if current is not preparation:
                        raise ValueError
                    object.__setattr__(preparation, "_state", "invalidated")
                    self._preparations.pop(id(preparation), None)
                    return
                if state in {"consumed", "invalidated"} and current is None:
                    return
                raise ValueError
        except Exception:
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None

    def _freeze_prepared_resource(
        self,
        *,
        preparation: PreparedComputerResource,
        operation_id: str,
        durable_quarantine_ids: frozenset[str],
        publication: _OperationPublicationMarker,
        freeze_token: object,
        handoff: ComputerResourceOperationHandoff,
    ) -> None:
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
            publication.mark_crossed()
            try:
                lease = proxy.freeze_for_operation(operation_id)
            except Exception:
                self._supervisor_tainted = True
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
                self._invalidate_preparations_for_resource_locked(resource, consumed=preparation)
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
                handoff._deposit_catalog_lease(
                    catalog_token=self._catalog_token,
                    freeze_token=freeze_token,
                    operation_id=operation_id,
                    lease=lease,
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
            return None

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
            if proxy is not None and (
                not self._recognizes_ready_proxy_locked(resource, declaration=declaration)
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
            if not self._recognizes_ready_proxy_locked(resource, declaration=declaration):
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


def mount_computer_resources(
    *,
    app_home: Path,
    facets: Iterable[ComputerProviderRuntimeFacet],
    operation_scope_registry: PluginRuntimeOperationScopeRegistry,
) -> MountedComputerResourceCatalog:
    return MountedComputerResourceCatalog(
        app_home=app_home, facets=facets, operation_scope_registry=operation_scope_registry
    )


def _new_prepared_computer_resource(
    *,
    catalog_token: object,
    resource: _MountedComputerResource,
    declaration: ComputerResourceDescriptorDeclaration,
    identity: ComputerResourcePreparationIdentity,
    proxy: ComputerProviderSupervisorProxy,
    purpose: str,
) -> PreparedComputerResource:
    if purpose not in {"challenge", "operation"}:
        raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
    preparation = object.__new__(PreparedComputerResource)
    object.__setattr__(preparation, "_catalog_token", catalog_token)
    object.__setattr__(preparation, "_resource", resource)
    object.__setattr__(preparation, "_mounted_resource", resource.mounted_resource)
    object.__setattr__(preparation, "_declaration", declaration)
    object.__setattr__(preparation, "_identity", identity)
    object.__setattr__(preparation, "_policy", resource.policy)
    object.__setattr__(preparation, "_binding", resource.binding)
    object.__setattr__(preparation, "_purpose", purpose)
    object.__setattr__(preparation, "_proxy", proxy)
    object.__setattr__(preparation, "_state", "ready")
    return preparation


def _preparation_identity(value: object) -> ComputerResourcePreparationIdentity:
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


def _resource_reference(value: object) -> str:
    try:
        return _canonical_uuid(value)
    except ValueError:
        raise MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        ) from None


def _computer_selection_id(value: object) -> ComputerSelectionId:
    try:
        return revalidate_computer_selection_id(value)
    except Exception:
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
