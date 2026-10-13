from __future__ import annotations

import inspect
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.session import (
    cleanup_assembly as cleanup_assembly,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    consumed_live as consumed_live,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    failure_cleanup as failure_cleanup,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    initialization as session_service,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    terminal_projection as terminal_projection,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
    _settle_sequential_response_construction_session_cleanup,
)
from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
    _initialize_approved_sequential_response_construction_agent_session,
)
from branespace.app.services.computer_executions.custody import live_challenge_owners
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from tests.integration.agents.runs.response_construction.preparation.test_initial_challenge import (
    _arranged,
    _lifecycle_counts,
)
from tests.integration.agents.runs.response_construction.sessions.test_initialization import (
    _approved,
)


def _foreign_terminal_projection():
    return terminal_projection._mint_session_terminal_projection_candidate(
        challenge_id="foreign-challenge",
        invocation_id="foreign-invocation",
        job_id="foreign-job",
        run_id="foreign-run",
        delegation_id="foreign-delegation",
        memory_mode="disabled",
    )


def _foreign_live_transition():
    return live_challenge_owners.LiveComputerChallengeOwnerTransitionCustody(
        gate=live_challenge_owners._LiveComputerChallengeTransitionGate(),
        _guard=live_challenge_owners._OWNER_GUARD,
    )


def _foreign_live_identity():
    return consumed_live._SequentialRunResponseConstructionConsumedLiveIdentityFacts(
        _guard=consumed_live._CONSUMED_LIVE_GUARD,
        challenge_id="foreign-challenge",
        invocation_id="foreign-invocation",
        job_id="foreign-job",
        run_id="foreign-run",
        delegation_id="foreign-delegation",
        memory_mode="disabled",
        command_origin="local.cli",
    )


def _publication_state(handoff: object, destination: object):
    return cleanup_assembly._recover_prior_session_initialization_publication_state(
        handoff,
        destination=destination,
    )


class _RecoveryPublicationEntryInterrupt:
    def __init__(self, lock: object) -> None:
        self._lock = lock
        self._publication_entries = 0
        self.interrupted = False

    def __enter__(self):
        caller = sys._getframe(1)
        if caller.f_code is failure_cleanup._publish_pre_live_cleanup_recovery_required.__code__:
            self._publication_entries += 1
            if self._publication_entries == 2:
                self.interrupted = True
                raise KeyboardInterrupt
        self._lock.acquire()  # type: ignore[attr-defined]
        return self

    def __exit__(self, *_values: object) -> None:
        self._lock.release()  # type: ignore[attr-defined]

    def __getattr__(self, name: str):
        return getattr(self._lock, name)


class _FullCleanupPublicationEntryInterrupt:
    def __init__(self, lock: object) -> None:
        self._lock = lock
        self.interrupted = False

    def __enter__(self):
        caller = sys._getframe(1)
        publish = (
            SequentialResponseConstructionSessionInitializationHandoff._publish_cleanup_required
        )
        if not self.interrupted and caller.f_code is publish.__code__:
            self.interrupted = True
            raise KeyboardInterrupt
        self._lock.acquire()  # type: ignore[attr-defined]
        return self

    def __exit__(self, *_values: object) -> None:
        self._lock.release()  # type: ignore[attr-defined]

    def __getattr__(self, name: str):
        return getattr(self._lock, name)


