"""Opaque retry custody for a failed selected-v2 post-transfer session tail."""

from __future__ import annotations

from contextlib import suppress
from os import getpid
from pathlib import Path
from threading import RLock, current_thread, get_ident
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_failure_cleanup import (
    _deposit_live_computer_challenge_transition_from_source as _deposit_live_computer_challenge_transition_from_source,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_failure_cleanup import (
    _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    _settle_pre_lifecycle_session_abandon,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_failure_cleanup import (
    _session_initialization_handoff_owns_live_transition as _session_initialization_handoff_owns_live_transition,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_terminal_projection import (
    _require_live_matches_terminal_candidate,
    _SequentialResponseConstructionSessionTerminalProjectionCustody,
)
from branespace.app.services.computer_executions.live_challenge_owners import (
    LiveComputerChallengeOwnerTransitionCustody,
    release_live_computer_challenge_owner,
    revoke_live_computer_challenge_owner,
)

_CLEANUP_GUARD = object()
_CLEANUP_UNAVAILABLE = "selected v2 session cleanup custody is unavailable."


class SequentialResponseConstructionSessionInitializationHandoff:
    __slots__ = (
        "_approved_destination",
        "_challenge_id",
        "_cleanup",
        "_live",
        "_lock",
        "_initialized_ack_seal",
        "_owner_thread_id",
        "_owner_process_id",
        "_owner_thread",
        "_pre_live_recovery",
        "_pre_live_lineage_receipt",
        "_state",
        "_terminal_projection",
        "_terminal_result",
        "_transition",
    )
    __hash__ = None

    def __init__(self) -> None:
        self._approved_destination = None
        self._challenge_id = None
        self._live = None
        self._initialized_ack_seal = object()
        self._cleanup = None
        self._transition = None
        self._terminal_projection = None
        self._terminal_result = None
        self._pre_live_recovery = None
        self._pre_live_lineage_receipt = None
        self._owner_thread_id = get_ident()
        self._owner_process_id = getpid()
        self._owner_thread = current_thread()
        self._lock = RLock()
        self._state = "new"

    def claim_initialized(self) -> SequentialRunResponseConstructionConsumedLiveCustody:
        self._require_thread()
        with self._lock:
            if (
                self._state not in {"published_initialized", "claimed_initialized"}
                or type(self._live) is not SequentialRunResponseConstructionConsumedLiveCustody
                or type(self._cleanup) is not SequentialRunResponseConstructionSessionCleanupCustody
            ):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            if self._state == "published_initialized":
                self._state = "claimed_initialized"
            return self._live

    def acknowledge_initialized(
        self,
        live: SequentialRunResponseConstructionConsumedLiveCustody,
    ) -> None:
        from .response_construction_session_terminal_projection import (
            _acknowledge_initialized_session_handoff,
        )

        _acknowledge_initialized_session_handoff(self, live=live)

    def claim_cleanup_required(
        self,
    ) -> (
        SequentialRunResponseConstructionSessionCleanupCustody
        | _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
    ):
        self._require_thread()
        with self._lock:
            recovery_required = self._state == "published_cleanup_recovery_required"
        if recovery_required:
            from .response_construction_session_failure_cleanup import (
                _reconcile_pre_live_session_cleanup,
            )

            if not _reconcile_pre_live_session_cleanup(self):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        with self._lock:
            if self._state not in {
                "published_cleanup_required",
                "claimed_cleanup_required",
                "cleanup_adopted",
                "terminal_projection_claimed",
            } or type(self._cleanup) not in {
                SequentialRunResponseConstructionSessionCleanupCustody,
                _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
            }:
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            if self._state == "published_cleanup_required":
                self._state = "claimed_cleanup_required"
            return self._cleanup

    def acknowledge_cleanup_required(
        self,
        cleanup: (
            SequentialRunResponseConstructionSessionCleanupCustody
            | _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
        ),
    ) -> None:
        self._require_thread()
        with self._lock:
            if self._state in {"cleanup_adopted", "terminal_projection_claimed"}:
                if cleanup is self._cleanup:
                    return
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            if self._state != "claimed_cleanup_required" or cleanup is not self._cleanup:
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            self._state = "cleanup_adopted"

    def claim_cleanup_terminal_projection(self):
        self._require_thread()
        from .response_construction_session_terminal_projection import (
            _claim_session_cleanup_terminal_projection,
        )

        return _claim_session_cleanup_terminal_projection(self)

    def acknowledge_cleanup_terminal_projection(self, result: object) -> None:
        self._require_thread()
        from .response_construction_session_terminal_projection import (
            _acknowledge_session_cleanup_terminal_projection,
        )

        _acknowledge_session_cleanup_terminal_projection(self, result=result)

    def settle_pre_lifecycle_abandon(self) -> bool:
        """Retry exact approval/transition cleanup before a lifecycle is proved."""

        self._require_thread()
        settled = _settle_pre_lifecycle_session_abandon(self)
        if not settled:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        return True

    def _bind_approved_destination(self, destination: object) -> None:
        from .response_construction_initial_challenge_contracts import (
            ApprovedSequentialRunResponseConstructionInitialChallenge,
        )

        self._require_thread()
        with self._lock:
            if type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge:
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            if self._state == "new":
                self._approved_destination = destination
                self._state = "approved_bound"
                return
            if self._approved_destination is not destination or self._state not in {
                "approved_bound",
                "bound",
                "deposited",
                "published_initialized",
                "claimed_initialized",
                "published_cleanup_required",
                "claimed_cleanup_required",
                "cleanup_adopted",
                "terminal_projection_claimed",
            }:
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None

    def _require_approved_destination_for_claim(self, destination: object) -> bool:
        self._require_thread()
        with self._lock:
            return self._approved_destination is destination and self._state in {
                "approved_bound",
                "bound",
                "deposited",
                "published_initialized",
                "claimed_initialized",
                "published_cleanup_required",
                "claimed_cleanup_required",
                "cleanup_adopted",
                "terminal_projection_claimed",
            }

    def _require_approved_destination_ack(
        self,
        *,
        destination: object,
        live: object,
        cleanup: object,
    ) -> bool:
        self._require_thread()
        with self._lock:
            return (
                destination is self._approved_destination
                and live is self._live
                and cleanup is self._cleanup
                and self._state
                in {
                    "claimed_initialized",
                    "claimed_cleanup_required",
                    "cleanup_adopted",
                    "terminal_projection_claimed",
                }
            )

    def _bind(self, *, challenge_id: str) -> None:
        self._require_thread()
        with self._lock:
            if (
                self._state != "approved_bound"
                or self._approved_destination is None
                or type(challenge_id) is not str
                or not challenge_id
            ):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            self._challenge_id = challenge_id
            self._state = "bound"

    def _bind_lifecycle_candidate(
        self,
        *,
        challenge_id: str,
        invocation_id: str,
        job_id: str,
        run_id: str,
        delegation_id: str,
        memory_mode: str,
    ) -> None:
        from .response_construction_session_terminal_projection import (
            _bind_session_terminal_candidate,
        )

        _bind_session_terminal_candidate(
            self,
            challenge_id=challenge_id,
            invocation_id=invocation_id,
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            memory_mode=memory_mode,
        )

    def _mark_lifecycle_committed(self) -> None:
        from .response_construction_session_terminal_projection import (
            _mark_session_terminal_candidate_committed,
        )

        _mark_session_terminal_candidate_committed(self)

    def _lifecycle_is_committed(self) -> bool:
        from .response_construction_session_terminal_projection import (
            _session_terminal_candidate_is_committed,
        )

        return _session_terminal_candidate_is_committed(self)

    def _claim_terminal_projection_source(
        self,
    ) -> _SequentialResponseConstructionSessionTerminalProjectionCustody:
        from .response_construction_session_terminal_projection import (
            _claim_session_terminal_candidate_source,
        )

        return _claim_session_terminal_candidate_source(self)

    def _deposit_live_transition_from_source(
        self,
        transition: LiveComputerChallengeOwnerTransitionCustody,
    ) -> bool:
        self._require_thread()
        with self._lock:
            if (
                self._state != "bound"
                or type(transition) is not LiveComputerChallengeOwnerTransitionCustody
            ):
                return False
            if self._transition is None:
                self._transition = transition
            return self._transition is transition

    def _owns_live_transition(
        self,
        transition: LiveComputerChallengeOwnerTransitionCustody,
    ) -> bool:
        self._require_thread()
        with self._lock:
            return self._transition is transition

    def _claim_live_transition(self) -> LiveComputerChallengeOwnerTransitionCustody:
        self._require_thread()
        with self._lock:
            if type(self._transition) is not LiveComputerChallengeOwnerTransitionCustody:
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            return self._transition

    def _release_live_transition_after_failure(self) -> None:
        self._require_thread()
        with self._lock:
            transition = self._transition
        if transition is None:
            return
        transition.release()
        with self._lock:
            if self._transition is transition:
                self._transition = None

    def _deposit(
        self,
        *,
        live: SequentialRunResponseConstructionConsumedLiveCustody,
        cleanup: SequentialRunResponseConstructionSessionCleanupCustody,
    ) -> None:
        from .response_construction_session_terminal_projection import (
            _deposit_session_live_cleanup,
        )

        _deposit_session_live_cleanup(self, live=live, cleanup=cleanup)

    def _deposit_pre_live_cleanup(
        self,
        *,
        cleanup: _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    ) -> None:
        from .response_construction_session_failure_cleanup import (
            _deposit_pre_live_session_cleanup,
        )

        _deposit_pre_live_session_cleanup(self, cleanup=cleanup)

    def _clear_pre_live_cleanup_transition(self, transition: object) -> None:
        self._require_thread()
        with self._lock:
            if self._transition is transition:
                self._transition = None

    def _publish_initialized(self) -> None:
        self._require_thread()
        with self._lock:
            if self._state != "deposited":
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            self._state = "published_initialized"
            self._pre_live_recovery = None
            self._pre_live_lineage_receipt = None

    def _publish_cleanup_required(self) -> None:
        self._require_thread()
        with self._lock:
            if self._state not in {
                "deposited",
                "published_initialized",
                "published_cleanup_required",
            }:
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            self._state = "published_cleanup_required"
            self._pre_live_recovery = None
            if (
                type(self._cleanup)
                is not _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
            ):
                self._pre_live_lineage_receipt = None

    def _scrub_terminal_acknowledgement(self) -> None:
        from .response_construction_session_handoff_scrub import (
            _scrub_terminal_acknowledged_handoff,
        )

        _scrub_terminal_acknowledged_handoff(self)

    def _scrub_initialized_acknowledgement(self) -> None:
        from .response_construction_session_handoff_scrub import (
            _scrub_initialized_acknowledged_handoff,
        )

        _scrub_initialized_acknowledged_handoff(self)

    def _scrub_abandoned(self) -> None:
        from .response_construction_session_handoff_scrub import _scrub_abandoned_handoff

        _scrub_abandoned_handoff(self)

    def _require_thread(self) -> None:
        if (
            getpid() != self._owner_process_id
            or current_thread() is not self._owner_thread
            or get_ident() != self._owner_thread_id
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __getstate__(self) -> NoReturn:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 session initialization handoff material=redacted>"


class SequentialRunResponseConstructionSessionCleanupCustody:
    """Retry exact registry or local tail cleanup until every owner is proven clear."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_challenge_id",
        "_completed_for_initialized_handoff",
        "_currentness",
        "_currentness_detach_complete",
        "_initialization_ack_seal",
        "_lineage",
        "_live",
        "_lock",
        "_owner_thread_id",
        "_owner_process_id",
        "_owner_thread",
        "_physical_resource_lock_id",
        "_registry_owned",
        "_resource_quarantined",
        "_settled",
        "_terminal_projection",
        "_transition",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        authority_scope: str,
        physical_resource_lock_id: str,
        challenge_id: str,
        currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
        live: SequentialRunResponseConstructionConsumedLiveCustody,
        terminal_projection: _SequentialResponseConstructionSessionTerminalProjectionCustody,
        transition: LiveComputerChallengeOwnerTransitionCustody | None,
        registry_owned: bool,
    ) -> None:
        if (
            _guard is not _CLEANUP_GUARD
            or not isinstance(app_home, Path)
            or any(
                type(value) is not str or not value
                for value in (authority_scope, physical_resource_lock_id, challenge_id)
            )
            or type(currentness) is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(terminal_projection)
            is not _SequentialResponseConstructionSessionTerminalProjectionCustody
            or not _require_live_matches_terminal_candidate(
                terminal_projection,
                live=live,
            )
            or (
                transition is not None
                and type(transition) is not LiveComputerChallengeOwnerTransitionCustody
            )
            or type(registry_owned) is not bool
        ):
            del (
                app_home,
                authority_scope,
                physical_resource_lock_id,
                challenge_id,
                currentness,
                live,
                terminal_projection,
                transition,
                registry_owned,
            )
            raise TypeError(_CLEANUP_UNAVAILABLE) from None
        self._app_home = app_home
        self._authority_scope = authority_scope
        self._physical_resource_lock_id = physical_resource_lock_id
        self._challenge_id = challenge_id
        self._currentness = currentness
        self._live = live
        self._terminal_projection = terminal_projection
        self._transition = transition
        self._initialization_ack_seal = None
        self._lineage = (
            "active",
            app_home,
            authority_scope,
            physical_resource_lock_id,
            challenge_id,
            currentness,
            live,
            terminal_projection,
            transition,
            None,
        )
        self._registry_owned = registry_owned
        self._resource_quarantined = False
        self._currentness_detach_complete = False
        self._completed_for_initialized_handoff = False
        self._owner_thread_id = get_ident()
        self._owner_process_id = getpid()
        self._owner_thread = current_thread()
        self._lock = RLock()
        self._settled = False

    def _settle(self) -> bool:
        """Return false while exact retry authority must remain retained."""

        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._settled:
                if self._completed_for_initialized_handoff:
                    raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
                self._scrub_settled_cleanup_aliases()
                return True
            transition = self._transition
            live = self._live
            currentness = self._currentness
            registry_owned = self._registry_owned
        transition_cleared = transition is None
        if transition is not None:
            try:
                transition.release()
            except BaseException:
                pass
            else:
                transition_cleared = True
        if live is None:
            from .response_construction_session_terminal_projection import (
                _settle_post_live_cleanup_without_live,
            )

            return _settle_post_live_cleanup_without_live(
                self,
                transition=transition,
                transition_cleared=transition_cleared,
            )
        registry_attempt_failed = False
        if registry_owned:
            try:
                revoke_live_computer_challenge_owner(
                    app_home=self._app_home,
                    authority_scope=self._authority_scope,
                    physical_resource_lock_id=self._physical_resource_lock_id,
                    challenge_id=self._challenge_id,
                    profile="sequential",
                )
            except BaseException:
                registry_attempt_failed = True
        # The exact entry may already have been popped before an asynchronous
        # failure reached the session tail.  Always try the concrete delegate
        # independently; its destructive cleanup is idempotent.
        if not registry_attempt_failed:
            with suppress(BaseException):
                live._revoke_after_execution()
        with live._lock:
            live_terminal = live._state == "revoked"
            resource_quarantined = live._resource_quarantined
        live_cleared = False
        if live_terminal:
            try:
                with currentness._lock:
                    delegate = currentness._transferred_cleanup_delegate
                    live_cleared = delegate is None or delegate is live
                    if live_cleared:
                        currentness._transferred_cleanup_delegate = None
                        currentness._state = "revoked"
            except BaseException:
                live_cleared = False
        if live_cleared and registry_owned:
            try:
                # If the first registry attempt left an exact
                # revocation-pending entry, this proof-bearing retry clears it.
                # A missing entry is already terminal and is a no-op.
                revoke_live_computer_challenge_owner(
                    app_home=self._app_home,
                    authority_scope=self._authority_scope,
                    physical_resource_lock_id=self._physical_resource_lock_id,
                    challenge_id=self._challenge_id,
                    profile="sequential",
                )
            except BaseException:
                live_cleared = False
        with self._lock:
            if transition_cleared and self._transition is transition:
                self._transition = None
            if live_cleared and self._live is live and self._currentness is currentness:
                self._resource_quarantined = resource_quarantined
                self._live = None
                self._currentness = None
                self._registry_owned = False
            if self._transition is None and self._live is None:
                self._terminal_projection._complete_cleanup(
                    resource_quarantined=self._resource_quarantined,
                )
                self._settled = True
                self._scrub_settled_cleanup_aliases()
                return True
            return False

    def _complete_initialized_handoff(self) -> None:
        """Release/detach only after the next exact destination retained live."""

        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._completed_for_initialized_handoff:
                self._settled = True
                self._scrub_completed_handoff_aliases()
                return
            if (
                get_ident() != self._owner_thread_id
                or self._settled
                or self._live is None
                or self._currentness is None
            ):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            live = self._live
            currentness = self._currentness
            registry_owned = self._registry_owned
            transition = self._transition
            app_home = self._app_home
            authority_scope = self._authority_scope
            physical_resource_lock_id = self._physical_resource_lock_id
            challenge_id = self._challenge_id
        if registry_owned:
            release_live_computer_challenge_owner(
                app_home=app_home,
                authority_scope=authority_scope,
                physical_resource_lock_id=physical_resource_lock_id,
                challenge_id=challenge_id,
                profile="sequential",
            )
            with self._lock:
                self._registry_owned = False
        if transition is not None:
            transition.release()
            with self._lock:
                if self._transition is transition:
                    self._transition = None
        with self._lock:
            detach_complete = self._currentness_detach_complete
        if not detach_complete:
            _detach_initialized_handoff_currentness_delegate(
                currentness=currentness,
                live=live,
            )
            with self._lock:
                if self._currentness is currentness and self._live is live:
                    self._currentness_detach_complete = True
        with self._lock:
            if (
                self._registry_owned
                or self._transition is not None
                or not self._currentness_detach_complete
                or self._currentness is not currentness
                or self._live is not live
            ):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            self._completed_for_initialized_handoff = True
            self._settled = True
        self._scrub_completed_handoff_aliases()

    def _scrub_completed_handoff_aliases(self) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if not self._completed_for_initialized_handoff:
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            self._live = None
            self._currentness = None
            if self._terminal_projection is not None:
                self._terminal_projection._discard_initialized()
                self._terminal_projection = None
            self._clear_identity()
            self._initialization_ack_seal = None
            self._lineage = None

    def _scrub_settled_cleanup_aliases(self) -> None:
        from .response_construction_session_cleanup_lineage import (
            _scrub_settled_full_cleanup_aliases,
        )

        _scrub_settled_full_cleanup_aliases(self)

    def _claim_terminal_projection(self):
        from .response_construction_session_terminal_projection import (
            _claim_post_live_cleanup_terminal_projection,
        )

        return _claim_post_live_cleanup_terminal_projection(self)

    def _acknowledge_terminal_projection(self, result: object) -> None:
        from .response_construction_session_terminal_projection import (
            _acknowledge_post_live_cleanup_terminal_projection,
        )

        _acknowledge_post_live_cleanup_terminal_projection(self, result=result)

    def _clear_identity(self) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if not (self._settled or self._completed_for_initialized_handoff):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            self._app_home = None
            self._authority_scope = None
            self._physical_resource_lock_id = None
            self._challenge_id = None

    def _require_thread(self) -> None:
        if (
            getpid() != self._owner_process_id
            or current_thread() is not self._owner_thread
            or get_ident() != self._owner_thread_id
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __getstate__(self) -> NoReturn:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 session cleanup custody token=redacted>"


from . import response_construction_session_cleanup_assembly as _assembly  # noqa: E402

_detach_initialized_handoff_currentness_delegate = (
    _assembly._detach_initialized_handoff_currentness_delegate
)
_authoritative_session_initialization_publication_state = (
    _assembly._authoritative_session_initialization_publication_state
)
_recover_prior_session_initialization_publication_state = (
    _assembly._recover_prior_session_initialization_publication_state
)
_mint_sequential_response_construction_session_cleanup_custody = (
    _assembly._mint_sequential_response_construction_session_cleanup_custody
)
_settle_sequential_response_construction_session_cleanup = (
    _assembly._settle_sequential_response_construction_session_cleanup
)


__all__: tuple[str, ...] = ()
