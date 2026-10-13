from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpCancellationCommand,
    SequentialHttpCancellationDurablePreflightState,
)
from branespace.app.services.agents.runs.sequential.http.commands.commands import (
    SequentialHttpAgentRunCommandCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataEvidence,
    SequentialHttpDurableMetadataState,
    SequentialHttpMetadataReadPurpose,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResultState,
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
)
from tests.integration.agents.runs.sequential.http import challenge_custody_fixtures as custody
from tests.support.agents.sequential.http_cancellation import (
    FakeSequentialHttpCancellationPreflightReader,
)
from tests.support.substrate.command_idempotency import initialize_home
from tests.support.substrate.home import sqlite_storage_provider

_AUTHORITY_SCOPE = "app_home:/tmp/brane"
_NOW = "2026-08-02T12:00:00Z"
_RETRY_COUNT = 20


class _Clock:
    def __init__(self) -> None:
        self._calls = 0

    def __call__(self) -> str:
        value = datetime(2026, 8, 2, 12, 0, tzinfo=UTC) + timedelta(seconds=self._calls)
        self._calls += 1
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")


class _UnusedStartPreflightReader:
    def preflight_start(self, *args: object, **kwargs: object) -> object:
        del args, kwargs
        raise AssertionError("cancellation ordering must not read a start preflight")


class _CancellationMetadataClassifier:
    def __init__(self, state: SequentialHttpDurableMetadataState) -> None:
        self.state = state
        self.calls: list[SequentialHttpMetadataReadPurpose] = []

    def classify_start(self, *args: object, **kwargs: object) -> object:
        del args, kwargs
        raise AssertionError("cancellation ordering must not classify a start")

    def classify_cancellation(
        self,
        *,
        value: SequentialHttpCancelIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpDurableMetadataEvidence:
        self.calls.append(purpose)
        return SequentialHttpDurableMetadataEvidence(
            namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
            purpose=purpose,
            state=self.state,
            challenge_id=None,
            invocation_id=custody._id(2),
            job_id=value.job_id,
            run_id=value.run_id,
            delegation_id=value.delegation_id,
            resource_quarantined=False,
            observation_lane_state=(
                AgentRunSequentialObservationLaneState.SUCCEEDED
                if self.state is SequentialHttpDurableMetadataState.CANCELLED
                else AgentRunSequentialObservationLaneState.DISABLED
            ),
        )


class SequentialHttpCancellationReservationOrderTests(unittest.TestCase):
    def test_live_duplicate_retries_never_acquire_preflight_and_fresh_still_cancels(
        self,
    ) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = initialize_home(temporary.name)
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation, block_start=True)
        manager_reader = FakeSequentialHttpCancellationPreflightReader(delegation_id=custody._id(5))
        manager = custody._manager(
            behavior,
            cancellation_preflight_reader=manager_reader,
        )
        self.addCleanup(custody._safe_close, manager)
        self.addCleanup(behavior.finish_start.set)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        manager.decide_initial_approval(
            challenge_id=result.challenge_packet.challenge_id,
            command=custody._initial_command(result),
        )
        start_preflight, start_reservation = custody._start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="retention-live-start",
        )
        command = _cancellation_command()
        durable_reader = FakeSequentialHttpCancellationPreflightReader(delegation_id=custody._id(5))
        idempotency = SequentialHttpIdempotencyCoordinator(
            storage_provider=sqlite_storage_provider(home)
        )
        value = _cancellation_input(command)
        idempotency.reserve_cancellation(
            value=value,
            idempotency_key="retention-live-duplicate",
            now=_NOW,
        )
        metadata = _CancellationMetadataClassifier(SequentialHttpDurableMetadataState.RUNNING)
        coordinator = _coordinator(
            manager=manager,
            idempotency=idempotency,
            durable_reader=durable_reader,
            metadata=metadata,
        )

        with ThreadPoolExecutor(max_workers=1) as pool:
            started = pool.submit(
                manager.start_run,
                preflight=start_preflight,
                reservation=start_reservation,
            )
            self.assertTrue(behavior.start_entered.wait(1.0))

            for _ in range(_RETRY_COUNT):
                duplicate = coordinator.cancel(
                    command=command,
                    verified_authority_scope=_AUTHORITY_SCOPE,
                    idempotency_key="retention-live-duplicate",
                )
                self.assertIs(
                    duplicate.state,
                    AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS,
                )

            self.assertEqual(manager_reader.read_count, 0)
            self.assertEqual(behavior.cancellation_preflight_count, 0)
            self.assertEqual(behavior.cancel_count, 0)
            self.assertEqual(len(manager._nonlive_cancellation_preflights), 0)

            fresh = coordinator.cancel(
                command=command,
                verified_authority_scope=_AUTHORITY_SCOPE,
                idempotency_key="retention-live-fresh",
            )
            self.assertIs(fresh.state, AgentRunSequentialCommandResultState.CANCELLED)
            self.assertEqual(manager_reader.read_count, 1)
            self.assertEqual(behavior.cancellation_preflight_count, 1)
            self.assertEqual(behavior.cancel_count, 1)
            self.assertIs(
                started.result(timeout=1.0).state,
                AgentRunSequentialCommandResultState.FAILED,
            )

        self.assertTrue(manager.close().complete)

    def test_nonlive_duplicate_and_conflict_retries_never_fill_preflight_pool(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = initialize_home(temporary.name)
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation)
        manager_reader = FakeSequentialHttpCancellationPreflightReader(
            delegation_id=custody._id(5),
            state=SequentialHttpCancellationDurablePreflightState.ALREADY_TERMINAL,
        )
        manager = custody._manager(
            behavior,
            cancellation_preflight_reader=manager_reader,
        )
        self.addCleanup(custody._safe_close, manager)
        command = _cancellation_command()
        value = _cancellation_input(command)
        durable_reader = FakeSequentialHttpCancellationPreflightReader(
            delegation_id=custody._id(5),
            state=SequentialHttpCancellationDurablePreflightState.ALREADY_TERMINAL,
        )
        idempotency = SequentialHttpIdempotencyCoordinator(
            storage_provider=sqlite_storage_provider(home)
        )
        idempotency.reserve_cancellation(
            value=value,
            idempotency_key="retention-nonlive-duplicate",
            now=_NOW,
        )
        conflict_payload = value.to_payload()
        conflict_payload["expected_delegation_revision"] = 2
        idempotency.reserve_cancellation(
            value=SequentialHttpCancelIdempotencyInput(conflict_payload),
            idempotency_key="retention-nonlive-conflict",
            now=_NOW,
        )
        metadata = _CancellationMetadataClassifier(SequentialHttpDurableMetadataState.CANCELLED)
        coordinator = _coordinator(
            manager=manager,
            idempotency=idempotency,
            durable_reader=durable_reader,
            metadata=metadata,
        )

        for _ in range(_RETRY_COUNT):
            duplicate = coordinator.cancel(
                command=command,
                verified_authority_scope=_AUTHORITY_SCOPE,
                idempotency_key="retention-nonlive-duplicate",
            )
            conflict = coordinator.cancel(
                command=command,
                verified_authority_scope=_AUTHORITY_SCOPE,
                idempotency_key="retention-nonlive-conflict",
            )
            self.assertIs(
                duplicate.state,
                AgentRunSequentialCommandResultState.DUPLICATE_IN_PROGRESS,
            )
            self.assertIs(
                conflict.state,
                AgentRunSequentialCommandResultState.IDEMPOTENCY_CONFLICT,
            )

        self.assertEqual(manager_reader.read_count, 0)
        self.assertEqual(behavior.cancellation_preflight_count, 0)
        self.assertEqual(len(manager._nonlive_cancellation_preflights), 0)

        fresh = coordinator.cancel(
            command=command,
            verified_authority_scope=_AUTHORITY_SCOPE,
            idempotency_key="retention-nonlive-fresh",
        )
        self.assertIs(fresh.state, AgentRunSequentialCommandResultState.ALREADY_TERMINAL)
        self.assertEqual(manager_reader.read_count, 1)
        self.assertEqual(len(manager._nonlive_cancellation_preflights), 0)
        self.assertTrue(manager.close().complete)