class SequentialResponseConstructionSessionRecoveryEntryTests(unittest.TestCase):
    def test_initialized_retained_state_table_is_exact_and_repeatable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=arranged.postapproval_at,
            ):
                first = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
            self.assertEqual(first.state, "initialized")
            self.assertEqual(_publication_state(handoff, approved), "initialized")
            live = handoff._live
            cleanup = handoff._cleanup
            retained_terminal = handoff._terminal_projection
            retained_transition = handoff._transition
            retained_ack_seal = live._session_initialization_ack_seal
            with handoff._lock:
                handoff._terminal_result = object()
            self.assertIsNone(_publication_state(handoff, approved))
            foreign_result_retry = (
                _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
            )
            self.assertNotEqual(foreign_result_retry.state, "initialized")
            with handoff._lock:
                handoff._terminal_result = None
            with retained_terminal._lock:
                retained_terminal._result = object()
            self.assertIsNone(_publication_state(handoff, approved))
            with retained_terminal._lock:
                retained_terminal._result = None
                retained_terminal._state = "candidate"
            self.assertIsNone(_publication_state(handoff, approved))
            with retained_terminal._lock:
                retained_terminal._state = "committed"
            with handoff._lock:
                handoff._terminal_projection = _foreign_terminal_projection()
            self.assertIsNone(_publication_state(handoff, approved))
            foreign_retry = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )
            self.assertNotEqual(foreign_retry.state, "initialized")
            self.assertIs(handoff._live, live)
            self.assertIs(handoff._cleanup, cleanup)
            with handoff._lock:
                handoff._terminal_projection = retained_terminal
                handoff._transition = _foreign_live_transition()
            self.assertIsNone(_publication_state(handoff, approved))
            with handoff._lock:
                handoff._transition = retained_transition
            with live._lock:
                live._session_initialization_ack_seal = object()
            self.assertIsNone(_publication_state(handoff, approved))
            with live._lock:
                live._session_initialization_ack_seal = retained_ack_seal
            second = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )
            self.assertEqual(second.state, "initialized")
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=object(),
                )
            )
            live = handoff.claim_initialized()
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "initialized",
            )
            cleanup = live._session_tail_cleanup_backstop
            handoff.acknowledge_initialized(live)
            self.assertIsNone(handoff._terminal_result)
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))

    def test_pre_lifecycle_retained_state_table_remains_abandonable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
            handoff._bind_approved_destination(approved)
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            challenge = approved._challenge
            handoff._bind(challenge_id=challenge.challenge_id)
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "unavailable",
            )
            with handoff._lock:
                handoff._terminal_result = object()
            self.assertIsNone(_publication_state(handoff, approved))
            with handoff._lock:
                handoff._terminal_result = None
            handoff._bind_lifecycle_candidate(
                challenge_id=challenge.challenge_id,
                invocation_id=challenge.payload["invocation_id"],
                job_id="job",
                run_id="run",
                delegation_id="delegation",
                memory_mode=challenge.payload["memory_mode"],
            )
            self.assertEqual(handoff._pre_live_recovery._state, "new")
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "unavailable",
            )
            self.assertTrue(handoff.settle_pre_lifecycle_abandon())

    def test_bound_proof_reconciles_on_whole_initializer_retry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
            before = _lifecycle_counts(arranged.base.app_home)
            lock = _RecoveryPublicationEntryInterrupt(handoff._lock)
            handoff._lock = lock

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_mark_lifecycle_committed",
                    side_effect=KeyboardInterrupt,
                ),
                patch.object(
                    failure_cleanup,
                    "_deposit_pre_live_session_cleanup",
                    side_effect=KeyboardInterrupt,
                ),
            ):
                first = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )

            self.assertTrue(lock.interrupted)
            self.assertEqual(first.state, "cleanup_required")
            self.assertEqual(handoff._state, "published_cleanup_recovery_required")
            aggregate = handoff._pre_live_recovery
            record = aggregate._claim_record()
            after_first = _lifecycle_counts(arranged.base.app_home)
            self.assertEqual(after_first, tuple(value + 1 for value in before))
            retained_terminal = handoff._terminal_projection
            retained_transition = handoff._transition
            with handoff._lock:
                handoff._terminal_projection = _foreign_terminal_projection()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            foreign_retry = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )
            self.assertNotEqual(foreign_retry.state, "cleanup_required")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), after_first)
            self.assertIs(handoff._pre_live_recovery, aggregate)
            self.assertIs(aggregate._claim_record(), record)
            with handoff._lock:
                handoff._terminal_projection = retained_terminal
                handoff._transition = _foreign_live_transition()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._transition = retained_transition
            aggregate._terminal_projection = _foreign_terminal_projection()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            aggregate._terminal_projection = retained_terminal

            second = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )

            self.assertEqual(second.state, "cleanup_required")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), after_first)
            self.assertIs(aggregate._claim_record(), record)
            cleanup = handoff.claim_cleanup_required()
            self.assertIs(cleanup._commit_proof, record.commit_proof)
            retained_terminal = handoff._terminal_projection
            retained_transition = handoff._transition
            with handoff._lock:
                handoff._terminal_result = object()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._terminal_result = None
            with retained_terminal._lock:
                retained_phase = retained_terminal._state
                retained_terminal._state = "candidate"
            self.assertIsNone(_publication_state(handoff, approved))
            with retained_terminal._lock:
                retained_terminal._state = retained_phase
            with handoff._lock:
                handoff._terminal_projection = _foreign_terminal_projection()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            foreign_retry = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )
            self.assertNotEqual(foreign_retry.state, "cleanup_required")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), after_first)
            self.assertIs(handoff._cleanup, cleanup)
            with handoff._lock:
                handoff._terminal_projection = retained_terminal
                handoff._transition = _foreign_live_transition()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._transition = retained_transition
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "cleanup_required",
            )
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "cleanup_required",
            )
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            self.assertEqual(cleanup._state, "settled")
            self.assertIsNone(cleanup._approved_destination)
            self.assertIsNone(cleanup._handoff)
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "cleanup_required",
            )
            settled_retry = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )
            self.assertEqual(settled_retry.state, "cleanup_required")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), after_first)
            retained_terminal = handoff._terminal_projection
            with handoff._lock:
                handoff._terminal_projection = _foreign_terminal_projection()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._terminal_projection = retained_terminal
                handoff._cleanup = object()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._cleanup = cleanup
            claim = terminal_projection._claim_session_cleanup_terminal_projection
            lines, first_line = inspect.getsourcelines(claim)
            target_line = first_line + next(
                index for index, line in enumerate(lines) if "handoff._state =" in line
            )

            def interrupt_before_claim_state(frame: object, event: str, _arg: object):
                if (
                    event == "line"
                    and frame.f_code is claim.__code__  # type: ignore[attr-defined]
                    and frame.f_lineno == target_line  # type: ignore[attr-defined]
                ):
                    sys.settrace(None)
                    raise KeyboardInterrupt
                return interrupt_before_claim_state

            sys.settrace(interrupt_before_claim_state)
            try:
                with self.assertRaises(KeyboardInterrupt):
                    handoff.claim_cleanup_terminal_projection()
            finally:
                sys.settrace(None)
            self.assertEqual(handoff._state, "cleanup_adopted")
            projected = handoff._terminal_result
            self.assertIs(handoff.claim_cleanup_terminal_projection(), projected)
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "cleanup_required",
            )
            claimed_retry = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )
            self.assertEqual(claimed_retry.state, "cleanup_required")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), after_first)
            with handoff._lock:
                handoff._terminal_result = object()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._terminal_result = projected
            self.assertTrue(projected.lifecycle_present)
            handoff.acknowledge_cleanup_terminal_projection(projected)
            self.assertEqual(handoff._state, "terminal_projection_acknowledged")
            self.assertIsNone(handoff._cleanup)
            self.assertIsNone(handoff._terminal_projection)
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )

    def test_deposited_full_cleanup_publishes_on_same_call_and_whole_retry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
            before = _lifecycle_counts(arranged.base.app_home)
            lock = _FullCleanupPublicationEntryInterrupt(handoff._lock)
            handoff._lock = lock

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_publish_initialized",
                    side_effect=KeyboardInterrupt,
                ),
            ):
                first = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )

            self.assertTrue(lock.interrupted)
            self.assertEqual(first.state, "cleanup_required")
            self.assertEqual(handoff._state, "published_cleanup_required")
            live = handoff._live
            cleanup = handoff._cleanup
            after_first = _lifecycle_counts(arranged.base.app_home)
            self.assertEqual(after_first, tuple(value + 1 for value in before))

            second = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )

            self.assertEqual(second.state, "cleanup_required")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), after_first)
            self.assertIs(handoff._live, live)
            self.assertIs(handoff._cleanup, cleanup)
            retained_terminal = handoff._terminal_projection
            retained_transition = handoff._transition
            retained_ack_seal = live._session_initialization_ack_seal
            retained_identity = live._identity
            with handoff._lock:
                handoff._terminal_result = object()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._terminal_result = None
            with retained_terminal._lock:
                retained_terminal._state = "candidate"
            self.assertIsNone(_publication_state(handoff, approved))
            with retained_terminal._lock:
                retained_terminal._state = "committed"
            with handoff._lock:
                handoff._terminal_projection = _foreign_terminal_projection()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            foreign_retry = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )
            self.assertNotEqual(foreign_retry.state, "cleanup_required")
            self.assertIs(handoff._live, live)
            self.assertIs(handoff._cleanup, cleanup)
            with handoff._lock:
                handoff._terminal_projection = retained_terminal
                handoff._transition = _foreign_live_transition()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._transition = retained_transition
            with live._lock:
                live._session_initialization_ack_seal = object()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with live._lock:
                live._session_initialization_ack_seal = retained_ack_seal
                live._identity = _foreign_live_identity()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with live._lock:
                live._identity = retained_identity
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "cleanup_required",
            )
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=object(),
                )
            )
            with handoff._lock:
                handoff._cleanup = object()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._cleanup = cleanup
            self.assertIs(handoff.claim_cleanup_required(), cleanup)
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "cleanup_required",
            )
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "cleanup_required",
            )
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "cleanup_required",
            )
            settled_retry = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )
            self.assertEqual(settled_retry.state, "cleanup_required")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), after_first)
            retained_terminal = handoff._terminal_projection
            with handoff._lock:
                handoff._terminal_projection = _foreign_terminal_projection()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._terminal_projection = retained_terminal
                handoff._cleanup = object()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._cleanup = cleanup
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertEqual(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                ),
                "cleanup_required",
            )
            claimed_retry = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )
            self.assertEqual(claimed_retry.state, "cleanup_required")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), after_first)
            with handoff._lock:
                handoff._terminal_result = object()
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )
            with handoff._lock:
                handoff._terminal_result = projected
            self.assertTrue(projected.lifecycle_present)
            handoff.acknowledge_cleanup_terminal_projection(projected)
            self.assertEqual(handoff._state, "terminal_projection_acknowledged")
            self.assertIsNone(handoff._cleanup)
            self.assertIsNone(handoff._terminal_projection)
            self.assertIsNone(
                cleanup_assembly._recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=approved,
                )
            )

    def test_partial_full_cleanup_deposit_resumes_before_publication(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
            before = _lifecycle_counts(arranged.base.app_home)
            deposit = terminal_projection._deposit_session_live_cleanup
            lines, first_line = inspect.getsourcelines(deposit)
            target_line = first_line + next(
                index for index, line in enumerate(lines) if "handoff._cleanup = cleanup" in line
            )

            def interrupt_before_cleanup_alias(frame: object, event: str, _arg: object):
                if (
                    event == "line"
                    and frame.f_code is deposit.__code__  # type: ignore[attr-defined]
                    and frame.f_lineno == target_line  # type: ignore[attr-defined]
                ):
                    sys.settrace(None)
                    raise KeyboardInterrupt
                return interrupt_before_cleanup_alias

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    session_service,
                    "_publish_tail_cleanup",
                    return_value=None,
                ),
            ):
                sys.settrace(interrupt_before_cleanup_alias)
                try:
                    first = _initialize_approved_sequential_response_construction_agent_session(
                        approved=approved,
                        handoff=handoff,
                    )
                finally:
                    sys.settrace(None)

            self.assertEqual(first.state, "cleanup_required")
            self.assertEqual(handoff._state, "published_cleanup_required")
            live = handoff._live
            cleanup = handoff._cleanup
            self.assertIs(live._session_tail_cleanup_backstop, cleanup)
            after_first = _lifecycle_counts(arranged.base.app_home)
            self.assertEqual(after_first, tuple(value + 1 for value in before))
            second = _initialize_approved_sequential_response_construction_agent_session(
                approved=approved,
                handoff=handoff,
            )
            self.assertEqual(second.state, "cleanup_required")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), after_first)
            self.assertIs(handoff._live, live)
            self.assertIs(handoff.claim_cleanup_required(), cleanup)
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            handoff.acknowledge_cleanup_terminal_projection(projected)


if __name__ == "__main__":
    unittest.main()
