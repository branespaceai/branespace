"""Private exact-owner evidence for mounted computer catalog shutdown."""

from __future__ import annotations

from threading import RLock
from typing import Any, NoReturn

from branespace.app.runtime.computer_supervisor import ComputerProviderSupervisorManager
from branespace.app.runtime.computer_supervisor_close_evidence import (
    _ComputerProviderSupervisorManagerCloseEvidence,
)

from .computer_mount_state import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    MountedComputerResourcesUnavailable,
)
from .scopes import (
    PluginRuntimeOperationScopeRegistry,
    _mint_plugin_runtime_stop_evidence,
    _PluginRuntimeStopEvidence,
    _require_plugin_runtime_stop_evidence,
)

_CATALOG_STOP_OWNER_GUARD = object()
_UNAVAILABLE = "mounted computer resources unavailable."


class _MountedComputerResourceCatalogStopOwner:
    """Retain one catalog generation and its exact lower shutdown owner."""

    __slots__ = (
        "_catalog",
        "_catalog_token",
        "_evidence",
        "_lock",
        "_manager_evidence",
        "_operation_scope_registry",
        "_supervisor_manager",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        catalog: object,
        catalog_token: object,
        operation_scope_registry: PluginRuntimeOperationScopeRegistry,
        supervisor_manager: ComputerProviderSupervisorManager,
    ) -> None:
        if (
            _guard is not _CATALOG_STOP_OWNER_GUARD
            or catalog is None
            or type(catalog_token) is not object
            or type(operation_scope_registry) is not PluginRuntimeOperationScopeRegistry
            or type(supervisor_manager) is not ComputerProviderSupervisorManager
        ):
            del (
                _guard,
                catalog,
                catalog_token,
                operation_scope_registry,
                supervisor_manager,
            )
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_catalog", catalog)
        object.__setattr__(self, "_catalog_token", catalog_token)
        object.__setattr__(self, "_operation_scope_registry", operation_scope_registry)
        object.__setattr__(self, "_supervisor_manager", supervisor_manager)
        object.__setattr__(self, "_lock", RLock())
        object.__setattr__(self, "_manager_evidence", None)
        object.__setattr__(self, "_evidence", None)

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<mounted computer resource catalog stop owner>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError(_UNAVAILABLE) from None


def _open_mounted_computer_resource_catalog_stop_owner(
    *,
    catalog: object,
    operation_scope_registry: PluginRuntimeOperationScopeRegistry,
) -> _MountedComputerResourceCatalogStopOwner:
    lock = catalog._lock
    with lock:
        catalog_registry = catalog._operation_scope_registry
        if operation_scope_registry is not catalog_registry:
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        catalog_token = catalog._catalog_token
        supervisor_manager = catalog._supervisor_manager
        retained_owner = getattr(catalog, "_stop_owner", None)
    if retained_owner is None:
        owner = _MountedComputerResourceCatalogStopOwner(
            _guard=_CATALOG_STOP_OWNER_GUARD,
            catalog=catalog,
            catalog_token=catalog_token,
            operation_scope_registry=operation_scope_registry,
            supervisor_manager=supervisor_manager,
        )
    else:
        _require_mounted_computer_resource_catalog_stop_owner(
            retained_owner,
            catalog=catalog,
            catalog_token=catalog_token,
            operation_scope_registry=operation_scope_registry,
            supervisor_manager=supervisor_manager,
        )
        owner = retained_owner
    with lock:
        retained = getattr(catalog, "_stop_owner", None)
        if retained is None:
            catalog._stop_owner = owner
        elif retained is not owner:
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        return owner


def _require_mounted_computer_resource_catalog_stop_owner(
    owner: object,
    *,
    catalog: object,
    catalog_token: object,
    operation_scope_registry: object,
    supervisor_manager: object,
) -> None:
    if (
        type(owner) is not _MountedComputerResourceCatalogStopOwner
        or owner._catalog is not catalog
        or owner._catalog_token is not catalog_token
        or owner._operation_scope_registry is not operation_scope_registry
        or owner._supervisor_manager is not supervisor_manager
    ):
        raise RuntimeError(_UNAVAILABLE) from None


