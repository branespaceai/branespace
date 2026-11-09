from __future__ import annotations

import copy
import multiprocessing
import pickle
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpChallengeOwnerUnavailableError,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpFreshRowDisposition,
)
from branespace.app.services.agents.runs.sequential.http.construction.handoff import (
    SequentialHttpResponseConstructionHandoffUnavailable,
    _build_sequential_http_response_construction_result_bytes,
    _mint_sequential_http_response_construction_metadata_handoff,
    _mint_sequential_http_response_construction_outcome_unknown_handoff,
    _mint_sequential_http_response_construction_terminal_handoff,
    _prebuild_sequential_http_response_construction_result,
)
from branespace.app.services.agents.runs.sequential.http.construction.idempotency import (
    SequentialHttpConstructionIdempotencyTerminalEvidence,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
    AgentRunSequentialPublicResponseDisclosure,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandDuplicateState,
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from tests.integration.agents.runs.response_construction.http.test_release_custody import (
    _LATER,
    _construction_input,
    _id,
    _minted,
    _v2_packet,
)
from tests.support.substrate.home import initialized_home

_PATH_CANARY = "PRIVATE_PATH_CANARY"
_PROCESS_RELEASE = "release"
_PROCESS_REVOCATION = "revocation"


def _forked_terminal_attempt(
    *,
    action: str,
    custody: object,
    prebuilt: object | None,
    barrier: object,
    wait_for: object | None,
    signal: object | None,
    sender: object,
) -> None:
    """Exercise one inherited stale owner against the durable SQLite CAS."""

    try:
        barrier.wait(timeout=5.0)  # type: ignore[attr-defined]
        if wait_for is not None and not wait_for.wait(5.0):  # type: ignore[attr-defined]
            raise RuntimeError("process terminal ordering was not released")
        body = None
        if action == _PROCESS_RELEASE:
            evidence = custody.claim_release(now=_LATER)  # type: ignore[attr-defined]
            if evidence.release_claim_proven:
                handoff = _mint_sequential_http_response_construction_terminal_handoff(
                    prebuilt=prebuilt,
                    evidence=evidence,
                    release_custody=custody,
                )
                body = handoff.take().body
        elif action == _PROCESS_REVOCATION:
            evidence = custody.fail(  # type: ignore[attr-defined]
                failure_state=(
                    AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD
                ),
                now=_LATER,
            )
        else:
            raise RuntimeError("unknown process terminal action")
        sender.send(  # type: ignore[attr-defined]
            (
                action,
                evidence.finalization_proven,
                evidence.disposition.value,
                body,
            )
        )
    except BaseException as error:
        sender.send(  # type: ignore[attr-defined]
            ("error", type(error).__name__, None, None)
        )
    finally:
        if signal is not None:
            signal.set()  # type: ignore[attr-defined]
        sender.close()  # type: ignore[attr-defined]


class SequentialResponseConstructionHttpHandoffTests(unittest.TestCase):
    def test_metadata_handoff_is_correlated_canonical_and_creator_thread_one_use(
        self,
    ) -> None:
        command_input = _construction_input(_v2_packet(challenge_ordinal=41))
        result = _duplicate_in_progress(command_input)
        handoff = _mint_sequential_http_response_construction_metadata_handoff(
            command_input=command_input,
            result=result,
        )
        self.assertNotIn(command_input.authority_scope, repr(handoff))
        for copier in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.subTest(copier=copier.__name__), self.assertRaises(TypeError):
                copier(handoff)

        wrong_thread_errors: list[BaseException] = []

        def wrong_thread_take() -> None:
            try:
                handoff.take()
            except BaseException as error:
                wrong_thread_errors.append(error)

        worker = Thread(target=wrong_thread_take)
        worker.start()
        worker.join()
        self.assertEqual(len(wrong_thread_errors), 1)
        self.assertIs(
            type(wrong_thread_errors[0]), SequentialHttpResponseConstructionHandoffUnavailable
        )

        transport = handoff.take()
        self.assertEqual(transport.status_code, 202)
        self.assertEqual(transport.content_type, "application/json")
        self.assertEqual(transport.cache_control, "no-store")
        self.assertIs(transport.state, result.state)
        self.assertEqual(
            parse_agent_run_sequential_response_construction_command_result(
                __import__("json").loads(transport.body)
            ),
            result,
        )
        self.assertNotIn(b"agent.run.sequential.command_result.v1", transport.body)
        with self.assertRaises(SequentialHttpResponseConstructionHandoffUnavailable):
            handoff.take()

    def test_metadata_factory_rejects_wrong_challenge_and_disclosure_failed_cleanly(self) -> None:
        command_input = _construction_input(_v2_packet(challenge_ordinal=42))
        other = _construction_input(_v2_packet(challenge_ordinal=43))
        with self.assertRaises(SequentialHttpResponseConstructionHandoffUnavailable) as raised:
            _mint_sequential_http_response_construction_metadata_handoff(
                command_input=command_input,
                result=_duplicate_in_progress(other),
            )
        self._assert_sanitized(raised.exception)

        with self.assertRaises(SequentialHttpResponseConstructionHandoffUnavailable):
            _build_sequential_http_response_construction_result_bytes(
                _lifecycle_result(
                    command_input,
                    state=(
                        AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_FAILED
                    ),
                    disposition=AgentRunSequentialDisclosureDisposition.FAILED,
                )
            )

    def test_proven_completed_and_failed_rows_mint_only_the_matching_prebuilt_bytes(self) -> None:
        for ordinal, state, disposition in (
            (
                51,
                AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                AgentRunSequentialDisclosureDisposition.RELEASED,
            ),
            (
                53,
                AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
                AgentRunSequentialDisclosureDisposition.WITHHELD,
            ),
        ):
            with self.subTest(state=state.value), tempfile.TemporaryDirectory() as temporary:
                home = initialized_home(Path(temporary))
                _lane, _coordinator, _reservation, custody = _minted(
                    home,
                    key=f"terminal-handoff-{ordinal}",
                    challenge_ordinal=ordinal,
                    invocation_ordinal=ordinal + 1,
                )
                command_input = _construction_input(
                    _v2_packet(challenge_ordinal=ordinal),
                    invocation_ordinal=ordinal + 1,
                )
                result = _lifecycle_result(
                    command_input,
                    state=state,
                    disposition=disposition,
                )
                canonical = _build_sequential_http_response_construction_result_bytes(result)
                prebuilt = _prebuild_sequential_http_response_construction_result(
                    command_input=command_input,
                    result=result,
                )
                replay_prebuilt = _prebuild_sequential_http_response_construction_result(
                    command_input=command_input,
                    result=result,
                )
                evidence = (
                    custody.claim_release(now=_LATER)
                    if state is AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED
                    else custody.fail(failure_state=state, now=_LATER)
                )
                handoff = _mint_sequential_http_response_construction_terminal_handoff(
                    prebuilt=prebuilt,
                    evidence=evidence,
                    release_custody=custody,
                )
                transport = handoff.take()
                self.assertEqual(transport.body, canonical)
                self.assertEqual(transport.status_code, 200 if state.value == "succeeded" else 503)

                with self.assertRaises(SequentialHttpResponseConstructionHandoffUnavailable):
                    _mint_sequential_http_response_construction_terminal_handoff(
                        prebuilt=replay_prebuilt,
                        evidence=evidence,
                        release_custody=custody,
                    )

    @unittest.skipUnless(
        "fork" in multiprocessing.get_all_start_methods(),
        "requires POSIX fork",
    )
    def test_cross_process_release_and_revocation_share_terminal_cas_and_output_custody(
        self,
    ) -> None:
        context = multiprocessing.get_context("fork")
        cases = (
            (401, _PROCESS_RELEASE),
            (411, _PROCESS_REVOCATION),
        )
        for ordinal, winning_action in cases:
            with (
                self.subTest(winning_action=winning_action),
                tempfile.TemporaryDirectory() as temporary,
            ):
                home = initialized_home(Path(temporary))
                key = f"process-terminal-{winning_action}"
                lane, coordinator, _reservation, custody = _minted(
                    home,
                    key=key,
                    challenge_ordinal=ordinal,
                    invocation_ordinal=ordinal + 1,
                )
                command_input = _construction_input(
                    _v2_packet(challenge_ordinal=ordinal),
                    invocation_ordinal=ordinal + 1,
                )
                released = _lifecycle_result(
                    command_input,
                    state=AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                    disposition=AgentRunSequentialDisclosureDisposition.RELEASED,
                )
                canonical = _build_sequential_http_response_construction_result_bytes(released)
                prebuilt = _prebuild_sequential_http_response_construction_result(
                    command_input=command_input,
                    result=released,
                )
                barrier = context.Barrier(3)
                winner_done = context.Event()
                receivers = []
                processes = []
                for action in (_PROCESS_RELEASE, _PROCESS_REVOCATION):
                    receiver, sender = context.Pipe(duplex=False)
                    process = context.Process(
                        target=_forked_terminal_attempt,
                        kwargs={
                            "action": action,
                            "custody": custody,
                            "prebuilt": prebuilt if action == _PROCESS_RELEASE else None,
                            "barrier": barrier,
                            "wait_for": None if action == winning_action else winner_done,
                            "signal": winner_done if action == winning_action else None,
                            "sender": sender,
                        },
                    )
                    process.start()
                    sender.close()
                    receivers.append(receiver)
                    processes.append(process)

                messages = []
                try:
                    barrier.wait(timeout=5.0)
                    for receiver in receivers:
                        if not receiver.poll(10.0):
                            self.fail("forked terminal attempt did not publish its outcome")
                        messages.append(receiver.recv())
                finally:
                    for receiver in receivers:
                        receiver.close()
                    for process in processes:
                        process.join(5.0)
                    for process in processes:
                        if process.is_alive():
                            process.terminate()
                            process.join(1.0)

                self.assertEqual([process.exitcode for process in processes], [0, 0])
                self.assertEqual(
                    {message[0] for message in messages},
                    {_PROCESS_RELEASE, _PROCESS_REVOCATION},
                )
                by_action = {message[0]: message for message in messages}
                losing_action = (
                    _PROCESS_REVOCATION if winning_action == _PROCESS_RELEASE else _PROCESS_RELEASE
                )
                self.assertIs(by_action[winning_action][1], True)
                self.assertIs(by_action[losing_action][1], False)
                self.assertEqual(
                    by_action[winning_action][2],
                    (
                        SequentialHttpFreshRowDisposition.COMPLETED.value
                        if winning_action == _PROCESS_RELEASE
                        else SequentialHttpFreshRowDisposition.FAILED.value
                    ),
                )
                self.assertEqual(
                    by_action[losing_action][2],
                    SequentialHttpFreshRowDisposition.IN_PROGRESS.value,
                )
                self.assertEqual(
                    [message[3] for message in messages if message[3] is not None],
                    [canonical] if winning_action == _PROCESS_RELEASE else [],
                )
                self.assertEqual(
                    by_action[_PROCESS_RELEASE][3],
                    canonical if winning_action == _PROCESS_RELEASE else None,
                )
                self.assertIsNone(by_action[_PROCESS_REVOCATION][3])

                duplicate = coordinator.reserve_construction_start(
                    value=command_input,
                    idempotency_key=key,
                    now=_LATER,
                )
                self.assertIs(
                    duplicate.state,
                    (
                        CommandIdempotencyReservationState.DUPLICATE_COMPLETED
                        if winning_action == _PROCESS_RELEASE
                        else CommandIdempotencyReservationState.DUPLICATE_FAILED
                    ),
                )
                self.assertIs(
                    duplicate.record.state,
                    (
                        CommandIdempotencyRecordState.COMPLETED
                        if winning_action == _PROCESS_RELEASE
                        else CommandIdempotencyRecordState.FAILED
                    ),
                )

                stale = custody.claim_release(now=_LATER)
                self.assertFalse(stale.finalization_proven)
                self.assertIs(
                    stale.disposition,
                    SequentialHttpFreshRowDisposition.IN_PROGRESS,
                )
                self.assertIsNone(stale.record)
                with self.assertRaises(SequentialHttpResponseConstructionHandoffUnavailable):
                    _mint_sequential_http_response_construction_terminal_handoff(
                        prebuilt=prebuilt,
                        evidence=stale,
                        release_custody=custody,
                    )
                self.assertTrue(lane._response_construction_release_state.terminal_attempted)

    def test_unproven_terminal_evidence_discards_release_and_allows_only_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            lane, _coordinator, _reservation, custody = _minted(
                home,
                key="unproven-terminal-handoff",
                challenge_ordinal=61,
                invocation_ordinal=62,
            )
            command_input = _construction_input(
                _v2_packet(challenge_ordinal=61),
                invocation_ordinal=62,
            )
            released = _lifecycle_result(
                command_input,
                state=AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                disposition=AgentRunSequentialDisclosureDisposition.RELEASED,
            )
            prebuilt = _prebuild_sequential_http_response_construction_result(
                command_input=command_input,
                result=released,
            )
            with patch(
                "branespace.app.services.agents.runs.sequential.http.construction.idempotency.read_command_idempotency",
                side_effect=RuntimeError(_PATH_CANARY),
            ):
                evidence = custody.claim_release(now=_LATER)
            self.assertIs(type(evidence), SequentialHttpConstructionIdempotencyTerminalEvidence)
            self.assertFalse(evidence.finalization_proven)
            with self.assertRaises(SequentialHttpResponseConstructionHandoffUnavailable):
                _mint_sequential_http_response_construction_terminal_handoff(
                    prebuilt=prebuilt,
                    evidence=evidence,
                    release_custody=custody,
                )
            with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
                custody.fail(
                    failure_state=(
                        AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD
                    ),
                    now=_LATER,
                )
            self.assertTrue(lane._response_construction_release_state.terminal_attempted)

            unknown = _lifecycle_result(
                command_input,
                state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
                disposition=AgentRunSequentialDisclosureDisposition.OUTCOME_UNKNOWN,
            )
            unknown_handoff = _mint_sequential_http_response_construction_outcome_unknown_handoff(
                command_input=command_input,
                result=unknown,
            )
            unknown_transport = unknown_handoff.take()
            self.assertEqual(unknown_transport.status_code, 503)
            self.assertNotIn(b"blocks", unknown_transport.body)

    def test_error_traceback_drops_authority_and_result_graphs(self) -> None:
        raw = _construction_input(_v2_packet(challenge_ordinal=71)).to_payload()
        raw["authority_scope"] = f"app_home:/tmp/{_PATH_CANARY}"
        command_input = SequentialHttpConstructionStartIdempotencyInput(raw)
        other = _construction_input(_v2_packet(challenge_ordinal=72))
        try:
            _mint_sequential_http_response_construction_metadata_handoff(
                command_input=command_input,
                result=_duplicate_in_progress(other),
            )
        except SequentialHttpResponseConstructionHandoffUnavailable as error:
            self._assert_sanitized(error)
        else:
            self.fail("mismatched handoff unexpectedly minted")

    def _assert_sanitized(self, error: BaseException) -> None:
        self.assertEqual(str(error), "sequential_http_response_construction_handoff_unavailable")
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)
        traceback = error.__traceback__
        while traceback is not None:
            if traceback.tb_frame.f_globals.get("__name__", "").endswith(
                "http_response_construction_handoff"
            ):
                self.assertNotIn(_PATH_CANARY, repr(traceback.tb_frame.f_locals))
            traceback = traceback.tb_next


