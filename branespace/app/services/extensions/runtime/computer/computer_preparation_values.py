"""Validate preparation inputs and construct exact private resource proofs."""

from __future__ import annotations

from collections.abc import Iterable

from branespace.app.runtime.computer.supervisor import ComputerProviderSupervisorProxy
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
    revalidate_computer_selection_id,
)

from .computer_mount_state import (
    _SHA256_DIGEST_PATTERN,
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    ComputerResourcePreparationIdentity,
    MountedComputerResourcesUnavailable,
    PreparedComputerResource,
    _canonical_uuid,
    _MountedComputerResource,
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
    if purpose not in {"challenge", "operation", "inspection", "profile"}:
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
    object.__setattr__(
        preparation, "_proxy", None if purpose in ("inspection", "profile") else proxy
    )
    object.__setattr__(preparation, "_state", "observed" if purpose == "inspection" else "ready")
    return preparation


def _revoke_prepared_resource(
    catalog,
    preparation: PreparedComputerResource,
    *,
    challenge_only: bool,
) -> None:
    try:
        if (
            type(preparation) is not PreparedComputerResource
            or object.__getattribute__(preparation, "_catalog_token") is not catalog._catalog_token
            or (
                challenge_only
                and object.__getattribute__(preparation, "_purpose") not in ("challenge", "profile")
            )
        ):
            raise ValueError
        with catalog._lock:
            state = object.__getattribute__(preparation, "_state")
            current = catalog._preparations.get(id(preparation))
            if state == "ready":
                if current is not preparation:
                    raise ValueError
                object.__setattr__(preparation, "_state", "invalidated")
                catalog._preparations.pop(id(preparation), None)
                return
            if state in {"consumed", "invalidated", "observed"} and current is None:
                return
            raise ValueError
    except Exception:
        raise MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        ) from None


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
