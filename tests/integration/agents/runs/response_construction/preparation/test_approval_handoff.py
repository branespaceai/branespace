from __future__ import annotations

import os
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
from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    ApprovedSequentialRunResponseConstructionInitialChallenge,
    SequentialRunResponseConstructionInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from tests.integration.agents.runs.response_construction.preparation.test_initial_challenge import (
    _arranged,
    _destination,
    _present,
    _read_challenge,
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
                durable = _read_challenge(arranged, arranged.prepared.challenge)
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
