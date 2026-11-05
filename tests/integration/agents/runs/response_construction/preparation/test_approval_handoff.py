from __future__ import annotations

import copy
import os
import pickle
import select
import signal
import tempfile
import unittest
import warnings
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.initial import (
    approval_abandon as approval_abandon,
)
from branespace.app.services.agents.runs.sequential.construction.initial import (
    approved_session_handoff as approval_handoff,
)
from branespace.app.services.agents.runs.sequential.construction.initial import (
    challenge as challenge_service,
)
from branespace.app.services.agents.runs.sequential.construction.initial import (
    challenge_persistence as persistence,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    ApprovedSequentialRunResponseConstructionInitialChallenge,
    SequentialRunResponseConstructionInitialChallengeResult,
    SequentialRunResponseConstructionInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
)
from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
    _initialize_approved_sequential_response_construction_agent_session,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    invalidate_sequential_run_response_construction_challenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from tests.integration.agents.runs.response_construction.preparation.test_initial_challenge import (
    _arranged,
    _destination,
    _present,
    _Terminal,
)
from tests.integration.agents.runs.response_construction.preparation.test_preparation import (
    _arranged_bound_response_construction,
)


class SequentialResponseConstructionApprovalHandoffTests(unittest.TestCase):
    def test_durable_approval_resumes_across_each_publication_interruption(self) -> None:
        for stage in ("deposit", "currentness_marker", "publish_return"):
            with (
                self.subTest(stage=stage),
                tempfile.TemporaryDirectory() as temporary,
                _arranged(Path(temporary)) as arranged,
            ):
                destination = _destination()
                terminal = _Terminal(True)
                target, replacement = _interruption(stage)
                with patch.object(target[0], target[1], side_effect=replacement):
                    if stage == "currentness_marker":
                        interrupted = _present(
                            arranged,
                            terminal=terminal,
                            destination=destination,
                        )
                        self.assertIs(
                            interrupted.state,
                            SequentialRunResponseConstructionInitialChallengeState.OUTCOME_UNKNOWN,
                        )
                    else:
                        with self.assertRaisesRegex(
                            RuntimeError,
                            "^selected v2 initial Run challenge is unavailable\\.$",
                        ):
                            _present(
                                arranged,
                                terminal=terminal,
                                destination=destination,
                            )
                durable = persistence.read_durable_sequential_run_response_construction_challenge(
                    app_home=arranged.base.app_home,
                    storage_provider=runtime_storage_provider(
                        arranged.base.app_home, arranged.mounted.loading_result
                    ),
                    expected_history=None,
                    challenge_id=arranged.prepared.challenge.challenge_id,
                )
                self.assertIs(durable.state, SequentialRunSupervisedChallengeState.APPROVED)
                self.assertEqual(terminal.calls, 1)
                self.assertIn(destination._state, {"deposited", "published"})

                retry_terminal = _Terminal(True)
                resumed = _present(
                    arranged,
                    terminal=retry_terminal,
                    destination=destination,
                )
                self.assertIs(
                    resumed.state,
                    SequentialRunResponseConstructionInitialChallengeState.APPROVED,
                )
                self.assertIsNone(resumed.challenge)
                self.assertEqual(retry_terminal.calls, 0)
                self.assertEqual(destination._state, "published")
                self.assertIs(destination._source, arranged.owner)

    def test_approved_destination_is_opaque_and_result_matrix_is_closed(self) -> None:
        destination = _destination()
        for copier in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                copier(destination)
        exact = SequentialRunResponseConstructionInitialChallengeResult(
            state=SequentialRunResponseConstructionInitialChallengeState.APPROVED,
        )
        self.assertIsNone(exact.challenge)
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            with self.assertRaises(TypeError):
                SequentialRunResponseConstructionInitialChallengeResult(
                    state=SequentialRunResponseConstructionInitialChallengeState.APPROVED,
                    challenge=arranged.prepared.challenge,
                )
            with self.assertRaises(TypeError):
                SequentialRunResponseConstructionInitialChallengeResult(
                    state=SequentialRunResponseConstructionInitialChallengeState.APPROVAL_DENIED,
                )
            replaced = invalidate_sequential_run_response_construction_challenge(
                arranged.prepared.challenge,
                invalidation_code=(
                    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED
                ),
                transitioned_at=arranged.approved_at,
            )
            with self.assertRaises(TypeError):
                SequentialRunResponseConstructionInitialChallengeResult(
                    state=SequentialRunResponseConstructionInitialChallengeState.APPROVAL_DENIED,
                    challenge=replaced,
                )

    def test_wrong_thread_claim_is_fixed_clean_and_does_not_burn_destination(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            destination = _destination()
            approved = _present(
                arranged,
                terminal=_Terminal(True),
                destination=destination,
            )
            self.assertIs(
                approved.state,
                SequentialRunResponseConstructionInitialChallengeState.APPROVED,
            )
            duplicate_terminal = _Terminal(True)
            duplicate = _present(
                arranged,
                terminal=duplicate_terminal,
                destination=_destination(),
            )
            self.assertIs(
                duplicate.state,
                SequentialRunResponseConstructionInitialChallengeState.UNAVAILABLE,
            )
            self.assertEqual(duplicate_terminal.calls, 0)
            self.assertEqual(destination._state, "published")
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            handoff._bind_approved_destination(destination)
            with ThreadPoolExecutor(max_workers=1) as executor:
                raised = executor.submit(
                    _capture_wrong_thread_claim,
                    destination,
                    handoff,
                ).result()
            self.assertIs(type(raised), RuntimeError)
            self.assertEqual(
                str(raised),
                "selected v2 initial Run challenge is unavailable.",
            )
            self.assertIsNone(raised.__cause__)
            self.assertIsNone(raised.__context__)
            traceback = raised.__traceback__
            retained: list[object] = []
            while traceback is not None:
                if traceback.tb_frame.f_globals.get("__name__", "").startswith("branespace."):
                    retained.extend(traceback.tb_frame.f_locals.values())
                traceback = traceback.tb_next
            self.assertNotIn(destination, retained)
            self.assertNotIn(arranged.prepare_result, retained)
            self.assertNotIn(str(arranged.base.app_home), repr(retained))
            claimed = destination._claim_for_session_initialization(handoff=handoff)
            self.assertEqual(len(claimed), 9)
            self.assertIs(claimed[2], arranged.prepared.token_custody)
            with suppress(BaseException):
                challenge_service._revoke_registered(
                    app_home=arranged.base.app_home,
                    registered=arranged.prepared.challenge,
                )
            with suppress(BaseException):
                claimed[3]._revoke_for_live_challenge_registry()

    @unittest.skipUnless(hasattr(os, "fork"), "requires fork")
    def test_forked_claim_rejects_before_inherited_prepared_source_lock(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            source = arranged.owner
            destination = _destination()
            read_fd, write_fd = os.pipe()
            source._lock.acquire()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                child_pid = os.fork()
            if child_pid == 0:
                os.close(read_fd)
                try:
                    source._claim_for_presentation(destination=destination)
                except RuntimeError:
                    outcome = b"rejected"
                except BaseException:
                    outcome = b"wrong-error"
                else:
                    outcome = b"claimed"
                with suppress(BaseException):
                    os.write(write_fd, outcome)
                os._exit(0)
            os.close(write_fd)
            try:
                ready, _, _ = select.select([read_fd], [], [], 2.0)
                if not ready:
                    os.kill(child_pid, signal.SIGKILL)
                    self.fail("forked authority claim blocked on an inherited lock")
                self.assertEqual(os.read(read_fd, 64), b"rejected")
            finally:
                source._lock.release()
                os.close(read_fd)
                os.waitpid(child_pid, 0)

    def test_session_ack_replays_terminal_source_and_destination_scrubs(self) -> None:
        for target_name, after_scrub in (
            ("_scrub_source", False),
            ("_scrub_source", True),
            ("_scrub_destination", False),
            ("_scrub_destination", True),
        ):
            with (
                self.subTest(target=target_name, after_scrub=after_scrub),
                tempfile.TemporaryDirectory() as temporary,
                _arranged(Path(temporary)) as arranged,
            ):
                destination = _destination()
                approved = _present(
                    arranged,
                    terminal=_Terminal(True),
                    destination=destination,
                )
                self.assertIs(
                    approved.state,
                    SequentialRunResponseConstructionInitialChallengeState.APPROVED,
                )
                handoff = SequentialResponseConstructionSessionInitializationHandoff()
                with patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ):
                    initialized = (
                        _initialize_approved_sequential_response_construction_agent_session(
                            approved=destination,
                            handoff=handoff,
                        )
                    )
                self.assertEqual(initialized.state, "initialized")
                live = handoff.claim_initialized()
                exact_scrub = getattr(approval_handoff, target_name)

                def interrupted(
                    owner: object,
                    *,
                    _after_scrub: bool = after_scrub,
                    _exact_scrub: object = exact_scrub,
                ) -> None:
                    if _after_scrub:
                        _exact_scrub(owner)  # type: ignore[operator]
                    raise KeyboardInterrupt

                with (
                    patch.object(approval_handoff, target_name, side_effect=interrupted),
                    self.assertRaisesRegex(
                        RuntimeError,
                        "^selected v2 initial Run challenge is unavailable\\.$",
                    ),
                ):
                    handoff.acknowledge_initialized(live)

                handoff.acknowledge_initialized(live)
                self.assertEqual(handoff._state, "acknowledged")
                self.assertEqual(arranged.owner._state, "acknowledged")
                self.assertEqual(destination._state, "acknowledged")
                self.assertIsNone(arranged.owner._approval_destination)
                self.assertIsNone(destination._source)
                self.assertIsNone(destination._source_seal)
                self.assertIsNone(destination._session_handoff)
                with suppress(BaseException):
                    live._revoke_after_execution()

    def test_local_cli_abandon_requires_cleanup_proof_and_replays_terminal_scrub(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            destination = _destination()
            arranged.owner._claim_for_presentation(destination=destination)
            exact_cleanup = approval_abandon._drive_prepared_source_cleanup

            def interrupted_cleanup(owner: object) -> None:
                if not exact_cleanup(owner):
                    raise AssertionError("exact selected-v2 cleanup was not proven")
                raise KeyboardInterrupt

            with (
                patch.object(
                    approval_abandon,
                    "_drive_prepared_source_cleanup",
                    side_effect=interrupted_cleanup,
                ),
                self.assertRaisesRegex(
                    RuntimeError,
                    "^selected v2 initial Run challenge is unavailable\\.$",
                ),
            ):
                arranged.owner._complete_approval_abandon(destination)
            self.assertIs(arranged.owner._approval_destination, destination)
            self.assertIs(destination._source, arranged.owner)
            exact_scrub = approval_handoff._scrub_source

            def interrupted(owner: object) -> None:
                exact_scrub(owner)
                raise KeyboardInterrupt

            with (
                patch.object(approval_handoff, "_scrub_source", side_effect=interrupted),
                self.assertRaisesRegex(
                    RuntimeError,
                    "^selected v2 initial Run challenge is unavailable\\.$",
                ),
            ):
                arranged.owner._complete_approval_abandon(destination)

            arranged.owner._complete_approval_abandon(destination)
            arranged.owner._complete_approval_abandon(destination)
            self.assertEqual(arranged.owner._state, "abandoned")
            self.assertEqual(destination._state, "abandoned")
            self.assertIsNone(arranged.owner._prepare_result)
            self.assertIsNone(arranged.owner._approval_destination)
            self.assertIsNone(destination._source)

    def test_local_cli_abandon_retries_currentness_without_repeating_memory_cleanup(self) -> None:
        with _arranged_bound_response_construction() as arranged:
            destination = arranged.approved
            source = destination._source
            currentness = destination._currentness
            memory_owner = destination._memory_owner
            from branespace.app.services.agents.runs.sequential.construction.initial import (
                challenge_memory as challenge_memory,
            )

            with (
                patch.object(
                    challenge_memory,
                    "_revoke_initial_currentness_attempt",
                    return_value=True,
                ),
                self.assertRaisesRegex(
                    RuntimeError,
                    "^selected v2 initial Run challenge is unavailable\\.$",
                ),
            ):
                source._complete_approval_abandon(destination)

            self.assertNotEqual(currentness._state, "revoked")
            self.assertEqual(memory_owner._state, "revoked")
            self.assertIs(source._memory_owner, memory_owner)
            source._complete_approval_abandon(destination)
            self.assertEqual(currentness._state, "revoked")
            self.assertEqual(source._state, "abandoned")
            self.assertEqual(destination._state, "abandoned")


def _capture_wrong_thread_claim(
    destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    handoff: SequentialResponseConstructionSessionInitializationHandoff,
) -> BaseException:
    try:
        destination._claim_for_session_initialization(handoff=handoff)
    except BaseException as raised:
        return raised
    raise AssertionError("cross-thread approval claim unexpectedly succeeded")


def _interruption(stage: str):
    if stage == "deposit":
        exact = challenge_service._deposit_approved_response_construction_session_handoff

        def interrupted(*args: object, **values: object) -> bool:
            deposited = exact(*args, **values)  # type: ignore[arg-type]
            if not deposited:
                raise AssertionError("approved continuation was not deposited")
            raise KeyboardInterrupt

        return (
            challenge_service,
            "_deposit_approved_response_construction_session_handoff",
        ), interrupted
    if stage == "currentness_marker":
        exact = approval_handoff._transition_currentness_to_approved

        def interrupted(currentness: object) -> bool:
            transitioned = exact(currentness)
            if not transitioned:
                raise AssertionError("approved currentness marker was not published")
            raise KeyboardInterrupt

        return (approval_handoff, "_transition_currentness_to_approved"), interrupted
    if stage == "publish_return":
        exact = challenge_service._publish_approved_response_construction_session_handoff

        def interrupted(*args: object, **values: object) -> bool:
            published = exact(*args, **values)  # type: ignore[arg-type]
            if not published:
                raise AssertionError("approved continuation was not published")
            raise KeyboardInterrupt

        return (
            challenge_service,
            "_publish_approved_response_construction_session_handoff",
        ), interrupted
    raise AssertionError("unknown approval interruption stage")


if __name__ == "__main__":
    unittest.main()
