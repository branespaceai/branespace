"""Caller-retained publication for one selected-v2 bound-Memory preparation."""

from __future__ import annotations

from threading import RLock, get_ident
from typing import NoReturn

_HANDOFF_UNAVAILABLE = "selected v2 bound Memory preparation handoff is unavailable."


class _SequentialResponseConstructionMemoryPreparationHandoff:
    """Opaque bridge across the nested bound-Memory preparation return."""

    __slots__ = (
        "_adoption_seal",
        "_lock",
        "_initial_owner",
        "_owner_thread_id",
        "_preparation",
        "_source_outer",
        "_state",
    )
    __hash__ = None

    def __init__(self) -> None:
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._state = "new"
        self._adoption_seal = None
        self._initial_owner = None
        self._preparation = None
        self._source_outer = None

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return f"<selected v2 bound Memory preparation handoff state={self._state}>"


def _open_response_construction_memory_preparation_handoff() -> (
    _SequentialResponseConstructionMemoryPreparationHandoff
):
    return _SequentialResponseConstructionMemoryPreparationHandoff()


def _deposit_response_construction_memory_outer_source_from_constructor(
    handoff: object,
    *,
    outer: object,
) -> bool:
    try:
        from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
            _AgentRunSequentialMemoryOuterPrebinding,
        )

        if (
            type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff
            or type(outer) is not _AgentRunSequentialMemoryOuterPrebinding
            or get_ident() != handoff._owner_thread_id
        ):
            return False
        with handoff._lock:
            if handoff._state == "new":
                handoff._source_outer = outer
                handoff._state = "source_deposited"
                return True
            return handoff._state == "source_deposited" and handoff._source_outer is outer
    except BaseException:
        return False


def _deposit_response_construction_memory_preparation_from_source(
    handoff: object,
    *,
    preparation: object,
) -> bool:
    try:
        from branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation import (
            _SequentialBoundMemoryPreparation,
        )

        if (
            type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff
            or type(preparation) is not _SequentialBoundMemoryPreparation
            or get_ident() != handoff._owner_thread_id
        ):
            return False
        with handoff._lock:
            if handoff._state == "source_deposited" and handoff._source_outer is preparation._outer:
                handoff._preparation = preparation
                handoff._state = "deposited"
                return True
            return (
                handoff._state in {"deposited", "published", "claimed"}
                and handoff._preparation is preparation
                and handoff._source_outer is preparation._outer
            )
    except BaseException:
        return False


def _publish_response_construction_memory_preparation_from_source(
    handoff: object,
    *,
    preparation: object,
) -> bool:
    try:
        if type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff:
            return False
        with handoff._lock:
            if handoff._state == "deposited" and handoff._preparation is preparation:
                handoff._state = "published"
                return True
            return (
                handoff._state in {"published", "claimed"} and handoff._preparation is preparation
            )
    except BaseException:
        return False


def _memory_preparation_handoff_owns(
    handoff: object,
    *,
    preparation: object,
) -> bool:
    try:
        if type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff:
            return False
        with handoff._lock:
            return (
                handoff._state not in {"acknowledged", "revoked"}
                and handoff._preparation is preparation
            )
    except BaseException:
        return False


def _deposit_response_construction_memory_initial_owner_from_source(
    handoff: object,
    *,
    preparation: object,
    owner: object,
) -> bool:
    try:
        if (
            type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff
            or get_ident() != handoff._owner_thread_id
        ):
            return False
        with handoff._lock:
            return (
                handoff._state in {"claimed", "owner_deposited", "owner_published", "owner_claimed"}
                and handoff._preparation is preparation
                and handoff._initial_owner is owner
            )
    except BaseException:
        return False


def _deposit_response_construction_memory_initial_owner_from_mint(
    handoff: object,
    *,
    owner: object,
) -> bool:
    try:
        from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
            SequentialResponseConstructionBoundMemoryInitialOwner,
        )

        if (
            type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff
            or type(owner) is not SequentialResponseConstructionBoundMemoryInitialOwner
            or get_ident() != handoff._owner_thread_id
        ):
            return False
        with handoff._lock:
            if handoff._state == "claimed" and handoff._preparation is not None:
                handoff._initial_owner = owner
                handoff._state = "owner_deposited"
                return True
            return (
                handoff._state in {"owner_deposited", "owner_published", "owner_claimed"}
                and handoff._initial_owner is owner
                and handoff._preparation is not None
            )
    except BaseException:
        return False


def _publish_response_construction_memory_initial_owner_from_source(
    handoff: object,
    *,
    preparation: object,
    owner: object,
) -> bool:
    try:
        if type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff:
            return False
        with handoff._lock:
            if (
                handoff._state == "owner_deposited"
                and handoff._preparation is preparation
                and handoff._initial_owner is owner
            ):
                handoff._state = "owner_published"
                return True
            return (
                handoff._state in {"owner_published", "owner_claimed"}
                and handoff._preparation is preparation
                and handoff._initial_owner is owner
            )
    except BaseException:
        return False


