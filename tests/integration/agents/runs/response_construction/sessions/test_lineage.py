from __future__ import annotations

import inspect
import os
import select
import sys
import tempfile
import unittest
import warnings
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.session import (
    cleanup_lineage as cleanup_lineage_service,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    failure_cleanup as failure_cleanup_service,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    terminal_projection as terminal_service,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
    SequentialRunResponseConstructionSessionCleanupCustody,
    _settle_sequential_response_construction_session_cleanup,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup_assembly import (
    _recover_prior_session_initialization_publication_state,
)
from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
    _initialize_approved_sequential_response_construction_agent_session as _initialize_approved_session,
)
from tests.integration.agents.runs.response_construction.preparation.test_initial_challenge import (
    _arranged,
    _lifecycle_counts,
)
from tests.integration.agents.runs.response_construction.sessions.test_initialization import (
    _approved,
    _interrupt_handoff,
    _postapproval_clock,
)


def _publication_state(handoff: object, approved: object):
    return _recover_prior_session_initialization_publication_state(
        handoff,
        destination=approved,
    )


def _fork_rejects_before_inherited_lock(
    testcase: unittest.TestCase,
    *,
    owner: object,
    operation: object,
) -> None:
    with ExitStack() as pending:
        read_fd, write_fd = os.pipe()
        pending.callback(os.close, read_fd)
        pending.callback(os.close, write_fd)
        owner._lock.acquire()  # type: ignore[attr-defined]
        pending.callback(owner._lock.release)  # type: ignore[attr-defined]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            child_pid = os.fork()
        pending.pop_all()
    if child_pid == 0:
        os.close(read_fd)
        try:
            operation()  # type: ignore[operator]
        except RuntimeError:
            outcome = b"rejected"
        except BaseException:
            outcome = b"wrong-error"
        else:
            outcome = b"mutated"
        with suppress(BaseException):
            os.write(write_fd, outcome)
        os._exit(0)
    os.close(write_fd)
    try:
        ready, _, _ = select.select([read_fd], [], [], 2.0)
        if not ready:
            os.kill(child_pid, 9)
            testcase.fail("forked scrub blocked on an inherited lock")
        testcase.assertEqual(os.read(read_fd, 64), b"rejected")
    finally:
        owner._lock.release()  # type: ignore[attr-defined]
        os.close(read_fd)
        os.waitpid(child_pid, 0)


def _source_line(function, fragment: str) -> int:
    lines, first = inspect.getsourcelines(function)
    return first + next(index for index, line in enumerate(lines) if fragment in line)


@contextmanager
def _interrupt_at_line(case, function, line):
    interrupted = False

    def trace(frame, event, _arg):
        nonlocal interrupted
        if event == "line" and frame.f_code is function.__code__ and frame.f_lineno == line:
            interrupted = True
            sys.settrace(None)
            raise KeyboardInterrupt
        return trace

    previous = sys.gettrace()
    sys.settrace(trace)
    try:
        yield
    finally:
        sys.settrace(previous)
    case.assertTrue(interrupted, f"missed interruption in {function.__name__} at line {line}")


