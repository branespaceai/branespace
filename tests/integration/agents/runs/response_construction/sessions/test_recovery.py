from __future__ import annotations

import inspect
import os
import select
import signal
import sys
import tempfile
import unittest
import warnings
from contextlib import suppress
from copy import copy, deepcopy
from dataclasses import replace
from pathlib import Path
from pickle import dumps
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.session import (
    failure_cleanup as failure_cleanup,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    initialization as session_service,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    recovery as recovery_service,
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


class _LockTrap:
    def __init__(self) -> None:
        self.entered = False

    def __enter__(self):
        self.entered = True
        raise AssertionError("process guard attempted an inherited lock")

    def __exit__(self, *_values: object) -> None:
        return None


class _TailPublicationExitInterrupt:
    def __init__(self, *, lock: object, handoff: object, state: str) -> None:
        self._lock = lock
        self._handoff = handoff
        self._state = state
        self.interrupted = False

    def __enter__(self):
        self._lock.acquire()  # type: ignore[attr-defined]
        return self

    def __exit__(self, *_values: object) -> None:
        self._lock.release()  # type: ignore[attr-defined]
        caller = sys._getframe(1)
        if (
            not self.interrupted
            and caller.f_code is session_service._publish_tail_cleanup.__code__
            and self._handoff._state == self._state  # type: ignore[attr-defined]
        ):
            self.interrupted = True
            raise KeyboardInterrupt

    def __getattr__(self, name: str):
        return getattr(self._lock, name)


class SequentialResponseConstructionSessionRecoveryTests(unittest.TestCase):
    def test_recovery_aggregate_rejects_process_mismatch_before_lock(self) -> None:
        terminal = terminal_projection._mint_session_terminal_projection_candidate(
            challenge_id="challenge",
            invocation_id="invocation",
            job_id="job",
            run_id="run",
            delegation_id="delegation",
            memory_mode="disabled",
        )
        aggregate = recovery_service._open_pre_live_session_recovery_aggregate(
            handoff=object(),
            terminal_projection=terminal,
        )
        lock = _LockTrap()
        aggregate._lock = lock
        with (
            patch.object(
                recovery_service,
                "getpid",
                return_value=aggregate._owner_process_id + 1,
            ),
            self.assertRaises(RuntimeError),
        ):
            aggregate._claim_record()
        self.assertFalse(lock.entered)

    def test_commit_unknown_retains_cleanup_until_strict_readback_proves_commit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            before = _lifecycle_counts(arranged.base.app_home)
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
                    "_strict_session_initialization_readback",
                    side_effect=RuntimeError("readback remains uncertain"),
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )
                self.assertEqual(result.state, "cleanup_required")
                self.assertEqual(
                    _lifecycle_counts(arranged.base.app_home),
                    tuple(value + 1 for value in before),
                )
                cleanup = handoff.claim_cleanup_required()
                handoff.acknowledge_cleanup_required(cleanup)
                self.assertFalse(_settle_sequential_response_construction_session_cleanup(cleanup))
                with self.assertRaises(RuntimeError):
                    handoff.settle_pre_lifecycle_abandon()
                with self.assertRaises(RuntimeError):
                    handoff.claim_cleanup_terminal_projection()

            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertTrue(projected.lifecycle_present)
            self.assertEqual(projected.state.value, "outcome_unknown")
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_recovery_aggregate_survives_repeated_cleanup_constructor_deposit_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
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
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )
                self.assertEqual(result.state, "cleanup_required")
                self.assertEqual(handoff._state, "published_cleanup_recovery_required")
                self.assertIsNone(handoff._cleanup)
                aggregate = handoff._pre_live_recovery
                record = aggregate._claim_record()
                with self.assertRaises(RuntimeError):
                    handoff.claim_cleanup_required()
                self.assertIs(handoff._pre_live_recovery, aggregate)
                self.assertIs(aggregate._claim_record(), record)

            for value in (aggregate, record):
                self.assertNotIn(str(arranged.base.app_home), repr(value))
                for copier in (copy, deepcopy, dumps):
                    with self.assertRaises(TypeError):
                        copier(value)
            cleanup = handoff.claim_cleanup_required()
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertTrue(projected.lifecycle_present)
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_recovery_required_publication_return_loss_is_authoritative(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            publish = failure_cleanup._publish_pre_live_cleanup_recovery_required
            lines, first_line = inspect.getsourcelines(publish)
            target_line = first_line + next(
                index for index, line in enumerate(lines) if line.strip() == "return True"
            )

            def interrupt_after_publication(frame: object, event: str, _arg: object):
                if (
                    event == "line"
                    and frame.f_code is publish.__code__  # type: ignore[attr-defined]
                    and frame.f_lineno == target_line  # type: ignore[attr-defined]
                ):
                    sys.settrace(None)
                    raise KeyboardInterrupt
                return interrupt_after_publication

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
                sys.settrace(interrupt_after_publication)
                try:
                    result = _initialize_approved_sequential_response_construction_agent_session(
                        approved=_approved(arranged),
                        handoff=handoff,
                    )
                finally:
                    sys.settrace(None)

            self.assertEqual(result.state, "cleanup_required")
            self.assertEqual(handoff._state, "published_cleanup_recovery_required")
            self.assertEqual(handoff._pre_live_recovery._state, "proof_deposited")
            cleanup = handoff.claim_cleanup_required()
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertTrue(projected.lifecycle_present)
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_rolled_back_recovery_record_projects_proven_no_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            before = _lifecycle_counts(arranged.base.app_home)
            aggregate_type = (
                recovery_service._SequentialResponseConstructionPreLiveRecoveryAggregate
            )
            deposit = aggregate_type._deposit
            captured: list[tuple[object, object]] = []

            def deposit_then_interrupt(owner: object, record: object) -> None:
                deposit(owner, record)  # type: ignore[arg-type]
                captured.append((owner, record))
                self.assertEqual(owner._journal, ("proof_deposited", record))  # type: ignore[attr-defined]
                raise KeyboardInterrupt

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    aggregate_type,
                    "_deposit",
                    new=deposit_then_interrupt,
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )

            self.assertEqual(result.state, "cleanup_required")
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0][0]._journal, ("proof_deposited", captured[0][1]))
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)
            cleanup = handoff.claim_cleanup_required()
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertFalse(projected.lifecycle_present)
            self.assertEqual(projected.state.value, "unavailable")
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_interrupt_before_recovery_deposit_remains_pre_lifecycle_abandonable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            before = _lifecycle_counts(arranged.base.app_home)

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    session_service,
                    "_deposit_pre_live_session_recovery_record",
                    side_effect=KeyboardInterrupt,
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )

            self.assertEqual(result.state, "unavailable")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)
            self.assertEqual(handoff._pre_live_recovery._state, "new")
            self.assertEqual(handoff._terminal_projection._state, "candidate")
            self.assertIsNotNone(handoff._transition)
            self.assertTrue(handoff.settle_pre_lifecycle_abandon())
            self.assertEqual(handoff._state, "abandoned")
            self.assertIsNone(handoff._pre_live_recovery)
            self.assertIsNone(handoff._terminal_projection)
            self.assertIsNone(handoff._transition)

    def test_initialized_publication_return_loss_returns_initialized(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            publish = (
                SequentialResponseConstructionSessionInitializationHandoff._publish_initialized
            )

            def publish_then_interrupt(owner: object) -> None:
                publish(owner)
                raise KeyboardInterrupt

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_publish_initialized",
                    new=publish_then_interrupt,
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )

            self.assertEqual(result.state, "initialized")
            live = handoff.claim_initialized()
            handoff.acknowledge_initialized(live)
            self.assertTrue(
                _settle_sequential_response_construction_session_cleanup(
                    live._session_tail_cleanup_backstop
                )
            )

    def test_tail_publication_inspection_return_loss_and_whole_retry_are_authoritative(
        self,
    ) -> None:
        for expected in ("initialized", "cleanup_required"):
            with (
                self.subTest(expected=expected),
                tempfile.TemporaryDirectory() as temporary,
                _arranged(Path(temporary)) as arranged,
            ):
                handoff = SequentialResponseConstructionSessionInitializationHandoff()
                approved = _approved(arranged)
                lock = _TailPublicationExitInterrupt(
                    lock=handoff._lock,
                    handoff=handoff,
                    state=(
                        "published_initialized"
                        if expected == "initialized"
                        else "published_cleanup_required"
                    ),
                )
                handoff._lock = lock
                publish = (
                    SequentialResponseConstructionSessionInitializationHandoff._publish_initialized
                )

                def publish_then_interrupt(owner: object, *, _publish=publish) -> None:
                    _publish(owner)
                    raise KeyboardInterrupt

                patcher = (
                    patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        "_publish_initialized",
                        new=publish_then_interrupt,
                    )
                    if expected == "initialized"
                    else patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        "_publish_initialized",
                        side_effect=KeyboardInterrupt,
                    )
                )
                with (
                    patch.object(
                        SQLiteConversationSession,
                        "transaction_utc_timestamp",
                        return_value=arranged.postapproval_at,
                    ),
                    patcher,
                ):
                    result = _initialize_approved_sequential_response_construction_agent_session(
                        approved=approved,
                        handoff=handoff,
                    )

                self.assertTrue(lock.interrupted)
                self.assertEqual(result.state, expected)
                replay = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
                self.assertEqual(replay.state, expected)
                if expected == "initialized":
                    live = handoff.claim_initialized()
                    cleanup = live._session_tail_cleanup_backstop
                    handoff.acknowledge_initialized(live)
                else:
                    cleanup = handoff.claim_cleanup_required()
                    handoff.acknowledge_cleanup_required(cleanup)
                self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
                if expected == "cleanup_required":
                    projected = handoff.claim_cleanup_terminal_projection()
                    handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_full_and_pre_live_cleanup_publication_return_loss_are_authoritative(self) -> None:
        for stage in ("full", "pre_live"):
            with (
                self.subTest(stage=stage),
                tempfile.TemporaryDirectory() as temporary,
                _arranged(Path(temporary)) as arranged,
            ):
                handoff = SequentialResponseConstructionSessionInitializationHandoff()
                publish = SequentialResponseConstructionSessionInitializationHandoff._publish_cleanup_required

                def publish_then_interrupt(
                    owner: object,
                    *,
                    _publish: object = publish,
                ) -> None:
                    _publish(owner)  # type: ignore[operator]
                    raise KeyboardInterrupt

                patches = [
                    patch.object(
                        SQLiteConversationSession,
                        "transaction_utc_timestamp",
                        return_value=arranged.postapproval_at,
                    ),
                    patch.object(
                        SequentialResponseConstructionSessionInitializationHandoff,
                        "_publish_cleanup_required",
                        new=publish_then_interrupt,
                    ),
                ]
                if stage == "full":
                    patches.append(
                        patch.object(
                            SequentialResponseConstructionSessionInitializationHandoff,
                            "_publish_initialized",
                            side_effect=KeyboardInterrupt,
                        )
                    )
                else:
                    patches.append(
                        patch.object(
                            SequentialResponseConstructionSessionInitializationHandoff,
                            "_mark_lifecycle_committed",
                            side_effect=KeyboardInterrupt,
                        )
                    )
                with patches[0], patches[1], patches[2]:
                    result = _initialize_approved_sequential_response_construction_agent_session(
                        approved=_approved(arranged),
                        handoff=handoff,
                    )
                self.assertEqual(result.state, "cleanup_required")
                self.assertEqual(handoff._state, "published_cleanup_required")
                cleanup = handoff.claim_cleanup_required()
                handoff.acknowledge_cleanup_required(cleanup)
                self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
                projected = handoff.claim_cleanup_terminal_projection()
                handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_post_live_split_clear_replays_remaining_currentness_and_registry_phase(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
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
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )
            self.assertEqual(result.state, "cleanup_required")
            cleanup = handoff.claim_cleanup_required()
            handoff.acknowledge_cleanup_required(cleanup)
            retained_currentness = cleanup._currentness
            lines, first_line = inspect.getsourcelines(type(cleanup)._settle)
            target_line = first_line + next(
                index for index, line in enumerate(lines) if "self._currentness = None" in line
            )

            def interrupt_before_currentness_clear(frame: object, event: str, _arg: object):
                if (
                    event == "line"
                    and frame.f_code is type(cleanup)._settle.__code__  # type: ignore[attr-defined]
                    and frame.f_lineno == target_line  # type: ignore[attr-defined]
                ):
                    sys.settrace(None)
                    raise KeyboardInterrupt
                return interrupt_before_currentness_clear

            sys.settrace(interrupt_before_currentness_clear)
            try:
                with self.assertRaises(KeyboardInterrupt):
                    _settle_sequential_response_construction_session_cleanup(cleanup)
            finally:
                sys.settrace(None)
            self.assertIsNone(cleanup._live)
            self.assertIs(cleanup._currentness, retained_currentness)
            self.assertTrue(cleanup._registry_owned)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            self.assertIsNone(cleanup._currentness)
            self.assertFalse(cleanup._registry_owned)
            projected = handoff.claim_cleanup_terminal_projection()
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_existing_terminal_candidate_rejects_foreign_lifecycle_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            before = _lifecycle_counts(arranged.base.app_home)
            bind = (
                SequentialResponseConstructionSessionInitializationHandoff._bind_lifecycle_candidate
            )

            def bind_with_foreign_job(owner: object, **values: str) -> None:
                foreign = dict(values)
                foreign["job_id"] = "foreign-job"
                with owner._lock:  # type: ignore[attr-defined]
                    owner._terminal_projection = (  # type: ignore[attr-defined]
                        terminal_projection._mint_session_terminal_projection_candidate(**foreign)
                    )
                bind(owner, **values)

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_bind_lifecycle_candidate",
                    new=bind_with_foreign_job,
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )
            self.assertEqual(result.state, "unavailable")
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)
            self.assertTrue(handoff.settle_pre_lifecycle_abandon())

    def test_recovery_record_rejects_foreign_valid_job_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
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
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )
            self.assertEqual(result.state, "cleanup_required")
            cleanup = handoff.claim_cleanup_required()
            record = cleanup._commit_proof
            foreign_job = replace(record[3], id="foreign-job")
            with self.assertRaises(RuntimeError):
                recovery_service._deposit_pre_live_session_recovery_record(
                    handoff,
                    app_home=record[0],
                    challenge=record[1],
                    currentness=cleanup._currentness,
                    receipt=record[2],
                    job=foreign_job,
                    run=record[4],
                    delegation=record[5],
                    initiator=record[6],
                    binding=record[7],
                    authority_scope=record[8],
                    storage_provider=record[9],
                    expected_history=record[10],
                )
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_transition_release_replays_after_effect_completed_before_interrupt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=arranged.postapproval_at,
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )
            self.assertEqual(result.state, "initialized")
            live = handoff.claim_initialized()
            handoff.acknowledge_initialized(live)
            cleanup = live._session_tail_cleanup_backstop
            transition = cleanup._transition
            gate_type = type(transition._gate)
            release_gate = gate_type.__exit__
            attempts = 0

            def release_then_interrupt(owner: object, *values: object) -> None:
                nonlocal attempts
                release_gate(owner, *values)
                attempts += 1
                if attempts == 1:
                    raise KeyboardInterrupt

            with patch.object(gate_type, "__exit__", new=release_then_interrupt):
                with self.assertRaises(KeyboardInterrupt):
                    transition.release()
                self.assertFalse(transition._released)
                self.assertFalse(transition._gate.is_owned_by_current_thread())
                transition.release()
            self.assertTrue(transition._released)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))

    @unittest.skipUnless(hasattr(os, "fork"), "requires fork")
    def test_forked_direct_scrub_rejects_before_inherited_cleanup_lock(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=arranged.postapproval_at,
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=_approved(arranged),
                    handoff=handoff,
                )
            self.assertEqual(result.state, "initialized")
            live = handoff.claim_initialized()
            handoff.acknowledge_initialized(live)
            cleanup = live._session_tail_cleanup_backstop
            read_fd, write_fd = os.pipe()
            cleanup._lock.acquire()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                child_pid = os.fork()
            if child_pid == 0:
                os.close(read_fd)
                try:
                    cleanup._scrub_completed_handoff_aliases()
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
                    os.kill(child_pid, signal.SIGKILL)
                    self.fail("forked cleanup scrub blocked on an inherited lock")
                self.assertEqual(os.read(read_fd, 64), b"rejected")
            finally:
                cleanup._lock.release()
                os.close(read_fd)
                os.waitpid(child_pid, 0)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))


if __name__ == "__main__":
    unittest.main()