def _memory_initial_owner_handoff_owns(
    handoff: object,
    *,
    preparation: object,
    owner: object,
) -> bool:
    try:
        if type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff:
            return False
        with handoff._lock:
            return (
                handoff._state not in {"acknowledged", "revoked"}
                and handoff._preparation is preparation
                and handoff._initial_owner is owner
            )
    except BaseException:
        return False


def _claim_response_construction_memory_initial_owner_for_attempt(
    handoff: object,
) -> tuple[object, object] | None:
    try:
        if (
            type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff
            or get_ident() != handoff._owner_thread_id
        ):
            return None
        with handoff._lock:
            owner = handoff._initial_owner
            if handoff._state not in {"owner_published", "owner_claimed"} or owner is None:
                return None
            if handoff._adoption_seal is None:
                handoff._adoption_seal = object()
            handoff._state = "owner_claimed"
            return owner, handoff._adoption_seal
    except BaseException:
        return None


def _acknowledge_response_construction_memory_initial_owner_attempt(
    handoff: object,
    *,
    adoption_seal: object,
    owner: object,
) -> bool:
    try:
        if (
            type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff
            or get_ident() != handoff._owner_thread_id
        ):
            return False
        with handoff._lock:
            if handoff._state == "acknowledged":
                exact = handoff._adoption_seal is adoption_seal and (
                    handoff._initial_owner is None or handoff._initial_owner is owner
                )
                if exact:
                    handoff._preparation = None
                    handoff._initial_owner = None
                    handoff._source_outer = None
                return exact
            if (
                handoff._state not in {"owner_claimed", "acknowledging"}
                or handoff._initial_owner is not owner
                or handoff._adoption_seal is not adoption_seal
            ):
                return False
            preparation = handoff._preparation
            if preparation is None:
                return False
            handoff._state = "acknowledging"
        preparation._complete_response_construction_initial_owner_publication(
            owner=owner,
        )
        with handoff._lock:
            if (
                handoff._state != "acknowledging"
                or handoff._preparation is not preparation
                or handoff._initial_owner is not owner
                or handoff._adoption_seal is not adoption_seal
            ):
                return False
            handoff._state = "acknowledged"
            handoff._preparation = None
            handoff._initial_owner = None
            handoff._source_outer = None
            return True
    except BaseException:
        return False


def _claim_response_construction_memory_preparation_for_attempt(
    handoff: object,
) -> tuple[object, object] | None:
    try:
        if (
            type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff
            or get_ident() != handoff._owner_thread_id
        ):
            return None
        with handoff._lock:
            preparation = handoff._preparation
            if handoff._state not in {"published", "claimed"} or preparation is None:
                return None
            if handoff._adoption_seal is None:
                handoff._adoption_seal = object()
            handoff._state = "claimed"
            return preparation, handoff._adoption_seal
    except BaseException:
        return None


def _revoke_response_construction_memory_preparation_handoff(handoff: object) -> bool:
    """Return true while the exact Memory preparation remains unresolved."""

    try:
        if (
            type(handoff) is not _SequentialResponseConstructionMemoryPreparationHandoff
            or get_ident() != handoff._owner_thread_id
        ):
            return True
        with handoff._lock:
            if handoff._state == "acknowledged":
                handoff._preparation = None
                handoff._initial_owner = None
                handoff._source_outer = None
                return False
            if handoff._state == "revoked":
                handoff._preparation = None
                handoff._initial_owner = None
                handoff._source_outer = None
                return False
            if (
                handoff._state == "new"
                and handoff._preparation is None
                and handoff._initial_owner is None
                and handoff._source_outer is None
            ):
                handoff._state = "revoked"
                return False
            handoff._state = "cleanup_pending"
            preparation = handoff._preparation
            initial_owner = handoff._initial_owner
            source_outer = handoff._source_outer
        if initial_owner is not None:
            try:
                initial_owner._revoke_for_live_challenge_registry()
            except BaseException:
                pass
            else:
                with handoff._lock:
                    if handoff._initial_owner is initial_owner:
                        handoff._initial_owner = None
        if preparation is not None:
            try:
                preparation._revoke_for_response_construction_preparation_handoff()
            except BaseException:
                pass
            else:
                with handoff._lock:
                    if handoff._preparation is preparation:
                        handoff._preparation = None
        if source_outer is not None:
            try:
                source_outer._revoke_for_response_construction_preparation_handoff()
            except BaseException:
                pass
            else:
                with handoff._lock:
                    if handoff._source_outer is source_outer:
                        handoff._source_outer = None
        with handoff._lock:
            if any(
                retained is not None
                for retained in (
                    handoff._initial_owner,
                    handoff._preparation,
                    handoff._source_outer,
                )
            ):
                return True
            handoff._state = "revoked"
            return False
    except BaseException:
        return True


__all__: tuple[str, ...] = ()