def _duplicate_in_progress(
    command_input: SequentialHttpConstructionStartIdempotencyInput,
) -> AgentRunSequentialResponseConstructionCommandResult:
    return AgentRunSequentialResponseConstructionCommandResult(
        schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        schema_version=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
        state=AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
        lifecycle_present=False,
        challenge_id=command_input.challenge_id,
        invocation_id=command_input.invocation_id,
        job_id=None,
        run_id=None,
        delegation_id=None,
        reason_code="duplicate_in_progress",
        duplicate_state=AgentRunSequentialCommandDuplicateState.IN_PROGRESS,
        resource_quarantined=False,
        disclosure_disposition=AgentRunSequentialDisclosureDisposition.NOT_REPLAYED,
        disclosure=None,
        observation_lane_state=None,
    )


def _lifecycle_result(
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    *,
    state: AgentRunSequentialResponseConstructionCommandResultState,
    disposition: AgentRunSequentialDisclosureDisposition,
) -> AgentRunSequentialResponseConstructionCommandResult:
    disclosure = (
        AgentRunSequentialPublicResponseDisclosure(
            {
                "schema_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
                "schema_version": 1,
                "blocks": [{"type": "text", "text": "exact released bytes"}],
            }
        )
        if disposition is AgentRunSequentialDisclosureDisposition.RELEASED
        else None
    )
    return AgentRunSequentialResponseConstructionCommandResult(
        schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        schema_version=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
        state=state,
        lifecycle_present=True,
        challenge_id=command_input.challenge_id,
        invocation_id=command_input.invocation_id,
        job_id=_id(801),
        run_id=_id(802),
        delegation_id=_id(803),
        reason_code=None if state.value == "succeeded" else state.value,
        duplicate_state=None,
        resource_quarantined=False,
        disclosure_disposition=disposition,
        disclosure=disclosure,
        observation_lane_state=AgentRunSequentialObservationLaneState.SUCCEEDED,
    )


if __name__ == "__main__":
    unittest.main()
