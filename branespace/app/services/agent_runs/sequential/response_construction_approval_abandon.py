"""Retryable cleanup for an abandoned selected-v2 approval source."""

from __future__ import annotations

from os import getpid
from pathlib import Path
from threading import current_thread, get_ident

from branespace.app.services.computer_executions.live_challenge_owners import (
    revoke_live_computer_challenge_owner,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
)


def _owner_context_is_current(owner: object) -> bool:
    return (
        getpid() == owner._owner_process_id  # type: ignore[attr-defined]
        and current_thread() is owner._owner_thread  # type: ignore[attr-defined]
        and get_ident() == owner._owner_thread_id  # type: ignore[attr-defined]
    )


def _complete_prepared_response_construction_approval_abandon(
    source: object,
    *,
    destination: object,
) -> bool:
    try:
        from .response_construction_initial_challenge_contracts import (
            ApprovedSequentialRunResponseConstructionInitialChallenge,
            PreparedLocalCliSequentialResponseConstructionRun,
        )

        if (
            type(source) is not PreparedLocalCliSequentialResponseConstructionRun
            or type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or not _owner_context_is_current(source)
            or not _owner_context_is_current(destination)
        ):
            return False
        if _abandon_is_terminal(source, destination=destination):
            return _settle_bound_source_abandon(
                source,
                destination=destination,
                source_states={"presenting", "approved_published"},
            )
        if not _ensure_cli_source_bound(source, destination=destination):
            return False
        return _settle_bound_source_abandon(
            source,
            destination=destination,
            source_states={"presenting", "approved_published"},
        )
    except BaseException:
        return False


def _complete_prepared_local_http_response_construction_approval_abandon(
    source: object,
    *,
    destination: object,
) -> bool:
    try:
        from .response_construction_initial_challenge_contracts import (
            ApprovedSequentialRunResponseConstructionInitialChallenge,
            PreparedLocalHttpSequentialResponseConstructionRun,
        )

        if (
            type(source) is not PreparedLocalHttpSequentialResponseConstructionRun
            or type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or not _owner_context_is_current(source)
            or not _owner_context_is_current(destination)
        ):
            return False
        if _abandon_is_terminal(source, destination=destination):
            return _settle_bound_source_abandon(
                source,
                destination=destination,
                source_states={"verifying_approval", "approved_published"},
            )
        if not _ensure_http_source_bound(source, destination=destination):
            return False
        return _settle_bound_source_abandon(
            source,
            destination=destination,
            source_states={"verifying_approval", "approved_published"},
        )
    except BaseException:
        return False


def _complete_approved_response_construction_destination_abandon(
    destination: object,
) -> bool:
    """Settle one exact CLI or HTTP approval source without a generic protocol."""

    try:
        from .response_construction_initial_challenge_contracts import (
            ApprovedSequentialRunResponseConstructionInitialChallenge,
            PreparedLocalCliSequentialResponseConstructionRun,
            PreparedLocalHttpSequentialResponseConstructionRun,
        )

        if (
            type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or not _owner_context_is_current(destination)
        ):
            return False
        with destination._lock:
            if not _owner_context_is_current(destination):
                return False
            source = destination._source
        if type(source) is PreparedLocalCliSequentialResponseConstructionRun:
            return _complete_prepared_response_construction_approval_abandon(
                source,
                destination=destination,
            )
        if type(source) is PreparedLocalHttpSequentialResponseConstructionRun:
            return _complete_prepared_local_http_response_construction_approval_abandon(
                source,
                destination=destination,
            )
        with destination._lock:
            if not _owner_context_is_current(destination):
                return False
            return destination._state == "abandoned"
    except BaseException:
        return False


def _ensure_cli_source_bound(source: object, *, destination: object) -> bool:
    from .response_construction_approved_session_handoff import (
        _borrow_prepared_response_construction_approval_source,
    )

    return (
        _borrow_prepared_response_construction_approval_source(
            source,
            destination=destination,
        )
        is not None
    )