class SequentialResponseConstructionSessionLineageTests(unittest.TestCase):
    def _claim_interrupted_cleanup(self, arranged, method):
        handoff = SequentialResponseConstructionSessionInitializationHandoff()
        approved = _approved(arranged)
        with _postapproval_clock(arranged), _interrupt_handoff(method):
            result = _initialize_approved_session(approved=approved, handoff=handoff)
        self.assertEqual(result.state, "cleanup_required")
        return handoff, approved, handoff.claim_cleanup_required()

    def test_pre_live_receipt_assignment_return_loss_reuses_exact_shared_anchor(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
            deposit = failure_cleanup_service._deposit_pre_live_session_cleanup
            target = _source_line(deposit, "handoff._cleanup = cleanup")
            with (
                _interrupt_at_line(self, deposit, target),
                _postapproval_clock(arranged),
                _interrupt_handoff("_mark_lifecycle_committed"),
            ):
                result = _initialize_approved_session(approved=approved, handoff=handoff)
            self.assertEqual(result.state, "cleanup_required")
            cleanup = handoff.claim_cleanup_required()
            receipt = handoff._pre_live_lineage_receipt
            self.assertIs(cleanup._lineage_receipt, receipt)
            self.assertIs(cleanup._terminal_projection._lineage_receipt, receipt)
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_full_cleanup_terminalization_flag_loss_reconciles_both_paths(self) -> None:
        settle = SequentialRunResponseConstructionSessionCleanupCustody._settle
        clear_target = _source_line(settle, "self._terminal_projection._complete_cleanup")
        direct_target = _source_line(settle, "self._settled = True")
        no_live = terminal_service._settle_post_live_cleanup_without_live
        no_live_target = _source_line(no_live, "custody._settled = True")

        for resume_without_live in (False, True):
            with (
                self.subTest(resume_without_live=resume_without_live),
                tempfile.TemporaryDirectory() as temporary,
                _arranged(Path(temporary)) as arranged,
            ):
                handoff, approved, cleanup = self._claim_interrupted_cleanup(
                    arranged, "_publish_initialized"
                )
                handoff.acknowledge_cleanup_required(cleanup)
                lifecycle_counts = _lifecycle_counts(arranged.base.app_home)

                def interrupt_at(function, line, cleanup_owner=cleanup):
                    with (
                        _interrupt_at_line(self, function, line),
                        self.assertRaises(KeyboardInterrupt),
                    ):
                        _settle_sequential_response_construction_session_cleanup(cleanup_owner)

                if resume_without_live:
                    interrupt_at(settle, clear_target)
                    self.assertIsNone(cleanup._live)
                    self.assertEqual(cleanup._terminal_projection._state, "committed")
                    interrupt_at(no_live, no_live_target)
                else:
                    interrupt_at(settle, direct_target)

                self.assertFalse(cleanup._settled)
                self.assertEqual(cleanup._terminal_projection._state, "cleanup_settled")
                self.assertEqual(_publication_state(handoff, approved), "cleanup_required")
                retry = _initialize_approved_session(approved=approved, handoff=handoff)
                self.assertEqual(retry.state, "cleanup_required")
                self.assertEqual(_lifecycle_counts(arranged.base.app_home), lifecycle_counts)
                self.assertIs(handoff.claim_cleanup_required(), cleanup)
                self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
                projected = handoff.claim_cleanup_terminal_projection()
                handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_cleanup_terminal_ack_reclaims_exact_result_after_handoff_phase_loss(
        self,
    ) -> None:
        acknowledge = terminal_service._acknowledge_session_cleanup_terminal_projection
        target = _source_line(acknowledge, 'handoff._state = "terminal_projection_acknowledged"')
        for pre_live in (False, True):
            with (
                self.subTest(pre_live=pre_live),
                tempfile.TemporaryDirectory() as temporary,
                _arranged(Path(temporary)) as arranged,
            ):
                handoff = SequentialResponseConstructionSessionInitializationHandoff()
                approved = _approved(arranged)
                publication_target = (
                    "_mark_lifecycle_committed" if pre_live else "_publish_initialized"
                )
                with (
                    _postapproval_clock(arranged),
                    patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        publication_target,
                        side_effect=KeyboardInterrupt,
                    ),
                ):
                    result = _initialize_approved_session(approved=approved, handoff=handoff)
                self.assertEqual(result.state, "cleanup_required")
                cleanup = handoff.claim_cleanup_required()
                handoff.acknowledge_cleanup_required(cleanup)
                self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
                projected = handoff.claim_cleanup_terminal_projection()
                lifecycle_counts = _lifecycle_counts(arranged.base.app_home)
                with (
                    _interrupt_at_line(self, acknowledge, target),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    handoff.acknowledge_cleanup_terminal_projection(projected)
                self.assertEqual(handoff._state, "terminal_projection_claimed")
                self.assertEqual(handoff._terminal_projection._state, "acknowledged")
                self.assertIs(handoff._terminal_result, projected)
                retry = _initialize_approved_session(approved=approved, handoff=handoff)
                self.assertEqual(retry.state, "cleanup_required")
                self.assertEqual(_lifecycle_counts(arranged.base.app_home), lifecycle_counts)
                self.assertIs(handoff.claim_cleanup_terminal_projection(), projected)
                handoff.acknowledge_cleanup_terminal_projection(projected)
                self.assertEqual(handoff._state, "terminal_projection_acknowledged")
                self.assertIsNone(handoff._cleanup)
                self.assertIsNone(handoff._terminal_projection)

    @unittest.skipUnless(hasattr(os, "fork"), "requires fork")
    def test_direct_scrubs_reject_before_inherited_locks_and_wrong_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff, approved, cleanup = self._claim_interrupted_cleanup(
                arranged, "_mark_lifecycle_committed"
            )
            terminal = handoff._terminal_projection
            aliases = (
                cleanup._approved_destination,
                cleanup._commit_proof,
                cleanup._currentness,
                cleanup._handoff,
                cleanup._lineage,
            )
            with self.assertRaisesRegex(RuntimeError, "cleanup is unavailable"):
                cleanup._scrub()
            self.assertEqual(
                (
                    cleanup._approved_destination,
                    cleanup._commit_proof,
                    cleanup._currentness,
                    cleanup._handoff,
                    cleanup._lineage,
                ),
                aliases,
            )
            _fork_rejects_before_inherited_lock(
                self,
                owner=terminal,
                operation=lambda: terminal._scrub_identity(
                    _guard=terminal_service._TERMINAL_SCRUB_GUARD
                ),
            )
            _fork_rejects_before_inherited_lock(
                self,
                owner=cleanup,
                operation=cleanup._scrub,
            )
            _fork_rejects_before_inherited_lock(
                self,
                owner=handoff,
                operation=handoff._scrub_abandoned,
            )
            self.assertEqual(cleanup._lineage, aliases[4])
            self.assertIs(handoff._cleanup, cleanup)
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            handoff.acknowledge_cleanup_terminal_projection(projected)

        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff, approved, cleanup = self._claim_interrupted_cleanup(
                arranged, "_publish_initialized"
            )
            identity = (
                cleanup._app_home,
                cleanup._authority_scope,
                cleanup._physical_resource_lock_id,
                cleanup._challenge_id,
            )
            with self.assertRaisesRegex(RuntimeError, "cleanup custody is unavailable"):
                cleanup._clear_identity()
            self.assertEqual(
                (
                    cleanup._app_home,
                    cleanup._authority_scope,
                    cleanup._physical_resource_lock_id,
                    cleanup._challenge_id,
                ),
                identity,
            )
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            lineage = cleanup._lineage
            _fork_rejects_before_inherited_lock(
                self,
                owner=cleanup,
                operation=cleanup._clear_identity,
            )
            _fork_rejects_before_inherited_lock(
                self,
                owner=cleanup,
                operation=lambda: cleanup_lineage_service._scrub_settled_full_cleanup_aliases(
                    cleanup
                ),
            )
            self.assertEqual(cleanup._lineage, lineage)
            projected = handoff.claim_cleanup_terminal_projection()
            handoff.acknowledge_cleanup_terminal_projection(projected)


if __name__ == "__main__":
    unittest.main()
