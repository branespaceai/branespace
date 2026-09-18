"""Caller-retained publication for one prepared challenge computer resource."""

from __future__ import annotations

from collections.abc import Iterable
from threading import RLock, get_ident
from typing import NoReturn

from .computer_mount_state import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    MountedComputerResourcesUnavailable,
    PreparedComputerResource,
    _OperationPublicationMarker,
)


class _PreparedComputerResourceChallengeHandoff:
    """Opaque authority bridge across a catalog return boundary."""

    __slots__ = (
        "_adoption_seal",
        "_catalog",
        "_lock",
        "_owner_thread_id",
        "_preparation",
        "_state",
    )
    __hash__ = None

    def __init__(self) -> None:
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._state = "new"
        self._adoption_seal = None
        self._catalog = None
        self._preparation = None

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError("computer challenge preparation handoffs are process-local.") from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError("computer challenge preparation handoffs are process-local.") from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError("computer challenge preparation handoffs are process-local.") from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError("computer challenge preparation handoffs are process-local.") from None

    def __repr__(self) -> str:
        return f"<computer challenge preparation handoff state={self._state}>"


def _open_prepared_computer_resource_challenge_handoff() -> (
    _PreparedComputerResourceChallengeHandoff
):
    return _PreparedComputerResourceChallengeHandoff()


def _bind_prepared_computer_resource_challenge_handoff(
    handoff: object,
    *,
    catalog: object,
) -> bool:
    try:
        from .computer_mounts import MountedComputerResourceCatalog

        if (
            type(handoff) is not _PreparedComputerResourceChallengeHandoff
            or type(catalog) is not MountedComputerResourceCatalog
            or get_ident() != handoff._owner_thread_id
        ):
            return False
        with handoff._lock:
            if handoff._state == "new":
                handoff._catalog = catalog
                handoff._state = "bound"
                return True
            return handoff._state == "bound" and handoff._catalog is catalog
    except BaseException:
        return False


def _prepare_computer_resource_challenge_into_handoff(
    *,
    catalog: object,
    resource_reference: str,
    durable_quarantined_physical_resource_lock_ids: Iterable[str],
    handoff: object,
) -> PreparedComputerResource:
    from .computer_mounts import (
        MountedComputerResourceCatalog,
        _quarantine_snapshot,
        _resource_reference,
    )

    if type(catalog) is not MountedComputerResourceCatalog or not (
        _bind_prepared_computer_resource_challenge_handoff(
            handoff,
            catalog=catalog,
        )
    ):
        raise MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        ) from None
    exact_resource_reference = _resource_reference(resource_reference)
    durable_quarantine_ids = _quarantine_snapshot(durable_quarantined_physical_resource_lock_ids)
    publication = _OperationPublicationMarker()
    try:
        return catalog._run_in_operation_scope(
            lambda: catalog._prepare_resource_for_challenge(
                resource_reference=exact_resource_reference,
                durable_quarantine_ids=durable_quarantine_ids,
                publication=publication,
                publication_handoff=handoff,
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
            catalog._fence_supervisor_after_publication_failure()
            raise MountedComputerResourcesUnavailable(
                MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
            ) from None
        raise


def _deposit_prepared_computer_resource_from_catalog(
    handoff: object,
    *,
    catalog: object,
    preparation: object,
) -> bool:
    try:
        if (
            type(handoff) is not _PreparedComputerResourceChallengeHandoff
            or type(preparation) is not PreparedComputerResource
            or get_ident() != handoff._owner_thread_id
        ):
            return False
        with handoff._lock:
            if handoff._state == "bound" and handoff._catalog is catalog:
                handoff._preparation = preparation
                handoff._state = "deposited"
                return True
            return (
                handoff._state in {"deposited", "published", "claimed"}
                and handoff._catalog is catalog
                and handoff._preparation is preparation
            )
    except BaseException:
        return False


def _publish_prepared_computer_resource_from_catalog(
    handoff: object,
    *,
    catalog: object,
    preparation: object,
) -> bool:
    try:
        if type(handoff) is not _PreparedComputerResourceChallengeHandoff:
            return False
        with handoff._lock:
            if (
                handoff._state == "deposited"
                and handoff._catalog is catalog
                and handoff._preparation is preparation
            ):
                handoff._state = "published"
                return True
            return (
                handoff._state in {"published", "claimed"}
                and handoff._catalog is catalog
                and handoff._preparation is preparation
            )
    except BaseException:
        return False


def _claim_prepared_computer_resource_for_attempt(
    handoff: object,
) -> tuple[PreparedComputerResource, object] | None:
    try:
        if (
            type(handoff) is not _PreparedComputerResourceChallengeHandoff
            or get_ident() != handoff._owner_thread_id
        ):
            return None
        with handoff._lock:
            preparation = handoff._preparation
            if (
                handoff._state not in {"published", "claimed"}
                or type(preparation) is not PreparedComputerResource
            ):
                return None
            if handoff._adoption_seal is None:
                handoff._adoption_seal = object()
            handoff._state = "claimed"
            return preparation, handoff._adoption_seal
    except BaseException:
        return None


def _acknowledge_prepared_computer_resource_attempt(
    handoff: object,
    *,
    adoption_seal: object,
    preparation: object,
) -> bool:
    try:
        if (
            type(handoff) is not _PreparedComputerResourceChallengeHandoff
            or get_ident() != handoff._owner_thread_id
        ):
            return False
        with handoff._lock:
            if handoff._state == "acknowledged":
                exact = handoff._adoption_seal is adoption_seal and (
                    handoff._preparation is None or handoff._preparation is preparation
                )
                if exact:
                    handoff._preparation = None
                    handoff._catalog = None
                return exact
            if (
                handoff._state != "claimed"
                or handoff._preparation is not preparation
                or handoff._adoption_seal is not adoption_seal
            ):
                return False
            handoff._state = "acknowledged"
            handoff._preparation = None
            handoff._catalog = None
            return True
    except BaseException:
        return False


def _revoke_prepared_computer_resource_handoff(handoff: object) -> bool:
    """Return true while exact revoke or quarantine proof remains unavailable."""

    try:
        if (
            type(handoff) is not _PreparedComputerResourceChallengeHandoff
            or get_ident() != handoff._owner_thread_id
        ):
            return True
        with handoff._lock:
            if handoff._state == "acknowledged":
                handoff._preparation = None
                handoff._catalog = None
                return False
            if handoff._state == "revoked":
                handoff._preparation = None
                handoff._catalog = None
                return False
            if handoff._state == "new":
                handoff._state = "revoked"
                handoff._preparation = None
                handoff._catalog = None
                return False
            catalog = handoff._catalog
            preparation = handoff._preparation
            if handoff._state == "bound" and preparation is None:
                handoff._state = "revoked"
                handoff._catalog = None
                return False
        if preparation is None or catalog is None:
            return True
        try:
            catalog.revoke_prepared_resource_for_challenge(preparation)
        except BaseException:
            try:
                catalog.retain_process_local_quarantine(preparation)
            except BaseException:
                return True
        with handoff._lock:
            if handoff._preparation is preparation:
                handoff._state = "revoked"
                handoff._preparation = None
                handoff._catalog = None
            return handoff._state != "revoked"
    except BaseException:
        return True


__all__: tuple[str, ...] = ()
