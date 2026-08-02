from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    SequentialHttpCancellationCommand,
    SequentialHttpCancellationDurablePreflightState,
    SequentialHttpChallengeCancellationDisposition,
    SequentialHttpChallengeCancellationError,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpChallengeStartDisposition,
    SequentialHttpChallengeStartError,
    SequentialHttpStartCommand,
)
from branespace.app.services.agent_runs.sequential.http_challenge_idempotency_gates import (
    _new_cancellation_preflight,
    _new_start_preflight,
)
from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    SequentialHttpCancellationFreshOutcome,
    SequentialHttpIdempotencyCoordinator,
    SequentialHttpStartFreshOutcome,
)
from branespace.app.services.agent_runs.sequential.http_command_metadata import (
    SequentialHttpDurableMetadataEvidence,
    SequentialHttpDurableMetadataState,
    SequentialHttpDurableMetadataValidationError,
    SequentialHttpMetadataReadPurpose,
)
from branespace.app.services.agent_runs.sequential.http_command_projections import (
    project_sequential_http_cancellation_control_result,
)
from branespace.app.services.agent_runs.sequential.http_commands import (
    SequentialHttpAgentRunCommandCoordinator,
)
from branespace.app.services.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
)
from branespace.data_layer.sqlite.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
    AgentRunSequentialObservationLaneState,
    parse_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from tests.integration.agents.runs import test_sequential_http_challenge_custody as custody
from tests.support.substrate.command_idempotency import initialize_home

AUTHORITY_SCOPE = "app_home:/tmp/brane"
NOW = "2026-08-02T12:00:00Z"


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


class _Clock:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> str:
        value = datetime(2026, 8, 2, 12, 0, tzinfo=UTC) + timedelta(seconds=self.calls)
        self.calls += 1
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")


class _Manager:
    def __init__(
        self,
        *,
        start_input: SequentialHttpStartIdempotencyInput,
        cancellation_input: SequentialHttpCancelIdempotencyInput,
    ) -> None:
        self.start_input = start_input
        self.cancellation_input = cancellation_input
        self.start_result: object = _command_result("failed", start=True)
        self.start_preflight_error: Exception | None = None
        self.cancellation_result: object = _command_result("cancelled", start=False)
        self.start_error: Exception | None = None
        self.cancellation_error: Exception | None = None
        self.cancellation_preflight_state = (
            SequentialHttpCancellationDurablePreflightState.LIVE_OWNER
        )
        self.start_preflight_calls = 0
        self.start_calls = 0
        self.cancellation_preflight_calls = 0
        self.cancellation_calls = 0
        self.cancellation_signal_calls = 0

    def preflight_start(
        self,
        *,
        command: SequentialHttpStartCommand,
        verified_authority_scope: str,
        idempotency_key: str,
    ):
        self.start_preflight_calls += 1
        if self.start_preflight_error is not None:
            raise self.start_preflight_error
        return _new_start_preflight(
            command=command,
            idempotency_input=self.start_input,
            expected_idempotency_input=self.start_input,
            idempotency_key=idempotency_key,
            verified_authority_scope=verified_authority_scope,
        )

    def start_run(self, *, preflight, reservation):
        del preflight, reservation
        self.start_calls += 1
        if self.start_error is not None:
            raise self.start_error
        return self.start_result

    def preflight_cancellation(
        self,
        *,
        command: SequentialHttpCancellationCommand,
        verified_authority_scope: str,
        idempotency_key: str,
    ):
        self.cancellation_preflight_calls += 1
        return _new_cancellation_preflight(
            command=command,
            idempotency_input=self.cancellation_input,
            expected_idempotency_input=self.cancellation_input,
            idempotency_key=idempotency_key,
            verified_authority_scope=verified_authority_scope,
            durable_state=self.cancellation_preflight_state,
        )

    def cancel_run(self, *, preflight, reservation):
        del preflight, reservation
        self.cancellation_calls += 1
        if self.cancellation_error is not None:
            raise self.cancellation_error
        self.cancellation_signal_calls += 1
        return self.cancellation_result


class _Classifier:
    def __init__(self, state: SequentialHttpDurableMetadataState) -> None:
        self.state = state
        self.raw: object | None = None
        self.start_calls: list[SequentialHttpMetadataReadPurpose] = []
        self.cancellation_calls: list[SequentialHttpMetadataReadPurpose] = []

    def classify_start(self, *, value, purpose):
        self.start_calls.append(purpose)
        return self.raw if self.raw is not None else _metadata(value, purpose, self.state)

    def classify_cancellation(self, *, value, purpose):
        self.cancellation_calls.append(purpose)
        return self.raw if self.raw is not None else _metadata(value, purpose, self.state)


