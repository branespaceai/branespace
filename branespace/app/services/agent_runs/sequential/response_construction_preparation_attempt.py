"""Caller-retained publication and cleanup for selected-v2 preparation."""

from __future__ import annotations

from threading import RLock, get_ident
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.computer_resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agent_runs.sequential.memory_bound_preparation import (
    _SequentialBoundMemoryPreparation,
)
from branespace.app.services.agent_runs.sequential.preparation_surface import (
    _SequentialPreparationSurface,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_challenge_memory import (
    _revoke_initial_computer_or_quarantine_attempt,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_memory_owner import (
    SequentialResponseConstructionBoundMemoryInitialOwner,
)
from branespace.app.services.agent_runs.sequential.response_construction_memory_preparation_handoff import (
    _acknowledge_response_construction_memory_initial_owner_attempt,
    _claim_response_construction_memory_initial_owner_for_attempt,
    _claim_response_construction_memory_preparation_for_attempt,
    _revoke_response_construction_memory_preparation_handoff,
    _SequentialResponseConstructionMemoryPreparationHandoff,
)
from branespace.app.services.agent_runs.sequential.response_construction_preparation_owner import (
    PreparedSequentialRunResponseConstructionComposition,
    _InitialChallengeRegistrationCustody,
)
from branespace.app.services.plugin_runtime.computer_challenge_preparation_handoff import (
    _acknowledge_prepared_computer_resource_attempt,
    _claim_prepared_computer_resource_for_attempt,
    _PreparedComputerResourceChallengeHandoff,
    _revoke_prepared_computer_resource_handoff,
)
from branespace.app.services.plugin_runtime.computer_mounts import (
    MountedComputerResourceCatalog,
    PreparedComputerResource,
)

_ATTEMPT_UNAVAILABLE = "selected v2 sequential Run preparation attempt is unavailable."


class _SequentialResponseConstructionPreparationAttemptOwner:
    """Exact caller-owned backstop from first acquisition through registration."""

    __slots__ = (
        "_computer",
        "_computer_catalog",
        "_computer_handoff",
        "_currentness",
        "_lock",
        "_memory",
        "_memory_handoff",
        "_memory_owner",
        "_owner_thread_id",
        "_prepared",
        "_raw_computer",
        "_registration_identity",
        "_state",
        "_surface",
    )
    __hash__ = None

    def __init__(self) -> None:
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._state = "new"
        self._surface = None
        self._memory = None
        self._memory_handoff = None
        self._computer_catalog = None
        self._computer_handoff = None
        self._raw_computer = None
        self._computer = None
        self._memory_owner = None
        self._currentness = None
        self._prepared = None
        self._registration_identity = None

    def claim_prepared(self) -> PreparedSequentialRunResponseConstructionComposition:
        claimed = _claim_prepared_attempt(self)
        del self
        if claimed is None:
            raise RuntimeError(_ATTEMPT_UNAVAILABLE) from None
        return claimed

    def acknowledge_registration(
        self,
        *,
        prepared: PreparedSequentialRunResponseConstructionComposition,
        registration: _InitialChallengeRegistrationCustody,
    ) -> None:
        acknowledged = _acknowledge_registration_attempt(
            self,
            prepared=prepared,
            registration=registration,
        )
        del self, prepared, registration
        if not acknowledged:
            raise RuntimeError(_ATTEMPT_UNAVAILABLE) from None

    def settle_cleanup(self) -> None:
        failed = _settle_preparation_cleanup_attempt(self)
        del self
        if failed:
            raise RuntimeError(_ATTEMPT_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_ATTEMPT_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_ATTEMPT_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_ATTEMPT_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_ATTEMPT_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return f"<selected v2 preparation attempt state={self._state}>"


def _bind_preparation_attempt(
    attempt: object,
    *,
    surface: object,
) -> bool:
    try:
        if (
            type(attempt) is not _SequentialResponseConstructionPreparationAttemptOwner
            or type(surface) is not _SequentialPreparationSurface
            or get_ident() != attempt._owner_thread_id
        ):
            return False
        with attempt._lock:
            if attempt._state == "new":
                attempt._surface = surface
                attempt._state = "preparing"
                return True
            return attempt._state == "preparing" and attempt._surface is surface
    except BaseException:
        return False


def _retain_memory_preparation(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    memory: _SequentialBoundMemoryPreparation,
) -> None:
    _retain_exact(attempt, "_memory", memory, _SequentialBoundMemoryPreparation)


def _retain_memory_preparation_handoff(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    handoff: _SequentialResponseConstructionMemoryPreparationHandoff,
) -> None:
    _retain_exact(
        attempt,
        "_memory_handoff",
        handoff,
        _SequentialResponseConstructionMemoryPreparationHandoff,
    )


def _adopt_memory_preparation_handoff(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    handoff: _SequentialResponseConstructionMemoryPreparationHandoff,
) -> _SequentialBoundMemoryPreparation | None:
    adoption = _claim_response_construction_memory_preparation_for_attempt(handoff)
    if type(adoption) is not tuple or len(adoption) != 2:
        return None
    claimed, _adoption_seal = adoption
    if type(claimed) is not _SequentialBoundMemoryPreparation:
        return None
    try:
        with attempt._lock:
            if (
                attempt._state != "preparing"
                or attempt._memory_handoff is not handoff
                or (attempt._memory is not None and attempt._memory is not claimed)
            ):
                return None
            attempt._memory = claimed
        return claimed
    except BaseException:
        return None


def _adopt_memory_initial_owner_handoff(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    handoff: _SequentialResponseConstructionMemoryPreparationHandoff,
) -> SequentialResponseConstructionBoundMemoryInitialOwner | None:
    adoption = _claim_response_construction_memory_initial_owner_for_attempt(handoff)
    if type(adoption) is not tuple or len(adoption) != 2:
        return None
    owner, adoption_seal = adoption
    if type(owner) is not SequentialResponseConstructionBoundMemoryInitialOwner:
        return None
    try:
        with attempt._lock:
            if (
                attempt._state != "preparing"
                or attempt._memory_handoff is not handoff
                or (attempt._memory_owner is not None and attempt._memory_owner is not owner)
            ):
                return None
            attempt._memory_owner = owner
        if not _acknowledge_response_construction_memory_initial_owner_attempt(
            handoff,
            adoption_seal=adoption_seal,
            owner=owner,
        ):
            return None
        return owner
    except BaseException:
        return None


def _retain_raw_computer_preparation(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    *,
    catalog: MountedComputerResourceCatalog,
    raw: PreparedComputerResource,
) -> None:
    try:
        with attempt._lock:
            if (
                get_ident() != attempt._owner_thread_id
                or attempt._state != "preparing"
                or (
                    attempt._computer_catalog is not None
                    and attempt._computer_catalog is not catalog
                )
                or (attempt._raw_computer is not None and attempt._raw_computer is not raw)
            ):
                raise RuntimeError
            attempt._computer_catalog = catalog
            attempt._raw_computer = raw
    except BaseException:
        raise RuntimeError(_ATTEMPT_UNAVAILABLE) from None


def _retain_computer_preparation_handoff(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    handoff: _PreparedComputerResourceChallengeHandoff,
) -> None:
    _retain_exact(
        attempt,
        "_computer_handoff",
        handoff,
        _PreparedComputerResourceChallengeHandoff,
    )


def _adopt_computer_preparation_handoff(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    handoff: _PreparedComputerResourceChallengeHandoff,
    *,
    catalog: MountedComputerResourceCatalog,
) -> PreparedComputerResource | None:
    adoption = _claim_prepared_computer_resource_for_attempt(handoff)
    if type(adoption) is not tuple or len(adoption) != 2:
        return None
    claimed, adoption_seal = adoption
    if type(claimed) is not PreparedComputerResource:
        return None
    try:
        with attempt._lock:
            if (
                attempt._state != "preparing"
                or attempt._computer_handoff is not handoff
                or (
                    attempt._computer_catalog is not None
                    and attempt._computer_catalog is not catalog
                )
                or (attempt._raw_computer is not None and attempt._raw_computer is not claimed)
            ):
                return None
            attempt._computer_catalog = catalog
            attempt._raw_computer = claimed
        if not _acknowledge_prepared_computer_resource_attempt(
            handoff,
            adoption_seal=adoption_seal,
            preparation=claimed,
        ):
            return None
        return claimed
    except BaseException:
        return None


def _retain_computer_preparation(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    computer: SequentialRunComputerResourcePreparation,
) -> None:
    _retain_exact(
        attempt,
        "_computer",
        computer,
        SequentialRunComputerResourcePreparation,
    )


def _retain_memory_owner(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    owner: SequentialResponseConstructionBoundMemoryInitialOwner,
) -> None:
    _retain_exact(
        attempt,
        "_memory_owner",
        owner,
        SequentialResponseConstructionBoundMemoryInitialOwner,
    )


def _retain_currentness(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
) -> None:
    _retain_exact(
        attempt,
        "_currentness",
        currentness,
        SequentialRunResponseConstructionInitialCurrentnessCustody,
    )


def _publish_prepared_composition(
    attempt: object,
    *,
    prepared: object,
) -> bool:
    try:
        if (
            type(attempt) is not _SequentialResponseConstructionPreparationAttemptOwner
            or type(prepared) is not PreparedSequentialRunResponseConstructionComposition
            or get_ident() != attempt._owner_thread_id
        ):
            return False
        with attempt._lock:
            if attempt._state == "prepared" and attempt._prepared is prepared:
                return True
            if attempt._state != "preparing" or attempt._prepared is not None:
                return False
            attempt._prepared = prepared
            attempt._state = "prepared"
            return True
    except BaseException:
        return False


def _claim_prepared_attempt(
    attempt: object,
) -> PreparedSequentialRunResponseConstructionComposition | None:
    try:
        if (
            type(attempt) is not _SequentialResponseConstructionPreparationAttemptOwner
            or get_ident() != attempt._owner_thread_id
        ):
            return None
        with attempt._lock:
            if attempt._state not in {"prepared", "prepared_claimed"}:
                return None
            prepared = attempt._prepared
            if type(prepared) is not PreparedSequentialRunResponseConstructionComposition:
                return None
            attempt._state = "prepared_claimed"
            return prepared
    except BaseException:
        return None


def _acknowledge_registration_attempt(
    attempt: object,
    *,
    prepared: object,
    registration: object,
) -> bool:
    try:
        if (
            type(attempt) is not _SequentialResponseConstructionPreparationAttemptOwner
            or type(prepared) is not PreparedSequentialRunResponseConstructionComposition
            or type(registration) is not _InitialChallengeRegistrationCustody
            or get_ident() != attempt._owner_thread_id
        ):
            return False
        with attempt._lock:
            with registration._lock:
                if registration._state != "transferred":
                    return False
            if attempt._state == "acknowledged":
                return (
                    attempt._registration_identity is not None
                    and registration._preparation_attempt_ack_seal is attempt._registration_identity
                )
            if attempt._state == "acknowledging":
                if (
                    attempt._registration_identity is None
                    or registration._preparation_attempt_ack_seal
                    is not attempt._registration_identity
                ):
                    return False
            elif (
                attempt._state in {"prepared_claimed", "cleanup_pending"}
                and attempt._prepared is prepared
            ):
                with prepared._lock:
                    if (
                        prepared._claimed is not True
                        or prepared._registration_delegate is not registration
                    ):
                        return False
                with registration._lock:
                    seal = registration._preparation_attempt_ack_seal
                    if seal is None:
                        seal = object()
                        registration._preparation_attempt_ack_seal = seal
                attempt._registration_identity = seal
                attempt._state = "acknowledging"
            else:
                return False
            attempt._prepared = None
            _clear_acquisition_aliases(attempt)
            attempt._state = "acknowledged"
            return True
    except BaseException:
        return False


def _publish_preparation_failure_cleanup(attempt: object) -> bool:
    """Return true only while the caller must retain and retry this attempt."""

    try:
        if (
            type(attempt) is not _SequentialResponseConstructionPreparationAttemptOwner
            or get_ident() != attempt._owner_thread_id
        ):
            return True
        with attempt._lock:
            if attempt._state in {"prepared", "prepared_claimed"}:
                return False
            if attempt._state not in {"preparing", "cleanup_pending"}:
                return attempt._state != "cleaned"
            attempt._state = "cleanup_pending"
        return _settle_preparation_cleanup_attempt(attempt)
    except BaseException:
        return True


def _settle_preparation_cleanup_attempt(attempt: object) -> bool:
    try:
        if (
            type(attempt) is not _SequentialResponseConstructionPreparationAttemptOwner
            or get_ident() != attempt._owner_thread_id
        ):
            return True
        with attempt._lock:
            if attempt._state == "cleaned":
                return False
            if attempt._state in {"preparing", "prepared", "prepared_claimed"}:
                attempt._state = "cleanup_pending"
            elif attempt._state != "cleanup_pending":
                return True
            prepared = attempt._prepared
            computer_handoff = attempt._computer_handoff
            currentness = attempt._currentness
            computer = attempt._computer
            catalog = attempt._computer_catalog
            raw = attempt._raw_computer
            memory_handoff = attempt._memory_handoff
            memory_owner = attempt._memory_owner
            memory = attempt._memory
        if prepared is not None:
            try:
                prepared._revoke_unclaimed()
            except BaseException:
                try:
                    with prepared._lock:
                        registration = prepared._registration_delegate
                    if type(
                        registration
                    ) is _InitialChallengeRegistrationCustody and _acknowledge_registration_attempt(
                        attempt,
                        prepared=prepared,
                        registration=registration,
                    ):
                        return False
                except BaseException:
                    pass
            else:
                with attempt._lock:
                    attempt._prepared = None
                    _clear_acquisition_aliases(attempt)
                prepared = None
        if prepared is None:
            if computer_handoff is not None:
                if _revoke_prepared_computer_resource_handoff(computer_handoff):
                    computer_handoff = None
                else:
                    with attempt._lock:
                        if attempt._computer_handoff is computer_handoff:
                            attempt._computer_handoff = None
            if memory_handoff is not None:
                if _revoke_response_construction_memory_preparation_handoff(memory_handoff):
                    memory_handoff = None
                else:
                    with attempt._lock:
                        if attempt._memory_handoff is memory_handoff:
                            attempt._memory_handoff = None
            _settle_computer(
                attempt, currentness=currentness, computer=computer, catalog=catalog, raw=raw
            )
            _settle_memory(attempt, memory_owner=memory_owner, memory=memory)
        with attempt._lock:
            if any(
                value is not None
                for value in (
                    attempt._prepared,
                    attempt._computer_handoff,
                    attempt._currentness,
                    attempt._computer,
                    attempt._raw_computer,
                    attempt._memory_handoff,
                    attempt._memory_owner,
                    attempt._memory,
                )
            ):
                return True
            attempt._computer_catalog = None
            attempt._surface = None
            attempt._state = "cleaned"
            return False
    except BaseException:
        return True


def _retain_exact(attempt: object, name: str, value: object, expected: type) -> None:
    try:
        if (
            type(attempt) is not _SequentialResponseConstructionPreparationAttemptOwner
            or type(value) is not expected
            or get_ident() != attempt._owner_thread_id
        ):
            raise RuntimeError
        with attempt._lock:
            retained = getattr(attempt, name)
            if attempt._state != "preparing" or (retained is not None and retained is not value):
                raise RuntimeError
            setattr(attempt, name, value)
    except BaseException:
        raise RuntimeError(_ATTEMPT_UNAVAILABLE) from None


def _settle_computer(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    *,
    currentness: object,
    computer: object,
    catalog: object,
    raw: object,
) -> None:
    completed = False
    if currentness is not None:
        try:
            currentness._revoke_for_live_challenge_registry()
        except BaseException:
            return
        completed = True
    elif computer is not None:
        completed = _revoke_initial_computer_or_quarantine_attempt(computer)
    elif catalog is not None and raw is not None:
        try:
            catalog.revoke_prepared_resource_for_challenge(raw)
        except BaseException:
            try:
                catalog.retain_process_local_quarantine(raw)
            except BaseException:
                return
        completed = True
    if completed:
        with attempt._lock:
            attempt._currentness = None
            attempt._computer = None
            attempt._raw_computer = None


def _settle_memory(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    *,
    memory_owner: object,
    memory: object,
) -> None:
    if memory_owner is not None:
        try:
            memory_owner._revoke_for_live_challenge_registry()
        except BaseException:
            return
        with attempt._lock:
            attempt._memory_owner = None
            attempt._memory = None
        return
    if memory is not None:
        try:
            memory.revoke()
        except BaseException:
            return
        with attempt._lock:
            attempt._memory = None


def _clear_acquisition_aliases(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
) -> None:
    attempt._currentness = None
    attempt._computer = None
    attempt._computer_handoff = None
    attempt._computer_catalog = None
    attempt._raw_computer = None
    attempt._memory_owner = None
    attempt._memory = None
    attempt._memory_handoff = None
    attempt._surface = None


__all__: tuple[str, ...] = ()
