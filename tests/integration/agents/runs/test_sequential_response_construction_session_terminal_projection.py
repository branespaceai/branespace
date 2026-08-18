from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential import (
    response_construction_session_cleanup as cleanup_service,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_session_failure_cleanup as failure_cleanup,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_session_initialization as session_service,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_session_terminal_projection as terminal_projection,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
    _settle_sequential_response_construction_session_cleanup,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_initialization import (
    _initialize_approved_sequential_response_construction_agent_session,
)
from tests.integration.agents.runs.test_sequential_response_construction_initial_challenge import (
    _arranged,
)
from tests.integration.agents.runs.test_sequential_response_construction_preparation import (
    _arranged_bound_response_construction,
)
from tests.integration.agents.runs.test_sequential_response_construction_session_initialization import (
    _approved,
)


class _LockTrap:
    def __init__(self) -> None:
        self.entered = False

    def __enter__(self):
        self.entered = True
        raise AssertionError("process check attempted an inherited lock")

    def __exit__(self, *_values: object) -> None:
        return None


class SequentialResponseConstructionSessionTerminalProjectionTests(unittest.TestCase):
    def test_process_mismatch_rejects_before_handoff_and_custody_locks(self) -> None:
        handoff = SequentialResponseConstructionSessionInitializationHandoff()
        handoff_lock = _LockTrap()
        handoff._lock = handoff_lock
        with (
            patch.object(
                cleanup_service,
                "getpid",
                return_value=handoff._owner_process_id + 1,
            ),
            self.assertRaises(RuntimeError),
        ):
            handoff.claim_initialized()
        self.assertFalse(handoff_lock.entered)

        terminal = terminal_projection._mint_session_terminal_projection_candidate(
            challenge_id="challenge",
            invocation_id="invocation",
            job_id="job",
            run_id="run",
            delegation_id="delegation",
            memory_mode="disabled",
        )
        terminal_lock = _LockTrap()
        terminal._lock = terminal_lock
        with (
            patch.object(
                terminal_projection,
                "getpid",
                return_value=terminal._owner_process_id + 1,
            ),
            self.assertRaises(RuntimeError),
        ):
            terminal._mark_committed()
        self.assertFalse(terminal_lock.entered)

    def test_initialized_ack_terminalizes_before_scrub_and_replays_exact_live(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            with patch.object(
                session_service,
                "_transaction_utc_timestamp",
                return_value=arranged.postapproval_at,
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
            self.assertEqual(result.state, "initialized")
            live = handoff.claim_initialized()
            scrub = type(handoff)._scrub_initialized_acknowledgement
            attempts = 0

            def interrupt_after_scrub(owner: object) -> None:
                nonlocal attempts
                attempts += 1
                scrub(owner)
                if attempts == 1:
                    raise KeyboardInterrupt

            with patch.object(
                type(handoff),
                "_scrub_initialized_acknowledgement",
                new=interrupt_after_scrub,
            ):
                with self.assertRaises(KeyboardInterrupt):
                    handoff.acknowledge_initialized(live)
                handoff.acknowledge_initialized(live)
            with self.assertRaises(RuntimeError):
                handoff.acknowledge_initialized(object())  # type: ignore[arg-type]
            self.assertTrue(
                _settle_sequential_response_construction_session_cleanup(
                    live._session_tail_cleanup_backstop
                )
            )

    def test_partial_live_deposit_is_authoritative_and_recovers_same_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            deposit = terminal_projection._deposit_session_live_cleanup
            attempts = 0

            def interrupt_after_live(source: object, *, live: object, cleanup: object) -> None:
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    with source._lock:
                        source._live = live
                    raise KeyboardInterrupt
                deposit(source, live=live, cleanup=cleanup)

            with (
                patch.object(
                    session_service,
                    "_transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    terminal_projection,
                    "_deposit_session_live_cleanup",
                    new=interrupt_after_live,
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
            self.assertEqual(result.state, "cleanup_required")
            cleanup = handoff.claim_cleanup_required()
            handoff.acknowledge_cleanup_required(cleanup)
            cleanup_lock = cleanup._lock
            cleanup_lock_trap = _LockTrap()
            cleanup._lock = cleanup_lock_trap
            with (
                patch.object(
                    cleanup_service,
                    "getpid",
                    return_value=cleanup._owner_process_id + 1,
                ),
                self.assertRaises(RuntimeError),
            ):
                _settle_sequential_response_construction_session_cleanup(cleanup)
            self.assertFalse(cleanup_lock_trap.entered)
            cleanup._lock = cleanup_lock
            computer = cleanup._live._launch.computer
            with patch.object(
                type(computer),
                "_revoke_initial_challenge_preparation",
                side_effect=RuntimeError("injected exact revoke uncertainty"),
            ):
                self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertTrue(projected.resource_quarantined)
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_partial_pre_live_constructor_deposit_is_reused_after_return_loss(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            mark = (
                SequentialResponseConstructionSessionInitializationHandoff._mark_lifecycle_committed
            )
            deposit = failure_cleanup._deposit_pre_live_session_cleanup
            mark_attempts = 0
            deposit_attempts = 0

            def interrupt_commit_marker(owner: object) -> None:
                nonlocal mark_attempts
                mark_attempts += 1
                if mark_attempts == 1:
                    raise KeyboardInterrupt
                mark(owner)

            def interrupt_after_cleanup(source: object, *, cleanup: object) -> None:
                nonlocal deposit_attempts
                deposit_attempts += 1
                if deposit_attempts == 1:
                    with source._lock:
                        source._cleanup = cleanup
                    raise KeyboardInterrupt
                deposit(source, cleanup=cleanup)

            with (
                patch.object(
                    session_service,
                    "_transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_mark_lifecycle_committed",
                    new=interrupt_commit_marker,
                ),
                patch.object(
                    failure_cleanup,
                    "_deposit_pre_live_session_cleanup",
                    new=interrupt_after_cleanup,
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
            self.assertEqual(result.state, "cleanup_required")
            cleanup = handoff.claim_cleanup_required()
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_projection_claim_and_ack_return_loss_replay_same_result(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            with (
                patch.object(
                    session_service,
                    "_transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_publish_initialized",
                    side_effect=KeyboardInterrupt,
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
            self.assertEqual(result.state, "cleanup_required")
            cleanup = handoff.claim_cleanup_required()
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            claim = type(cleanup)._claim_terminal_projection
            claimed = None

            def interrupt_after_claim(owner: object):
                nonlocal claimed
                claimed = claim(owner)
                raise KeyboardInterrupt

            with (
                patch.object(
                    type(cleanup),
                    "_claim_terminal_projection",
                    new=interrupt_after_claim,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                handoff.claim_cleanup_terminal_projection()
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertIs(projected, claimed)
            acknowledge = type(cleanup)._acknowledge_terminal_projection
            attempts = 0

            def interrupt_after_ack(owner: object, result_value: object) -> None:
                nonlocal attempts
                attempts += 1
                acknowledge(owner, result_value)
                if attempts == 1:
                    raise KeyboardInterrupt

            with patch.object(
                type(cleanup),
                "_acknowledge_terminal_projection",
                new=interrupt_after_ack,
            ):
                with self.assertRaises(KeyboardInterrupt):
                    handoff.acknowledge_cleanup_terminal_projection(projected)
                handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_bound_cleanup_projects_not_recorded_observation_lane(self) -> None:
        with _arranged_bound_response_construction() as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            with (
                patch.object(
                    session_service,
                    "_transaction_utc_timestamp",
                    return_value=arranged.approved._challenge.payload["approved_at"],
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_publish_initialized",
                    side_effect=KeyboardInterrupt,
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=arranged.approved,
                    handoff=handoff,
                )
            self.assertEqual(result.state, "cleanup_required")
            cleanup = handoff.claim_cleanup_required()
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertEqual(projected.observation_lane_state.value, "not_recorded")
            handoff.acknowledge_cleanup_terminal_projection(projected)


if __name__ == "__main__":
    unittest.main()