class _StartPreflightReader:
    def __init__(self, value: SequentialHttpStartIdempotencyInput) -> None:
        self.value = value
        self.calls = 0

    def preflight_start(
        self,
        command: SequentialHttpStartCommand,
        *,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> SequentialHttpStartIdempotencyInput:
        del command, verified_authority_scope, idempotency_key
        self.calls += 1
        return self.value


def _metadata(
    value: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
    purpose: SequentialHttpMetadataReadPurpose,
    state: SequentialHttpDurableMetadataState,
    *,
    quarantined: bool = False,
) -> SequentialHttpDurableMetadataEvidence:
    lifecycle = state in {
        SequentialHttpDurableMetadataState.RUNNING,
        SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS,
        SequentialHttpDurableMetadataState.REVISION_CONFLICT,
        SequentialHttpDurableMetadataState.COMPLETED,
        SequentialHttpDurableMetadataState.FAILED,
        SequentialHttpDurableMetadataState.CANCELLED,
        SequentialHttpDurableMetadataState.OUTCOME_UNKNOWN,
    }
    start = type(value) is SequentialHttpStartIdempotencyInput
    terminal = state in {
        SequentialHttpDurableMetadataState.COMPLETED,
        SequentialHttpDurableMetadataState.FAILED,
        SequentialHttpDurableMetadataState.CANCELLED,
    }
    return SequentialHttpDurableMetadataEvidence(
        namespace=(
            AgentRunSequentialCommandNamespace.START
            if start
            else AgentRunSequentialCommandNamespace.CANCELLATION
        ),
        purpose=purpose,
        state=state,
        challenge_id=value.challenge_id if start else None,
        invocation_id=(value.invocation_id if start else (_id(2) if lifecycle else None)),
        job_id=(_id(3) if start else value.job_id) if lifecycle else None,
        run_id=(_id(4) if start else value.run_id) if lifecycle else None,
        delegation_id=(_id(5) if start else value.delegation_id) if lifecycle else None,
        resource_quarantined=quarantined if lifecycle else False,
        observation_lane_state=(
            AgentRunSequentialObservationLaneState.SUCCEEDED
            if terminal
            else (AgentRunSequentialObservationLaneState.DISABLED if lifecycle else None)
        ),
    )


def _command_result(
    state: str,
    *,
    start: bool,
    challenge_id: str = _id(1),
) -> AgentRunSequentialCommandResult:
    namespace = (
        AgentRunSequentialCommandNamespace.START
        if start
        else AgentRunSequentialCommandNamespace.CANCELLATION
    )
    lifecycle = state not in {"challenge_expired", "unavailable", "outcome_unknown"}
    pair = start and state == "challenge_expired"
    reason = {
        "succeeded": None,
        "failed": "worker_failed",
        "cancelled": "operator_cancelled",
        "already_running": "already_running",
        "cancellation_in_progress": "cancellation_in_progress",
        "revision_conflict": "delegation_revision_changed",
        "already_terminal": "already_terminal",
        "challenge_expired": "challenge_expired",
        "unavailable": "unavailable",
        "outcome_unknown": "outcome_unknown",
    }[state]
    response = None
    if state == "succeeded":
        response = {
            "schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "job_id": _id(3),
            "run_id": _id(4),
            "move_count": 1,
            "final_move_id": _id(6),
            "output": [{"type": "text", "text": "transient output"}],
        }
    return parse_agent_run_sequential_command_result(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
            "schema_version": 1,
            "state": state,
            "lifecycle_present": lifecycle,
            "challenge_id": challenge_id if start and (lifecycle or pair) else None,
            "invocation_id": _id(2) if lifecycle or pair else None,
            "job_id": _id(3) if lifecycle else None,
            "run_id": _id(4) if lifecycle else None,
            "delegation_id": _id(5) if lifecycle else None,
            "reason_code": reason,
            "duplicate_state": None,
            "resource_quarantined": False,
            "response": response,
            "observation_lane_state": "disabled" if lifecycle else None,
        },
        command_namespace=namespace,
    )


class SequentialHttpCommandCoordinatorTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = initialize_home(temporary.name)
        preparation = custody._preparation(web=True).prepare_result
        assert preparation is not None
        self.start_command = SequentialHttpStartCommand(preparation.challenge_packet)
        self.start_input = custody._start_idempotency_input(preparation)
        self.cancellation_command = SequentialHttpCancellationCommand(
            job_id=_id(3),
            run_id=_id(4),
            expected_delegation_revision=1,
        )
        self.cancellation_input = SequentialHttpCancelIdempotencyInput(
            {
                "command_origin": "local.http",
                "authority_scope": AUTHORITY_SCOPE,
                "job_id": _id(3),
                "run_id": _id(4),
                "delegation_id": _id(5),
                "expected_delegation_revision": 1,
            }
        )

    def _harness(
        self,
        *,
        classifier_state: SequentialHttpDurableMetadataState = (
            SequentialHttpDurableMetadataState.READ_UNAVAILABLE
        ),
    ):
        manager = _Manager(
            start_input=self.start_input,
            cancellation_input=self.cancellation_input,
        )
        classifier = _Classifier(classifier_state)
        start_preflight_reader = _StartPreflightReader(self.start_input)
        self.start_preflight_reader = start_preflight_reader
        idempotency = SequentialHttpIdempotencyCoordinator(home=self.home)
        coordinator = SequentialHttpAgentRunCommandCoordinator(
            custody_manager=manager,  # type: ignore[arg-type]
            idempotency_coordinator=idempotency,
            metadata_classifier=classifier,
            start_preflight_reader=start_preflight_reader,
            timestamp_now=_Clock(),
        )
        return self.home, manager, classifier, idempotency, coordinator

    def test_every_reservation_state_is_exact_and_effect_suppressing_in_both_namespaces(
        self,
    ) -> None:
        cases = (
            (CommandIdempotencyReservationState.RESERVED, "failed", "cancelled", 1, 0),
            (
                CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
                "duplicate_in_progress",
                "duplicate_in_progress",
                0,
                1,
            ),
            (
                CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
                "duplicate_completed",
                "duplicate_completed",
                0,
                1,
            ),
            (
                CommandIdempotencyReservationState.DUPLICATE_FAILED,
                "duplicate_failed",
                "duplicate_failed",
                0,
                0,
            ),
            (
                CommandIdempotencyReservationState.CONFLICT,
                "idempotency_conflict",
                "idempotency_conflict",
                0,
                0,
            ),
        )
        for reservation_state, start_state, cancel_state, effect_calls, read_calls in cases:
            for start in (True, False):
                with self.subTest(reservation=reservation_state.value, start=start):
                    classifier_state = (
                        SequentialHttpDurableMetadataState.COMPLETED
                        if start
                        else SequentialHttpDurableMetadataState.CANCELLED
                    )
                    _, manager, classifier, idempotency, coordinator = self._harness(
                        classifier_state=classifier_state
                    )
                    key = f"reservation-{reservation_state.value}-{'start' if start else 'cancel'}"
                    if reservation_state is not CommandIdempotencyReservationState.RESERVED:
                        self._seed_reservation(
                            idempotency,
                            state=reservation_state,
                            start=start,
                            key=key,
                        )
                    result = self._invoke(coordinator, start=start, key=key)
                    self.assertEqual(
                        result.state.value,
                        start_state if start else cancel_state,
                    )
                    self.assertEqual(
                        manager.start_calls if start else manager.cancellation_calls,
                        effect_calls,
                    )
                    self.assertEqual(
                        len(classifier.start_calls if start else classifier.cancellation_calls),
                        read_calls,
                    )
                    if reservation_state in {
                        CommandIdempotencyReservationState.DUPLICATE_FAILED,
                        CommandIdempotencyReservationState.CONFLICT,
                    }:
                        self.assertEqual(
                            (
                                result.challenge_id,
                                result.invocation_id,
                                result.job_id,
                                result.run_id,
                                result.delegation_id,
                            ),
                            (None, None, None, None, None),
                        )

    def test_duplicate_projection_is_bounded_namespace_specific_and_metadata_only(self) -> None:
        for start in (True, False):
            with self.subTest(start=start, lifecycle=False):
                _, manager, classifier, idempotency, coordinator = self._harness(
                    classifier_state=SequentialHttpDurableMetadataState.PROVEN_NO_LIFECYCLE
                )
                key = f"duplicate-absent-{'start' if start else 'cancel'}"
                self._seed_reservation(
                    idempotency,
                    state=CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
                    start=start,
                    key=key,
                )
                result = self._invoke(coordinator, start=start, key=key)
                self.assertFalse(result.lifecycle_present)
                self.assertEqual(result.challenge_id, _id(1) if start else None)
                self.assertEqual(result.invocation_id, _id(2) if start else None)
                self.assertIsNone(result.response)
                self.assertEqual(manager.start_calls + manager.cancellation_calls, 0)
                self.assertEqual(len(classifier.start_calls + classifier.cancellation_calls), 1)

            with self.subTest(start=start, lifecycle=True):
                _, _, classifier, idempotency, coordinator = self._harness(
                    classifier_state=SequentialHttpDurableMetadataState.RUNNING
                )
                key = f"duplicate-present-{'start' if start else 'cancel'}"
                self._seed_reservation(
                    idempotency,
                    state=CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
                    start=start,
                    key=key,
                )
                result = self._invoke(coordinator, start=start, key=key)
                self.assertTrue(result.lifecycle_present)
                self.assertEqual(result.job_id, _id(3))
                self.assertEqual(result.observation_lane_state.value, "disabled")
                self.assertEqual(len(classifier.start_calls + classifier.cancellation_calls), 1)

    def test_ownerless_start_replays_reach_registry_before_live_custody(self) -> None:
        cases = (
            (
                CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
                SequentialHttpDurableMetadataState.RUNNING,
                AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS,
            ),
            (
                CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
                SequentialHttpDurableMetadataState.COMPLETED,
                AgentRunSequentialCommandResultState.DUPLICATE_COMPLETED,
            ),
            (
                CommandIdempotencyReservationState.DUPLICATE_FAILED,
                SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
                AgentRunSequentialCommandResultState.DUPLICATE_FAILED,
            ),
            (
                CommandIdempotencyReservationState.CONFLICT,
                SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
                AgentRunSequentialCommandResultState.IDEMPOTENCY_CONFLICT,
            ),
        )
        for reservation_state, metadata_state, expected in cases:
            with self.subTest(reservation_state=reservation_state.value):
                _, manager, _, idempotency, coordinator = self._harness(
                    classifier_state=metadata_state
                )
                manager.start_preflight_error = SequentialHttpChallengeOwnerUnavailableError(
                    "unavailable"
                )
                key = f"ownerless-replay-{reservation_state.value}"
                self._seed_reservation(
                    idempotency,
                    state=reservation_state,
                    start=True,
                    key=key,
                )

                result = self._invoke(coordinator, start=True, key=key)

                self.assertIs(result.state, expected)
                self.assertEqual(self.start_preflight_reader.calls, 1)
                self.assertEqual(manager.start_preflight_calls, 0)
                self.assertEqual(manager.start_calls, 0)

        _, manager, _, _, coordinator = self._harness()
        token = self.start_command.challenge_packet.challenge_token.to_transport_value()
        result = self._invoke(coordinator, start=True, key=token)
        self.assertIs(result.state, AgentRunSequentialCommandResultState.UNAVAILABLE)
        self.assertEqual(self.start_preflight_reader.calls, 0)
        self.assertEqual(manager.start_preflight_calls, 0)
        self.assertEqual(manager.start_calls, 0)

    def test_fresh_owner_loss_classifies_once_and_never_starts(self) -> None:
        home, manager, classifier, _, coordinator = self._harness(
            classifier_state=SequentialHttpDurableMetadataState.RUNNING
        )
        manager.start_preflight_error = SequentialHttpChallengeOwnerUnavailableError("unavailable")

        result = self._invoke(coordinator, start=True, key="fresh-owner-loss")
        row = _read_only_record(
            home,
            command_name="kernel.agent_runs.invoke",
            key="fresh-owner-loss",
        )

        self.assertIs(result.state, AgentRunSequentialCommandResultState.ALREADY_RUNNING)
        self.assertIs(row.state, CommandIdempotencyRecordState.FAILED)
        self.assertEqual(self.start_preflight_reader.calls, 1)
        self.assertEqual(manager.start_preflight_calls, 1)
        self.assertEqual(manager.start_calls, 0)
        self.assertEqual(
            classifier.start_calls,
            [SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION],
        )

        _, manager, classifier, _, coordinator = self._harness(
            classifier_state=SequentialHttpDurableMetadataState.RUNNING
        )
        manager.start_input = _other_start_input(self.start_input)
        result = self._invoke(coordinator, start=True, key="fresh-owner-preflight-drift")
        self.assertIs(result.state, AgentRunSequentialCommandResultState.ALREADY_RUNNING)
        self.assertEqual(manager.start_preflight_calls, 1)
        self.assertEqual(manager.start_calls, 0)
        self.assertEqual(
            classifier.start_calls,
            [SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION],
        )

    def test_completed_duplicate_requires_one_exact_strict_terminal_read(self) -> None:
        for start in (True, False):
            for classifier_state in (
                SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
                SequentialHttpDurableMetadataState.FAILED,
            ):
                with self.subTest(start=start, classifier_state=classifier_state.value):
                    _, manager, classifier, idempotency, coordinator = self._harness(
                        classifier_state=classifier_state
                    )
                    key = f"strict-terminal-{start}-{classifier_state.value}"
                    self._seed_reservation(
                        idempotency,
                        state=CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
                        start=start,
                        key=key,
                    )
                    result = self._invoke(coordinator, start=start, key=key)
                    self.assertIs(result.state, AgentRunSequentialCommandResultState.UNAVAILABLE)
                    self.assertFalse(result.lifecycle_present)
                    self.assertEqual(manager.start_calls + manager.cancellation_calls, 0)
                    calls = classifier.start_calls if start else classifier.cancellation_calls
                    self.assertEqual(calls, [SequentialHttpMetadataReadPurpose.DUPLICATE_COMPLETED])

    def test_conflict_does_not_change_existing_row_or_read_lifecycle(self) -> None:
        home, manager, classifier, idempotency, coordinator = self._harness()
        key = "conflict-preserves-row"
        seeded = idempotency.reserve_start(
            value=_other_start_input(self.start_input),
            idempotency_key=key,
            now=NOW,
        )
        before = _read_record(home, seeded)

        result = coordinator.start(
            command=self.start_command,
            verified_authority_scope=AUTHORITY_SCOPE,
            idempotency_key=key,
        )
        after = _read_record(home, seeded)

        self.assertIs(result.state, AgentRunSequentialCommandResultState.IDEMPOTENCY_CONFLICT)
        self.assertEqual(before, after)
        self.assertIs(after.state, CommandIdempotencyRecordState.IN_PROGRESS)
        self.assertEqual(manager.start_calls, 0)
        self.assertEqual(classifier.start_calls, [])

        home, manager, classifier, idempotency, coordinator = self._harness()
        cancel_key = "cancel-conflict-preserves-row"
        seeded_cancel = idempotency.reserve_cancellation(
            value=_other_cancellation_input(self.cancellation_input),
            idempotency_key=cancel_key,
            now=NOW,
        )
        before_cancel = _read_record(home, seeded_cancel)
        cancelled = coordinator.cancel(
            command=self.cancellation_command,
            verified_authority_scope=AUTHORITY_SCOPE,
            idempotency_key=cancel_key,
        )
        after_cancel = _read_record(home, seeded_cancel)

        self.assertIs(
            cancelled.state,
            AgentRunSequentialCommandResultState.IDEMPOTENCY_CONFLICT,
        )
        self.assertEqual(before_cancel, after_cancel)
        self.assertIs(after_cancel.state, CommandIdempotencyRecordState.IN_PROGRESS)
        self.assertEqual(manager.cancellation_calls, 0)
        self.assertEqual(classifier.cancellation_calls, [])

    def test_fresh_start_disposition_table_and_response_release_are_exact(self) -> None:
        cases = {
            "succeeded": CommandIdempotencyRecordState.COMPLETED,
            "failed": CommandIdempotencyRecordState.FAILED,
            "cancelled": CommandIdempotencyRecordState.FAILED,
            "already_running": CommandIdempotencyRecordState.FAILED,
            "already_terminal": CommandIdempotencyRecordState.FAILED,
            "challenge_expired": CommandIdempotencyRecordState.FAILED,
            "unavailable": CommandIdempotencyRecordState.FAILED,
            "outcome_unknown": CommandIdempotencyRecordState.IN_PROGRESS,
        }
        for state, row_state in cases.items():
            with self.subTest(state=state):
                home, manager, _, _, coordinator = self._harness()
                manager.start_result = _command_result(state, start=True)
                key = f"fresh-start-{state}"
                result = coordinator.start(
                    command=self.start_command,
                    verified_authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=key,
                )
                row = _read_only_record(home, command_name="kernel.agent_runs.invoke", key=key)
                self.assertIs(result.state, AgentRunSequentialCommandResultState(state))
                self.assertIs(row.state, row_state)
                self.assertEqual(result.response is not None, state == "succeeded")
                self.assertEqual(manager.start_calls, 1)

    def test_fresh_cancellation_disposition_table_is_exact(self) -> None:
        cases = {
            "cancelled": CommandIdempotencyRecordState.COMPLETED,
            "cancellation_in_progress": CommandIdempotencyRecordState.FAILED,
            "revision_conflict": CommandIdempotencyRecordState.FAILED,
            "already_terminal": CommandIdempotencyRecordState.FAILED,
            "unavailable": CommandIdempotencyRecordState.FAILED,
            "outcome_unknown": CommandIdempotencyRecordState.IN_PROGRESS,
        }
        for state, row_state in cases.items():
            with self.subTest(state=state):
                home, manager, _, _, coordinator = self._harness()
                manager.cancellation_result = _command_result(state, start=False)
                key = f"fresh-cancel-{state}"
                result = coordinator.cancel(
                    command=self.cancellation_command,
                    verified_authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=key,
                )
                row = _read_only_record(
                    home,
                    command_name="kernel.agent_runs.cancel_sequential",
                    key=key,
                )
                self.assertIs(result.state, AgentRunSequentialCommandResultState(state))
                self.assertIs(row.state, row_state)
                self.assertEqual(manager.cancellation_calls, 1)

    def test_start_classify_and_outcome_unknown_dispositions_use_one_fresh_read(self) -> None:
        cases = (
            (SequentialHttpDurableMetadataState.RUNNING, "already_running"),
            (SequentialHttpDurableMetadataState.COMPLETED, "already_terminal"),
            (SequentialHttpDurableMetadataState.CHALLENGE_EXPIRED, "challenge_expired"),
            (SequentialHttpDurableMetadataState.PROVEN_NO_LIFECYCLE, "unavailable"),
            (SequentialHttpDurableMetadataState.READ_UNAVAILABLE, "outcome_unknown"),
        )
        for metadata_state, expected in cases:
            with self.subTest(state=metadata_state.value):
                _, manager, classifier, _, coordinator = self._harness(
                    classifier_state=metadata_state
                )
                manager.start_error = SequentialHttpChallengeStartError(
                    SequentialHttpChallengeStartDisposition.CLASSIFY_DURABLE_STATE
                )
                result = self._invoke(coordinator, start=True, key=f"classify-{metadata_state}")
                self.assertEqual(result.state.value, expected)
                self.assertEqual(
                    classifier.start_calls,
                    [SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION],
                )

        _, manager, classifier, _, coordinator = self._harness(
            classifier_state=SequentialHttpDurableMetadataState.COMPLETED
        )
        manager.start_error = SequentialHttpChallengeStartError(
            SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN
        )
        result = self._invoke(coordinator, start=True, key="post-effect-unknown")
        self.assertIs(result.state, AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN)
        self.assertTrue(result.lifecycle_present)
        self.assertEqual(
            classifier.start_calls,
            [SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN],
        )

    def test_terminal_no_owner_cancellation_reserves_classifies_and_never_signals(self) -> None:
        home, manager, classifier, _, coordinator = self._harness(
            classifier_state=SequentialHttpDurableMetadataState.CANCELLED
        )
        manager.cancellation_preflight_state = (
            SequentialHttpCancellationDurablePreflightState.ALREADY_TERMINAL
        )
        manager.cancellation_error = SequentialHttpChallengeCancellationError(
            SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE
        )
        result = self._invoke(coordinator, start=False, key="terminal-no-owner")
        row = _read_only_record(
            home,
            command_name="kernel.agent_runs.cancel_sequential",
            key="terminal-no-owner",
        )

        self.assertIs(result.state, AgentRunSequentialCommandResultState.ALREADY_TERMINAL)
        self.assertTrue(result.lifecycle_present)
        self.assertIs(row.state, CommandIdempotencyRecordState.FAILED)
        self.assertEqual(manager.cancellation_signal_calls, 0)
        self.assertEqual(
            classifier.cancellation_calls,
            [SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION],
        )

    def test_cancellation_race_classification_is_exact_and_never_overclaims_unknown(self) -> None:
        cases = (
            (
                SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS,
                "cancellation_in_progress",
            ),
            (SequentialHttpDurableMetadataState.REVISION_CONFLICT, "revision_conflict"),
            (SequentialHttpDurableMetadataState.RUNNING, "outcome_unknown"),
            (SequentialHttpDurableMetadataState.READ_UNAVAILABLE, "outcome_unknown"),
        )
        for metadata_state, expected in cases:
            with self.subTest(state=metadata_state.value):
                _, manager, classifier, _, coordinator = self._harness(
                    classifier_state=metadata_state
                )
                manager.cancellation_error = SequentialHttpChallengeCancellationError(
                    SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE
                )
                key = f"cancel-classify-{metadata_state.value}"
                result = self._invoke(coordinator, start=False, key=key)
                self.assertEqual(result.state.value, expected)
                self.assertEqual(manager.cancellation_signal_calls, 0)
                self.assertEqual(
                    classifier.cancellation_calls,
                    [SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION],
                )

        _, manager, classifier, _, coordinator = self._harness(
            classifier_state=SequentialHttpDurableMetadataState.CANCELLED
        )
        manager.cancellation_error = SequentialHttpChallengeCancellationError(
            SequentialHttpChallengeCancellationDisposition.OUTCOME_UNKNOWN
        )
        result = self._invoke(coordinator, start=False, key="cancel-post-signal-unknown")
        self.assertIs(result.state, AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN)
        self.assertTrue(result.lifecycle_present)
        self.assertEqual(manager.cancellation_signal_calls, 0)
        self.assertEqual(
            classifier.cancellation_calls,
            [SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN],
        )

    def test_finalization_uncertainty_withholds_success_response_and_keeps_row_in_progress(
        self,
    ) -> None:
        home, manager, _, _, coordinator = self._harness()
        manager.start_result = _command_result("succeeded", start=True)
        with patch(
            "branespace.app.services.agent_runs.sequential.http_command_idempotency."
            "complete_command_idempotency",
            side_effect=CommandIdempotencyCommandError("readback unavailable"),
        ):
            result = self._invoke(coordinator, start=True, key="uncertain-success")
        row = _read_only_record(
            home,
            command_name="kernel.agent_runs.invoke",
            key="uncertain-success",
        )

        self.assertIs(result.state, AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN)
        self.assertTrue(result.lifecycle_present)
        self.assertIsNone(result.response)
        self.assertIs(row.state, CommandIdempotencyRecordState.IN_PROGRESS)

    def test_malformed_classifier_and_owner_results_fail_closed_without_redispatch(self) -> None:
        _, manager, classifier, _, coordinator = self._harness()
        manager.start_error = SequentialHttpChallengeStartError(
            SequentialHttpChallengeStartDisposition.CLASSIFY_DURABLE_STATE
        )
        malformed = _metadata(
            self.start_input,
            SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            SequentialHttpDurableMetadataState.RUNNING,
        )
        object.__setattr__(malformed, "challenge_id", _id(99))
        classifier.raw = malformed
        result = self._invoke(coordinator, start=True, key="malformed-classifier")
        self.assertIs(result.state, AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN)
        self.assertFalse(result.lifecycle_present)
        self.assertEqual(manager.start_calls, 1)
        self.assertEqual(len(classifier.start_calls), 1)

        _, manager, classifier, _, coordinator = self._harness()
        manager.start_result = _command_result("failed", start=True, challenge_id=_id(99))
        result = self._invoke(coordinator, start=True, key="misbound-owner-result")
        self.assertIs(result.state, AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN)
        self.assertFalse(result.lifecycle_present)
        self.assertEqual(
            classifier.start_calls,
            [SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN],
        )

    def test_metadata_evidence_lanes_distinguish_running_from_terminal_reads(self) -> None:
        with self.assertRaises(SequentialHttpDurableMetadataValidationError):
            replace(
                _metadata(
                    self.start_input,
                    SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
                    SequentialHttpDurableMetadataState.RUNNING,
                ),
                observation_lane_state=AgentRunSequentialObservationLaneState.SUCCEEDED,
            )
        terminal = replace(
            _metadata(
                self.start_input,
                SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
                SequentialHttpDurableMetadataState.COMPLETED,
            ),
            observation_lane_state=AgentRunSequentialObservationLaneState.IN_PROGRESS,
        )
        self.assertIs(
            terminal.observation_lane_state,
            AgentRunSequentialObservationLaneState.IN_PROGRESS,
        )

    def test_live_cancellation_projection_requires_exact_durable_state_and_lane(self) -> None:
        purpose = SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION
        cases = (
            (
                SequentialHttpDurableMetadataState.CANCELLED,
                "cancelled",
                "operator_cancelled",
                AgentRunSequentialCommandResultState.CANCELLED,
            ),
            (
                SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS,
                "cancellation_in_progress",
                "cancellation_in_progress",
                AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS,
            ),
            (
                SequentialHttpDurableMetadataState.REVISION_CONFLICT,
                "revision_conflict",
                "delegation_revision_changed",
                AgentRunSequentialCommandResultState.REVISION_CONFLICT,
            ),
            (
                SequentialHttpDurableMetadataState.COMPLETED,
                "already_terminal",
                "already_terminal",
                AgentRunSequentialCommandResultState.ALREADY_TERMINAL,
            ),
            (
                SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
                "unavailable",
                "structural_invalid",
                AgentRunSequentialCommandResultState.UNAVAILABLE,
            ),
            (
                SequentialHttpDurableMetadataState.OUTCOME_UNKNOWN,
                "outcome_unknown",
                "internal detail",
                AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
            ),
        )
        for metadata_state, raw_state, reason, expected in cases:
            with self.subTest(state=raw_state):
                result = project_sequential_http_cancellation_control_result(
                    command_input=self.cancellation_input,
                    evidence=_metadata(self.cancellation_input, purpose, metadata_state),
                    state=raw_state,
                    reason_code=reason,
                )
                self.assertIs(result.state, expected)
                self.assertIsNone(result.response)

        incomplete_terminal = replace(
            _metadata(
                self.cancellation_input,
                purpose,
                SequentialHttpDurableMetadataState.CANCELLED,
            ),
            observation_lane_state=AgentRunSequentialObservationLaneState.IN_PROGRESS,
        )
        for evidence, raw_state in (
            (
                _metadata(
                    self.cancellation_input,
                    purpose,
                    SequentialHttpDurableMetadataState.RUNNING,
                ),
                "cancelled",
            ),
            (
                _metadata(
                    self.cancellation_input,
                    SequentialHttpMetadataReadPurpose.DUPLICATE_COMPLETED,
                    SequentialHttpDurableMetadataState.CANCELLED,
                ),
                "cancelled",
            ),
            (incomplete_terminal, "cancelled"),
            (incomplete_terminal, "revoked"),
        ):
            with self.subTest(mismatch=raw_state, lane=evidence.observation_lane_state):
                result = project_sequential_http_cancellation_control_result(
                    command_input=self.cancellation_input,
                    evidence=evidence,
                    state=raw_state,
                    reason_code="operator_cancelled",
                )
                self.assertIs(
                    result.state,
                    AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(result.response)

    def _seed_reservation(
        self,
        idempotency: SequentialHttpIdempotencyCoordinator,
        *,
        state: CommandIdempotencyReservationState,
        start: bool,
        key: str,
    ) -> None:
        if state is CommandIdempotencyReservationState.CONFLICT:
            value = (
                _other_start_input(self.start_input)
                if start
                else _other_cancellation_input(self.cancellation_input)
            )
        else:
            value = self.start_input if start else self.cancellation_input
        reservation = (
            idempotency.reserve_start(value=value, idempotency_key=key, now=NOW)
            if start
            else idempotency.reserve_cancellation(value=value, idempotency_key=key, now=NOW)
        )
        if state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
            if start:
                idempotency.finalize_start(
                    reservation=reservation,
                    outcome=SequentialHttpStartFreshOutcome.SUCCEEDED,
                    now=NOW,
                )
            else:
                idempotency.finalize_cancellation(
                    reservation=reservation,
                    outcome=SequentialHttpCancellationFreshOutcome.CANCELLED,
                    now=NOW,
                )
        elif state is CommandIdempotencyReservationState.DUPLICATE_FAILED:
            if start:
                idempotency.finalize_start(
                    reservation=reservation,
                    outcome=SequentialHttpStartFreshOutcome.FAILED,
                    now=NOW,
                )
            else:
                idempotency.finalize_cancellation(
                    reservation=reservation,
                    outcome=SequentialHttpCancellationFreshOutcome.REVISION_CONFLICT,
                    now=NOW,
                )

    def _invoke(
        self,
        coordinator: SequentialHttpAgentRunCommandCoordinator,
        *,
        start: bool,
        key: str,
    ) -> AgentRunSequentialCommandResult:
        if start:
            return coordinator.start(
                command=self.start_command,
                verified_authority_scope=AUTHORITY_SCOPE,
                idempotency_key=key,
            )
        return coordinator.cancel(
            command=self.cancellation_command,
            verified_authority_scope=AUTHORITY_SCOPE,
            idempotency_key=key,
        )


def _other_start_input(
    value: SequentialHttpStartIdempotencyInput,
) -> SequentialHttpStartIdempotencyInput:
    payload = value.to_payload()
    payload["plan_commitment"] = "hmac-sha256:" + "9" * 64
    return SequentialHttpStartIdempotencyInput(payload)


def _other_cancellation_input(
    value: SequentialHttpCancelIdempotencyInput,
) -> SequentialHttpCancelIdempotencyInput:
    payload = value.to_payload()
    payload["expected_delegation_revision"] = 2
    return SequentialHttpCancelIdempotencyInput(payload)


def _read_record(
    home: Path,
    evidence,
):
    with closing(connect_existing_database(database_path(home))) as connection:
        return SQLiteCommandIdempotencyRegistry(connection).get(
            scope=evidence.scope,
            idempotency_key=evidence.record.idempotency_key,
        )


def _read_only_record(home: Path, *, command_name: str, key: str):
    with closing(connect_existing_database(database_path(home))) as connection:
        row = connection.execute(
            "SELECT * FROM command_idempotency WHERE command_name = ? AND idempotency_key = ?",
            (command_name, key),
        ).fetchone()
    assert row is not None
    return type("_Row", (), {"state": CommandIdempotencyRecordState(row["state"])})()


if __name__ == "__main__":
    unittest.main()
