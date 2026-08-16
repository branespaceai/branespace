from __future__ import annotations

import inspect
import os
import select
import sys
import tempfile
import unittest
import warnings
from contextlib import suppress
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential import (
    response_construction_session_cleanup_lineage as cleanup_lineage_service,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_session_failure_cleanup as failure_cleanup_service,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_session_initialization as session_service,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_session_recovery as recovery_service,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_session_terminal_projection as terminal_service,
)
from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_cleanup import (
    _CLEANUP_GUARD,
    SequentialResponseConstructionSessionInitializationHandoff,
    SequentialRunResponseConstructionSessionCleanupCustody,
    _settle_sequential_response_construction_session_cleanup,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_cleanup_assembly import (
    _recover_prior_session_initialization_publication_state,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_initialization import (
    _initialize_approved_sequential_response_construction_agent_session,
)
from branespace.app.services.computer_executions import live_challenge_owners
from tests.integration.agents.runs.test_sequential_response_construction_initial_challenge import (
    _arranged,
)
from tests.integration.agents.runs.test_sequential_response_construction_session_initialization import (
    _approved,
    _lifecycle_counts,
)


def _publication_state(handoff: object, approved: object):
    return _recover_prior_session_initialization_publication_state(
        handoff,
        destination=approved,
    )


def _released_foreign_transition():
    gate = live_challenge_owners._LiveComputerChallengeTransitionGate()
    gate.__enter__()
    transition = live_challenge_owners.LiveComputerChallengeOwnerTransitionCustody(
        gate=gate,
        _guard=live_challenge_owners._OWNER_GUARD,
    )
    transition.release()
    return transition


def _fork_rejects_before_inherited_lock(
    testcase: unittest.TestCase,
    *,
    owner: object,
    operation: object,
) -> None:
    read_fd, write_fd = os.pipe()
    owner._lock.acquire()  # type: ignore[attr-defined]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        child_pid = os.fork()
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


class SequentialResponseConstructionSessionLineageTests(unittest.TestCase):
    def test_pre_lifecycle_classifier_rejects_orphan_lineage_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
            challenge_id = arranged.prepared.challenge.challenge_id
            handoff._bind_approved_destination(approved)
            handoff._bind(challenge_id=challenge_id)
            self.assertEqual(_publication_state(handoff, approved), "unavailable")
            handoff._pre_live_lineage_receipt = recovery_service._PreLiveSessionLineageReceipt(
                identity=(
                    challenge_id,
                    "invocation",
                    "job",
                    "run",
                    "delegation",
                    "disabled",
                )
            )
            self.assertIsNone(_publication_state(handoff, approved))
            handoff._pre_live_lineage_receipt = None
            self.assertEqual(_publication_state(handoff, approved), "unavailable")
            handoff._bind_lifecycle_candidate(
                challenge_id=challenge_id,
                invocation_id="invocation",
                job_id="job",
                run_id="run",
                delegation_id="delegation",
                memory_mode="disabled",
            )
            handoff._pre_live_recovery = None
            self.assertEqual(_publication_state(handoff, approved), "unavailable")
            handoff._pre_live_lineage_receipt = recovery_service._PreLiveSessionLineageReceipt(
                identity=(
                    challenge_id,
                    "invocation",
                    "job",
                    "run",
                    "delegation",
                    "disabled",
                )
            )
            self.assertIsNone(_publication_state(handoff, approved))
            handoff._pre_live_lineage_receipt = None
            self.assertTrue(handoff.settle_pre_lifecycle_abandon())

    def test_pre_live_receipt_assignment_return_loss_reuses_exact_shared_anchor(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
            deposit = failure_cleanup_service._deposit_pre_live_session_cleanup
            lines, first_line = inspect.getsourcelines(deposit)
            target = first_line + next(
                index for index, line in enumerate(lines) if "handoff._cleanup = cleanup" in line
            )
            interrupted = False

            def interrupt_after_receipt(frame: object, event: str, _arg: object):
                nonlocal interrupted
                if (
                    not interrupted
                    and event == "line"
                    and frame.f_code is deposit.__code__
                    and frame.f_lineno == target
                ):  # type: ignore[attr-defined]
                    interrupted = True
                    sys.settrace(None)
                    raise KeyboardInterrupt
                return interrupt_after_receipt

            sys.settrace(interrupt_after_receipt)
            try:
                with (
                    patch.object(
                        session_service,
                        "_transaction_utc_timestamp",
                        return_value=arranged.postapproval_at,
                    ),
                    patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        "_mark_lifecycle_committed",
                        side_effect=KeyboardInterrupt,
                    ),
                ):
                    result = _initialize_approved_sequential_response_construction_agent_session(
                        approved=approved,
                        handoff=handoff,
                    )
            finally:
                sys.settrace(None)
            self.assertTrue(interrupted)
            self.assertEqual(result.state, "cleanup_required")
            cleanup = handoff.claim_cleanup_required()
            receipt = handoff._pre_live_lineage_receipt
            self.assertIs(cleanup._lineage_receipt, receipt)
            self.assertIs(cleanup._terminal_projection._lineage_receipt, receipt)
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_full_cleanup_lineage_rejects_foreign_aliases_before_and_after_settle(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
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
            live = handoff._live
            terminal = handoff._terminal_projection
            transition = handoff._transition
            currentness = cleanup._currentness
            identity = terminal._identity
            foreign_cleanup = SequentialRunResponseConstructionSessionCleanupCustody(
                _guard=_CLEANUP_GUARD,
                app_home=cleanup._app_home,
                authority_scope=cleanup._authority_scope,
                physical_resource_lock_id=cleanup._physical_resource_lock_id,
                challenge_id=cleanup._challenge_id,
                currentness=currentness,
                live=live,
                terminal_projection=terminal,
                transition=transition,
                registry_owned=False,
            )
            cleanup_lineage_service._bind_full_cleanup_initialization_ack_seal(
                foreign_cleanup,
                seal=object(),
            )
            self.assertEqual(_publication_state(handoff, approved), "cleanup_required")

            live._session_tail_cleanup_backstop = object.__new__(type(cleanup))
            self.assertIsNone(_publication_state(handoff, approved))
            live._session_tail_cleanup_backstop = cleanup
            cleanup._live = object.__new__(SequentialRunResponseConstructionConsumedLiveCustody)
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._live = live
            cleanup._currentness = object.__new__(
                SequentialRunResponseConstructionInitialCurrentnessCustody
            )
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._currentness = currentness
            cleanup._transition = _released_foreign_transition()
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._transition = transition
            terminal._identity = (None, *identity[1:])
            self.assertIsNone(_publication_state(handoff, approved))
            terminal._identity = identity

            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            self.assertTrue(
                _settle_sequential_response_construction_session_cleanup(foreign_cleanup)
            )
            self.assertEqual(cleanup._lineage[0], "settled")
            self.assertIsNone(live._session_tail_cleanup_backstop)
            self.assertTrue(transition is None or transition._released)
            self.assertEqual(_publication_state(handoff, approved), "cleanup_required")
            live._session_tail_cleanup_backstop = cleanup
            self.assertIsNone(_publication_state(handoff, approved))
            live._session_tail_cleanup_backstop = None
            with handoff._lock:
                handoff._cleanup = foreign_cleanup
            self.assertIsNone(_publication_state(handoff, approved))
            with handoff._lock:
                handoff._cleanup = cleanup
            cleanup._transition = _released_foreign_transition()
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._transition = None
            cleanup._live = object.__new__(SequentialRunResponseConstructionConsumedLiveCustody)
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._live = None
            cleanup._currentness = object.__new__(
                SequentialRunResponseConstructionInitialCurrentnessCustody
            )
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._currentness = None
            foreign_transition = _released_foreign_transition()
            with handoff._lock:
                handoff._transition = foreign_transition
            self.assertIsNone(_publication_state(handoff, approved))
            with handoff._lock:
                handoff._transition = transition
            terminal._identity = (identity[0], "foreign", *identity[2:])
            self.assertIsNone(_publication_state(handoff, approved))
            terminal._identity = identity
            self.assertEqual(_publication_state(handoff, approved), "cleanup_required")
            projected = handoff.claim_cleanup_terminal_projection()
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_full_cleanup_terminalization_flag_loss_reconciles_both_paths(self) -> None:
        settle = SequentialRunResponseConstructionSessionCleanupCustody._settle
        settle_lines, settle_first = inspect.getsourcelines(settle)
        clear_target = settle_first + next(
            index
            for index, line in enumerate(settle_lines)
            if "self._terminal_projection._complete_cleanup" in line
        )
        direct_target = settle_first + next(
            index for index, line in enumerate(settle_lines) if "self._settled = True" in line
        )
        no_live = terminal_service._settle_post_live_cleanup_without_live
        no_live_lines, no_live_first = inspect.getsourcelines(no_live)
        no_live_target = no_live_first + next(
            index for index, line in enumerate(no_live_lines) if "custody._settled = True" in line
        )

        for resume_without_live in (False, True):
            with (
                self.subTest(resume_without_live=resume_without_live),
                tempfile.TemporaryDirectory() as temporary,
                _arranged(Path(temporary)) as arranged,
            ):
                handoff = SequentialResponseConstructionSessionInitializationHandoff()
                approved = _approved(arranged)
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
                lifecycle_counts = _lifecycle_counts(arranged.base.app_home)

                def interrupt_at(
                    target_code: object,
                    target_line: int,
                    cleanup_owner: object = cleanup,
                ):
                    interrupted = False

                    def trace(frame: object, event: str, _arg: object):
                        nonlocal interrupted
                        if (
                            not interrupted
                            and event == "line"
                            and frame.f_code is target_code
                            and frame.f_lineno == target_line
                        ):  # type: ignore[attr-defined]
                            interrupted = True
                            sys.settrace(None)
                            raise KeyboardInterrupt
                        return trace

                    sys.settrace(trace)
                    try:
                        with self.assertRaises(KeyboardInterrupt):
                            _settle_sequential_response_construction_session_cleanup(cleanup_owner)
                    finally:
                        sys.settrace(None)
                    self.assertTrue(interrupted)

                if resume_without_live:
                    interrupt_at(settle.__code__, clear_target)
                    self.assertIsNone(cleanup._live)
                    self.assertEqual(cleanup._terminal_projection._state, "committed")
                    interrupt_at(no_live.__code__, no_live_target)
                else:
                    interrupt_at(settle.__code__, direct_target)

                self.assertFalse(cleanup._settled)
                self.assertEqual(cleanup._terminal_projection._state, "cleanup_settled")
                self.assertEqual(_publication_state(handoff, approved), "cleanup_required")
                retry = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
                self.assertEqual(retry.state, "cleanup_required")
                self.assertEqual(_lifecycle_counts(arranged.base.app_home), lifecycle_counts)
                self.assertIs(handoff.claim_cleanup_required(), cleanup)
                self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
                projected = handoff.claim_cleanup_terminal_projection()
                handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_pre_live_cleanup_lineage_rejects_foreign_aliases_before_and_after_settle(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
            with (
                patch.object(
                    session_service,
                    "_transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_mark_lifecycle_committed",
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
            proof = cleanup._commit_proof
            currentness = cleanup._currentness
            terminal = handoff._terminal_projection
            identity = terminal._identity
            transition = handoff._transition
            lineage_receipt = cleanup._lineage_receipt
            self.assertEqual(_publication_state(handoff, approved), "cleanup_required")

            foreign_receipt = recovery_service._PreLiveSessionLineageReceipt(
                identity=lineage_receipt.identity
            )
            cleanup._lineage_receipt = foreign_receipt
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._lineage_receipt = lineage_receipt
            handoff._pre_live_lineage_receipt = foreign_receipt
            self.assertIsNone(_publication_state(handoff, approved))
            handoff._pre_live_lineage_receipt = lineage_receipt
            terminal._lineage_receipt = foreign_receipt
            self.assertIsNone(_publication_state(handoff, approved))
            terminal._lineage_receipt = lineage_receipt
            cleanup._commit_proof = tuple(list(proof))
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._commit_proof = proof
            cleanup._currentness = object.__new__(
                SequentialRunResponseConstructionInitialCurrentnessCustody
            )
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._currentness = currentness
            cleanup._transition = _released_foreign_transition()
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._transition = transition
            terminal._identity = (*identity[:2], None, *identity[3:])
            self.assertIsNone(_publication_state(handoff, approved))
            terminal._identity = identity

            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            self.assertEqual(cleanup._lineage[0], "settled")
            self.assertTrue(transition is None or transition._released)
            self.assertEqual(_publication_state(handoff, approved), "cleanup_required")
            cleanup._lineage_receipt = foreign_receipt
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._lineage_receipt = lineage_receipt
            handoff._pre_live_lineage_receipt = foreign_receipt
            self.assertIsNone(_publication_state(handoff, approved))
            handoff._pre_live_lineage_receipt = lineage_receipt
            terminal._lineage_receipt = foreign_receipt
            self.assertIsNone(_publication_state(handoff, approved))
            terminal._lineage_receipt = lineage_receipt
            cleanup._commit_proof = proof
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._commit_proof = None
            cleanup._currentness = object.__new__(
                SequentialRunResponseConstructionInitialCurrentnessCustody
            )
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._currentness = None
            cleanup._transition = _released_foreign_transition()
            self.assertIsNone(_publication_state(handoff, approved))
            cleanup._transition = None
            foreign_transition = _released_foreign_transition()
            with handoff._lock:
                handoff._transition = foreign_transition
            self.assertIsNone(_publication_state(handoff, approved))
            with handoff._lock:
                handoff._transition = transition
            terminal._identity = (identity[0], *identity[1:5], "disabled")
            if terminal._identity == identity:
                terminal._identity = (identity[0], *identity[1:5], "bound")
            self.assertIsNone(_publication_state(handoff, approved))
            terminal._identity = identity
            self.assertEqual(_publication_state(handoff, approved), "cleanup_required")
            projected = handoff.claim_cleanup_terminal_projection()
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_cleanup_terminal_ack_reclaims_exact_result_after_handoff_phase_loss(
        self,
    ) -> None:
        acknowledge = terminal_service._acknowledge_session_cleanup_terminal_projection
        lines, first_line = inspect.getsourcelines(acknowledge)
        target = first_line + next(
            index
            for index, line in enumerate(lines)
            if 'handoff._state = "terminal_projection_acknowledged"' in line
        )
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
                    patch.object(
                        session_service,
                        "_transaction_utc_timestamp",
                        return_value=arranged.postapproval_at,
                    ),
                    patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        publication_target,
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
                projected = handoff.claim_cleanup_terminal_projection()
                lifecycle_counts = _lifecycle_counts(arranged.base.app_home)
                interrupted = False

                def interrupt_before_handoff_phase(frame: object, event: str, _arg: object):
                    nonlocal interrupted
                    if (
                        not interrupted
                        and event == "line"
                        and frame.f_code is acknowledge.__code__
                        and frame.f_lineno == target
                    ):  # type: ignore[attr-defined]
                        interrupted = True
                        sys.settrace(None)
                        raise KeyboardInterrupt
                    return interrupt_before_handoff_phase

                sys.settrace(interrupt_before_handoff_phase)
                try:
                    with self.assertRaises(KeyboardInterrupt):
                        handoff.acknowledge_cleanup_terminal_projection(projected)
                finally:
                    sys.settrace(None)
                self.assertTrue(interrupted)
                self.assertEqual(handoff._state, "terminal_projection_claimed")
                self.assertEqual(handoff._terminal_projection._state, "acknowledged")
                self.assertIs(handoff._terminal_result, projected)
                retry = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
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
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
            with (
                patch.object(
                    session_service,
                    "_transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_mark_lifecycle_committed",
                    side_effect=KeyboardInterrupt,
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
            self.assertEqual(result.state, "cleanup_required")
            cleanup = handoff.claim_cleanup_required()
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
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            approved = _approved(arranged)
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

    def test_uncommitted_terminal_identity_scrub_replays_before_phase_publication(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            aggregate_type = (
                recovery_service._SequentialResponseConstructionPreLiveRecoveryAggregate
            )
            original_deposit = aggregate_type._deposit

            def deposit_then_interrupt(owner: object, record: object) -> None:
                original_deposit(owner, record)  # type: ignore[arg-type]
                raise KeyboardInterrupt

            with (
                patch.object(
                    session_service,
                    "_transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(aggregate_type, "_deposit", new=deposit_then_interrupt),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )
            self.assertEqual(result.state, "cleanup_required")
            cleanup = handoff.claim_cleanup_required()
            handoff.acknowledge_cleanup_required(cleanup)
            terminal = handoff._terminal_projection
            terminal_type = (
                terminal_service._SequentialResponseConstructionSessionTerminalProjectionCustody
            )
            complete = terminal_type._complete_uncommitted_cleanup
            lines, first_line = inspect.getsourcelines(complete)
            target = first_line + next(
                index
                for index, line in enumerate(lines)
                if 'self._state = "cleanup_settled"' in line
            )

            def interrupt_before_phase(frame: object, event: str, _arg: object):
                if (
                    event == "line"
                    and frame.f_code is complete.__code__
                    and frame.f_lineno == target
                ):  # type: ignore[attr-defined]
                    sys.settrace(None)
                    raise KeyboardInterrupt
                return interrupt_before_phase

            sys.settrace(interrupt_before_phase)
            try:
                with self.assertRaises(KeyboardInterrupt):
                    _settle_sequential_response_construction_session_cleanup(cleanup)
            finally:
                sys.settrace(None)
            self.assertEqual(terminal._state, "commit_unknown")
            self.assertIsNone(terminal._identity)
            self.assertIsNone(_publication_state(handoff, handoff._approved_destination))
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            self.assertEqual(terminal._state, "cleanup_settled")
            self.assertIsNone(terminal._identity)
            self.assertEqual(
                _publication_state(handoff, handoff._approved_destination),
                "cleanup_required",
            )
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertFalse(projected.lifecycle_present)
            handoff.acknowledge_cleanup_terminal_projection(projected)


if __name__ == "__main__":
    unittest.main()