def _ensure_http_source_bound(source: object, *, destination: object) -> bool:
    from .response_construction_approved_session_handoff import (
        _borrow_prepared_local_http_response_construction_approval_source,
    )

    return (
        _borrow_prepared_local_http_response_construction_approval_source(
            source,
            destination=destination,
        )
        is not None
    )


def _abandon_is_terminal(source: object, *, destination: object) -> bool:
    try:
        if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
            return False
        with source._lock, destination._lock:  # type: ignore[attr-defined]
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return False
            return (  # type: ignore[attr-defined]
                source._state == "abandoned" or destination._state == "abandoned"
            )
    except BaseException:
        return False


def _settle_bound_source_abandon(
    source: object,
    *,
    destination: object,
    source_states: set[str],
) -> bool:
    from .response_construction_approved_session_handoff import (
        _scrub_destination,
        _scrub_source,
    )

    if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
        return False
    with source._lock, destination._lock:  # type: ignore[attr-defined]
        if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
            return False
        if source._state == "abandoned" or destination._state == "abandoned":  # type: ignore[attr-defined]
            if not (
                source._state == "abandoned"  # type: ignore[attr-defined]
                and destination._state == "abandoned"  # type: ignore[attr-defined]
            ) and not _exact_link(source, destination=destination):
                return False
            source._state = "abandoned"  # type: ignore[attr-defined]
            destination._state = "abandoned"  # type: ignore[attr-defined]
            _scrub_source(source)
            _scrub_destination(destination)
            return True
        if (
            source._state not in source_states  # type: ignore[attr-defined]
            or destination._state  # type: ignore[attr-defined]
            not in {"bound", "deposited", "published", "claimed_for_session"}
            or not _exact_link(source, destination=destination)
        ):
            return False
    if not _drive_prepared_source_cleanup(source):
        return False
    with source._lock, destination._lock:  # type: ignore[attr-defined]
        if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
            return False
        if (
            source._state not in source_states  # type: ignore[attr-defined]
            or destination._state  # type: ignore[attr-defined]
            not in {"bound", "deposited", "published", "claimed_for_session"}
            or not _exact_link(source, destination=destination)
        ):
            return False
        source._state = "abandoned"  # type: ignore[attr-defined]
        destination._state = "abandoned"  # type: ignore[attr-defined]
        _scrub_source(source)
        _scrub_destination(destination)
        return True


def _exact_link(source: object, *, destination: object) -> bool:
    seal = source._approval_seal  # type: ignore[attr-defined]
    return (
        seal is not None
        and source._approval_destination is destination  # type: ignore[attr-defined]
        and destination._source is source  # type: ignore[attr-defined]
        and destination._source_seal is seal  # type: ignore[attr-defined]
    )


def _drive_prepared_source_cleanup(source: object) -> bool:
    registry_complete = False
    try:
        if not _owner_context_is_current(source):
            return False
        with source._lock:  # type: ignore[attr-defined]
            if not _owner_context_is_current(source):
                return False
            app_home = source._app_home  # type: ignore[attr-defined]
            prepared = source._prepared_challenge  # type: ignore[attr-defined]
        challenge = prepared.challenge
        if (
            not isinstance(app_home, Path)
            or type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
        ):
            return False
        revoke_live_computer_challenge_owner(
            app_home=app_home,
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
            challenge_id=challenge.challenge_id,
            profile="sequential",
        )
        registry_complete = True
    except BaseException:
        pass
    return registry_complete and _prepared_source_cleanup_proven(source)


def _prepared_source_cleanup_proven(source: object) -> bool:
    try:
        if not _owner_context_is_current(source):
            return False
        with source._lock:  # type: ignore[attr-defined]
            if not _owner_context_is_current(source):
                return False
            prepared = source._prepared_challenge  # type: ignore[attr-defined]
            memory_owner = source._memory_owner  # type: ignore[attr-defined]
        currentness = prepared.live_currentness
        with currentness._lock:
            if currentness._state != "revoked":
                return False
        if memory_owner is not None:
            with memory_owner._lock:
                if memory_owner._state != "revoked":
                    return False
        return True
    except BaseException:
        return False


__all__: tuple[str, ...] = ()