def _publish_mounted_computer_resource_catalog_stop_evidence(
    owner: _MountedComputerResourceCatalogStopOwner,
    *,
    manager_evidence: _ComputerProviderSupervisorManagerCloseEvidence,
) -> _PluginRuntimeStopEvidence:
    with owner._lock:
        owner._supervisor_manager._require_close_evidence(manager_evidence)
        retained_manager_evidence = owner._manager_evidence
        if retained_manager_evidence is None:
            object.__setattr__(owner, "_manager_evidence", manager_evidence)
        elif retained_manager_evidence is not manager_evidence:
            raise RuntimeError(_UNAVAILABLE) from None
        evidence = owner._evidence
        if evidence is None:
            evidence = _mint_plugin_runtime_stop_evidence(
                owner_seal=owner._catalog_token,
            )
            object.__setattr__(owner, "_evidence", evidence)
        _require_mounted_computer_resource_catalog_stop_evidence(
            owner,
            evidence=evidence,
        )
        return evidence


def _claim_mounted_computer_resource_catalog_stop_evidence(
    owner: _MountedComputerResourceCatalogStopOwner,
) -> _PluginRuntimeStopEvidence | None:
    with owner._lock:
        evidence = owner._evidence
        if evidence is None:
            return None
        _require_mounted_computer_resource_catalog_stop_evidence(
            owner,
            evidence=evidence,
        )
        return evidence


def _claim_mounted_computer_resource_catalog_manager_close_evidence(
    owner: _MountedComputerResourceCatalogStopOwner,
) -> _ComputerProviderSupervisorManagerCloseEvidence | None:
    return owner._supervisor_manager._claim_close_evidence()


def _stop_mounted_computer_resource_catalog_with_evidence(
    catalog: object,
    *,
    stop_owner: _MountedComputerResourceCatalogStopOwner,
) -> _PluginRuntimeStopEvidence | None:
    _require_mounted_computer_resource_catalog_owner_for_catalog(
        catalog,
        stop_owner=stop_owner,
    )
    evidence = _claim_mounted_computer_resource_catalog_stop_evidence(stop_owner)
    if evidence is not None:
        return evidence
    catalog.stop()
    manager_evidence = _claim_mounted_computer_resource_catalog_manager_close_evidence(stop_owner)
    if manager_evidence is None:
        return None
    _require_mounted_computer_resource_catalog_stopped_state(catalog)
    return _publish_mounted_computer_resource_catalog_stop_evidence(
        stop_owner,
        manager_evidence=manager_evidence,
    )


def _require_mounted_computer_resource_catalog_evidence_for_catalog(
    catalog: object,
    *,
    stop_owner: _MountedComputerResourceCatalogStopOwner,
    evidence: object,
) -> None:
    _require_mounted_computer_resource_catalog_owner_for_catalog(
        catalog,
        stop_owner=stop_owner,
    )
    _require_mounted_computer_resource_catalog_stopped_state(catalog)
    _require_mounted_computer_resource_catalog_stop_evidence(
        stop_owner,
        evidence=evidence,
    )


def _require_mounted_computer_resource_catalog_owner_for_catalog(
    catalog: object,
    *,
    stop_owner: object,
) -> None:
    with catalog._lock:
        _require_mounted_computer_resource_catalog_stop_owner(
            stop_owner,
            catalog=catalog,
            catalog_token=catalog._catalog_token,
            operation_scope_registry=catalog._operation_scope_registry,
            supervisor_manager=catalog._supervisor_manager,
        )
        if stop_owner is not getattr(catalog, "_stop_owner", None):
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None


def _require_mounted_computer_resource_catalog_stopped_state(catalog: object) -> None:
    with catalog._lock:
        if (
            not catalog._stopped
            or catalog._preparations
            or catalog._resources_by_reference
            or catalog._facets
        ):
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None


def _require_mounted_computer_resource_catalog_stop_evidence(
    owner: _MountedComputerResourceCatalogStopOwner,
    *,
    evidence: object,
) -> None:
    with owner._lock:
        if (
            type(owner) is not _MountedComputerResourceCatalogStopOwner
            or evidence is not owner._evidence
            or type(owner._manager_evidence) is not _ComputerProviderSupervisorManagerCloseEvidence
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        owner._supervisor_manager._require_close_evidence(owner._manager_evidence)
        _require_plugin_runtime_stop_evidence(
            evidence,
            owner_seal=owner._catalog_token,
        )


__all__: tuple[str, ...] = ()
