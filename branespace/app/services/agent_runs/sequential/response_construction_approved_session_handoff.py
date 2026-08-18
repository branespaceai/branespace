"""Caller-retained publication of one exact approved selected-v2 continuation."""

from __future__ import annotations

from os import getpid
from pathlib import Path
from threading import current_thread, get_ident

from branespace.app.services.agent_runs.sequential.response_construction_initial_challenge_memory import (
    _require_exact_initial_memory_owner,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_custody import (
    SequentialRunResponseConstructionChallengeTokenCustody,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)

from . import response_construction_approval_abandon as _approval_abandon

_complete_prepared_local_http_response_construction_approval_abandon = (
    _approval_abandon._complete_prepared_local_http_response_construction_approval_abandon
)
_complete_prepared_response_construction_approval_abandon = (
    _approval_abandon._complete_prepared_response_construction_approval_abandon
)


def _owner_context_is_current(owner: object) -> bool:
    return (
        getpid() == owner._owner_process_id  # type: ignore[attr-defined]
        and current_thread() is owner._owner_thread  # type: ignore[attr-defined]
        and get_ident() == owner._owner_thread_id  # type: ignore[attr-defined]
    )


def _borrow_prepared_response_construction_approval_source(
    source: object,
    *,
    destination: object,
) -> tuple[object, ...] | None:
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
            return None
        with source._lock:
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return None
            if source._state not in {"ready", "presenting", "approved_published"}:
                return None
            if source._approval_destination not in {None, destination}:
                return None
            seal = source._approval_seal
            if seal is None:
                seal = object()
                source._approval_seal = seal
            source._approval_destination = destination
            with destination._lock:
                if not _owner_context_is_current(destination):
                    return None
                if destination._state == "new":
                    destination._source = source
                    destination._source_seal = seal
                    destination._state = "bound"
                elif (
                    destination._state
                    not in {"bound", "deposited", "published", "claimed_for_session"}
                    or destination._source is not source
                    or destination._source_seal is not seal
                ):
                    return None
                published = destination._state in {"published", "claimed_for_session"}
            if source._state == "ready":
                source._state = "presenting"
            return (
                source._app_home,
                source._prepared_challenge,
                source._binding,
                source._authority_scope,
                source._computer_policy,
                source._computer_limits,
                source._memory_owner,
                source._presenter_decision,
                published,
            )
    except BaseException:
        return None


def _borrow_prepared_local_http_response_construction_approval_source(
    source: object,
    *,
    destination: object,
) -> tuple[object, ...] | None:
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
            return None
        with source._lock:
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return None
            if source._state not in {"ready", "verifying_approval", "approved_published"}:
                return None
            if source._approval_destination not in {None, destination}:
                return None
            seal = source._approval_seal
            if seal is None:
                seal = object()
                source._approval_seal = seal
            source._approval_destination = destination
            with destination._lock:
                if not _owner_context_is_current(destination):
                    return None
                if destination._state == "new":
                    destination._source = source
                    destination._source_seal = seal
                    destination._state = "bound"
                elif (
                    destination._state
                    not in {"bound", "deposited", "published", "claimed_for_session"}
                    or destination._source is not source
                    or destination._source_seal is not seal
                ):
                    return None
                published = destination._state in {"published", "claimed_for_session"}
            if source._state == "ready":
                source._state = "verifying_approval"
            return (
                source._app_home,
                source._prepare_result,
                source._prepared_challenge,
                source._binding,
                source._authority_scope,
                source._computer_policy,
                source._computer_limits,
                source._memory_owner,
                published,
            )
    except BaseException:
        return None


def _record_prepared_response_construction_presenter_decision(
    source: object,
    *,
    destination: object,
    approved: bool,
) -> bool:
    try:
        from .response_construction_initial_challenge_contracts import (
            ApprovedSequentialRunResponseConstructionInitialChallenge,
            PreparedLocalCliSequentialResponseConstructionRun,
        )

        if (
            type(source) is not PreparedLocalCliSequentialResponseConstructionRun
            or type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or type(approved) is not bool
            or not _owner_context_is_current(source)
            or not _owner_context_is_current(destination)
        ):
            return False
        with source._lock:
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return False
            if (
                source._state != "presenting"
                or source._approval_destination is not destination
                or source._presenter_decision not in {None, approved}
            ):
                return False
            source._presenter_decision = approved
            return True
    except BaseException:
        return False


def _deposit_approved_response_construction_session_handoff(
    source: object,
    *,
    destination: object,
    challenge: object,
) -> bool:
    try:
        from .response_construction_initial_challenge_contracts import (
            ApprovedSequentialRunResponseConstructionInitialChallenge,
            PreparedLocalCliSequentialResponseConstructionRun,
        )

        if (
            type(source) is not PreparedLocalCliSequentialResponseConstructionRun
            or type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
            or challenge.state is not SequentialRunSupervisedChallengeState.APPROVED
            or not _owner_context_is_current(source)
            or not _owner_context_is_current(destination)
        ):
            return False
        with source._lock:
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return False
            prepared = source._prepared_challenge
            token = prepared.token_custody
            currentness = prepared.live_currentness
            prepare_result = source._prepare_result
            if (
                source._state not in {"presenting", "approved_published"}
                or source._approval_destination is not destination
                or type(token) is not SequentialRunResponseConstructionChallengeTokenCustody
                or type(currentness)
                is not SequentialRunResponseConstructionInitialCurrentnessCustody
                or not isinstance(source._app_home, Path)
            ):
                return False
            token.validate_snapshot(challenge)
            currentness._require_exact_initial_inputs(
                prepare_result=prepare_result,
                binding=source._binding,
                authority_scope=source._authority_scope,
                computer_policy=source._computer_policy,
                computer_limits=source._computer_limits,
            )
            if (
                _require_exact_initial_memory_owner(
                    binding=source._binding,
                    authority_scope=source._authority_scope,
                    prepare_result=prepare_result,
                    memory_owner=source._memory_owner,
                )
                is not source._memory_owner
            ):
                return False
            values = (
                ("_app_home", source._app_home),
                ("_challenge", challenge),
                ("_token_custody", token),
                ("_currentness", currentness),
                ("_binding", source._binding),
                ("_authority_scope", source._authority_scope),
                ("_computer_policy", source._computer_policy),
                ("_computer_limits", source._computer_limits),
                ("_memory_owner", source._memory_owner),
            )
            with destination._lock:
                if not _owner_context_is_current(destination):
                    return False
                if (
                    destination._state
                    not in {"bound", "deposited", "published", "claimed_for_session"}
                    or destination._source is not source
                    or destination._source_seal is not source._approval_seal
                ):
                    return False
                for name, value in values:
                    retained = getattr(destination, name)
                    if retained is not None and (
                        (name == "_challenge" and retained != value)
                        or (name != "_challenge" and retained is not value)
                    ):
                        return False
                    if retained is None:
                        setattr(destination, name, value)
                if destination._state == "bound":
                    destination._state = "deposited"
                return True
    except BaseException:
        return False


def _deposit_approved_local_http_response_construction_session_handoff(
    source: object,
    *,
    destination: object,
    challenge: object,
) -> bool:
    try:
        from .response_construction_initial_challenge_contracts import (
            ApprovedSequentialRunResponseConstructionInitialChallenge,
            PreparedLocalHttpSequentialResponseConstructionRun,
        )

        if (
            type(source) is not PreparedLocalHttpSequentialResponseConstructionRun
            or type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
            or challenge.state is not SequentialRunSupervisedChallengeState.APPROVED
            or not _owner_context_is_current(source)
            or not _owner_context_is_current(destination)
        ):
            return False
        with source._lock:
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return False
            prepared = source._prepared_challenge
            token = prepared.token_custody
            currentness = prepared.live_currentness
            prepare_result = source._prepare_result
            if (
                source._state not in {"verifying_approval", "approved_published"}
                or source._approval_destination is not destination
                or type(token) is not SequentialRunResponseConstructionChallengeTokenCustody
                or type(currentness)
                is not SequentialRunResponseConstructionInitialCurrentnessCustody
                or not isinstance(source._app_home, Path)
            ):
                return False
            token.validate_snapshot(challenge)
            currentness._require_exact_initial_inputs(
                prepare_result=prepare_result,
                binding=source._binding,
                authority_scope=source._authority_scope,
                computer_policy=source._computer_policy,
                computer_limits=source._computer_limits,
            )
            if (
                _require_exact_initial_memory_owner(
                    binding=source._binding,
                    authority_scope=source._authority_scope,
                    prepare_result=prepare_result,
                    memory_owner=source._memory_owner,
                )
                is not source._memory_owner
            ):
                return False
            values = (
                ("_app_home", source._app_home),
                ("_challenge", challenge),
                ("_token_custody", token),
                ("_currentness", currentness),
                ("_binding", source._binding),
                ("_authority_scope", source._authority_scope),
                ("_computer_policy", source._computer_policy),
                ("_computer_limits", source._computer_limits),
                ("_memory_owner", source._memory_owner),
            )
            with destination._lock:
                if not _owner_context_is_current(destination):
                    return False
                if (
                    destination._state
                    not in {"bound", "deposited", "published", "claimed_for_session"}
                    or destination._source is not source
                    or destination._source_seal is not source._approval_seal
                ):
                    return False
                for name, value in values:
                    retained = getattr(destination, name)
                    if retained is not None and (
                        (name == "_challenge" and retained != value)
                        or (name != "_challenge" and retained is not value)
                    ):
                        return False
                    if retained is None:
                        setattr(destination, name, value)
                if destination._state == "bound":
                    destination._state = "deposited"
                return True
    except BaseException:
        return False


def _publish_approved_response_construction_session_handoff(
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
        with source._lock:
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return False
            if (
                source._state not in {"presenting", "approved_published"}
                or source._approval_destination is not destination
            ):
                return False
            with destination._lock:
                if not _owner_context_is_current(destination):
                    return False
                if (
                    destination._state not in {"deposited", "published", "claimed_for_session"}
                    or destination._source is not source
                    or destination._source_seal is not source._approval_seal
                ):
                    return False
                currentness = destination._currentness
        if not _transition_currentness_to_approved(currentness):
            return False
        with source._lock, destination._lock:
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return False
            if (
                source._approval_destination is not destination
                or destination._source is not source
                or destination._currentness is not currentness
                or destination._state not in {"deposited", "published", "claimed_for_session"}
            ):
                return False
            if destination._state == "deposited":
                destination._state = "published"
            source._state = "approved_published"
            return True
    except BaseException:
        return False


def _publish_approved_local_http_response_construction_session_handoff(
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
        with source._lock:
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return False
            if (
                source._state not in {"verifying_approval", "approved_published"}
                or source._approval_destination is not destination
            ):
                return False
            with destination._lock:
                if not _owner_context_is_current(destination):
                    return False
                if (
                    destination._state not in {"deposited", "published", "claimed_for_session"}
                    or destination._source is not source
                    or destination._source_seal is not source._approval_seal
                ):
                    return False
                currentness = destination._currentness
        if not _transition_currentness_to_approved(currentness):
            return False
        with source._lock, destination._lock:
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return False
            if (
                source._approval_destination is not destination
                or destination._source is not source
                or destination._currentness is not currentness
                or destination._state not in {"deposited", "published", "claimed_for_session"}
            ):
                return False
            if destination._state == "deposited":
                destination._state = "published"
            source._state = "approved_published"
            return True
    except BaseException:
        return False


def _claim_approved_response_construction_for_session_initialization(
    destination: object,
    *,
    handoff: object,
) -> tuple[object, ...] | None:
    try:
        from .response_construction_initial_challenge_contracts import (
            ApprovedSequentialRunResponseConstructionInitialChallenge,
        )
        from .response_construction_session_cleanup import (
            SequentialResponseConstructionSessionInitializationHandoff,
        )

        if (
            type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff
            or not _owner_context_is_current(destination)
            or not handoff._require_approved_destination_for_claim(destination)
        ):
            return None
        with destination._lock:
            if not _owner_context_is_current(destination):
                return None
            if destination._state not in {"published", "claimed_for_session"} or (
                destination._session_handoff is not None
                and destination._session_handoff is not handoff
            ):
                return None
            claimed = (
                destination._app_home,
                destination._challenge,
                destination._token_custody,
                destination._currentness,
                destination._binding,
                destination._authority_scope,
                destination._computer_policy,
                destination._computer_limits,
                destination._memory_owner,
            )
            if any(value is None for value in claimed[:-1]):
                return None
            destination._session_handoff = handoff
            destination._state = "claimed_for_session"
            return claimed
    except BaseException:
        return None


def _acknowledge_approved_response_construction_session_handoff(
    destination: object,
    *,
    handoff: object,
    live: object,
    cleanup: object,
) -> bool:
    """Scrub approval authority only after the session destination proves custody."""

    try:
        from .response_construction_consumed_live import (
            SequentialRunResponseConstructionConsumedLiveCustody,
        )
        from .response_construction_initial_challenge_contracts import (
            ApprovedSequentialRunResponseConstructionInitialChallenge,
        )
        from .response_construction_session_cleanup import (
            SequentialResponseConstructionSessionInitializationHandoff,
            SequentialRunResponseConstructionSessionCleanupCustody,
        )

        if (
            type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff
            or type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(cleanup) is not SequentialRunResponseConstructionSessionCleanupCustody
            or not _owner_context_is_current(destination)
            or not handoff._require_approved_destination_ack(
                destination=destination,
                live=live,
                cleanup=cleanup,
            )
        ):
            return False
        with destination._lock:
            if not _owner_context_is_current(destination):
                return False
            if destination._state == "acknowledged":
                _scrub_destination(destination)
                return True
            if (
                destination._state not in {"claimed_for_session", "acknowledging"}
                or destination._session_handoff is not handoff
                or destination._source is None
                or destination._source_seal is None
            ):
                return False
            source = destination._source
            source_seal = destination._source_seal
            destination._state = "acknowledging"
        if not _acknowledge_prepared_response_construction_session_transfer(
            source,
            destination=destination,
            source_seal=source_seal,
        ):
            return False
        with destination._lock:
            if not _owner_context_is_current(destination):
                return False
            if destination._state == "acknowledged":
                return True
            if (
                destination._state != "acknowledging"
                or destination._source is not source
                or destination._source_seal is not source_seal
                or destination._session_handoff is not handoff
            ):
                return False
            destination._state = "acknowledged"
            _scrub_destination(destination)
            return True
    except BaseException:
        return False


def _acknowledge_prepared_response_construction_session_transfer(
    source: object,
    *,
    destination: object,
    source_seal: object,
) -> bool:
    try:
        from .response_construction_initial_challenge_contracts import (
            ApprovedSequentialRunResponseConstructionInitialChallenge,
            PreparedLocalCliSequentialResponseConstructionRun,
            PreparedLocalHttpSequentialResponseConstructionRun,
        )

        source_type = type(source)
        if (
            source_type is not PreparedLocalCliSequentialResponseConstructionRun
            and source_type is not PreparedLocalHttpSequentialResponseConstructionRun
        ) or (
            type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or not _owner_context_is_current(source)
            or not _owner_context_is_current(destination)
        ):
            return False
        with source._lock:
            if not (_owner_context_is_current(source) and _owner_context_is_current(destination)):
                return False
            if source._state == "acknowledged":
                if source._approval_seal is not source_seal:
                    return False
                _scrub_source(source)
                return True
            if (
                source._state not in {"approved_published", "acknowledging_session"}
                or source._approval_destination is not destination
                or source._approval_seal is not source_seal
            ):
                return False
            source._state = "acknowledging_session"
            source._state = "acknowledged"
            _scrub_source(source)
            return True
    except BaseException:
        return False


def _transition_currentness_to_approved(currentness: object) -> bool:
    try:
        if type(currentness) is not SequentialRunResponseConstructionInitialCurrentnessCustody:
            return False
        with currentness._lock:
            if (
                get_ident() != currentness._owner_thread_id
                or currentness._state != "ready"
                or currentness._prepared_owner_claimed not in {"prepared", "approved"}
            ):
                return False
            currentness._prepared_owner_claimed = "approved"
            return True
    except BaseException:
        return False


def _scrub_source(source: object) -> None:
    from .response_construction_initial_challenge_contracts import (
        PreparedLocalHttpSequentialResponseConstructionRun,
    )

    source._app_home = None
    source._prepare_result = None
    source._prepared_challenge = None
    source._binding = None
    source._authority_scope = None
    source._computer_policy = None
    source._computer_limits = None
    source._memory_owner = None
    source._presenter_decision = None
    source._approval_destination = None
    if type(source) is PreparedLocalHttpSequentialResponseConstructionRun:
        source._registration_source = None


def _scrub_destination(destination: object) -> None:
    destination._app_home = None
    destination._challenge = None
    destination._token_custody = None
    destination._currentness = None
    destination._binding = None
    destination._authority_scope = None
    destination._computer_policy = None
    destination._computer_limits = None
    destination._memory_owner = None
    destination._source = None
    destination._source_seal = None
    destination._session_handoff = None


__all__: tuple[str, ...] = ()
