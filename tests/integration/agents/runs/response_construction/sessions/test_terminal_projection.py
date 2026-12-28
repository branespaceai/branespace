from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.session import (
    cleanup as cleanup_service,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    failure_cleanup as failure_cleanup,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    terminal_projection as terminal_projection,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
    _settle_sequential_response_construction_session_cleanup,
)
from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
    _initialize_approved_sequential_response_construction_agent_session as _initialize_approved_session,
)
from tests.integration.agents.runs.response_construction.preparation.test_initial_challenge import (
    _arranged,
)
from tests.integration.agents.runs.response_construction.sessions.test_initialization import (
    _approved,
    _postapproval_clock,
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
                _postapproval_clock(arranged),
                patch.object(
                    terminal_projection,
                    "_deposit_session_live_cleanup",
                    new=interrupt_after_live,
                ),
            ):
                result = _initialize_approved_session(approved=approved, handoff=handoff)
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


if __name__ == "__main__":
    unittest.main()