def _coordinator(
    *,
    manager: object,
    idempotency: SequentialHttpIdempotencyCoordinator,
    durable_reader: FakeSequentialHttpCancellationPreflightReader,
    metadata: _CancellationMetadataClassifier,
) -> SequentialHttpAgentRunCommandCoordinator:
    return SequentialHttpAgentRunCommandCoordinator(
        custody_manager=manager,  # type: ignore[arg-type]
        idempotency_coordinator=idempotency,
        metadata_classifier=metadata,
        start_preflight_reader=_UnusedStartPreflightReader(),
        cancellation_preflight_reader=durable_reader,
        timestamp_now=_Clock(),
    )


def _cancellation_command() -> SequentialHttpCancellationCommand:
    return SequentialHttpCancellationCommand(
        job_id=custody._id(3),
        run_id=custody._id(4),
        expected_delegation_revision=1,
    )


def _cancellation_input(
    command: SequentialHttpCancellationCommand,
) -> SequentialHttpCancelIdempotencyInput:
    return SequentialHttpCancelIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": _AUTHORITY_SCOPE,
            "job_id": command.job_id,
            "run_id": command.run_id,
            "delegation_id": custody._id(5),
            "expected_delegation_revision": command.expected_delegation_revision,
        }
    )


if __name__ == "__main__":
    unittest.main()
