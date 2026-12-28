from __future__ import annotations

import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpChallengeLaneState,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpResponseConstructionStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.challenge.idempotency_gates import (
    SequentialHttpResponseConstructionStartPreflight,
    _new_response_construction_start_preflight,
)
from branespace.app.services.agents.runs.sequential.http.challenge.lane import (
    _SequentialHttpChallengeLane,
    _TypedReply,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.construction import (
    release_custody as release_custody_module,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plan_validation import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareRequest,
    new_sequential_run_response_construction_challenge_packet,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeToken,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from tests.support.computer.resources.descriptors import _descriptor
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_AUTHORITY_SCOPE = "app_home:/tmp/brane"
_NOW = "2026-08-02T10:00:03Z"
_LATER = "2026-08-02T10:00:04Z"
_BINDING_DIGEST = "sha256:" + ("3" * 64)
_PLAN_COMMITMENT = "hmac-sha256:" + ("7" * 64)
_DISPLAY_DIGEST = "sha256:" + ("8" * 64)


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _v2_packet(*, challenge_ordinal: int = 1):
    descriptor = _descriptor()
    request = SequentialRunResponseConstructionPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 2,
            "agent_provider_id": "agent.example",
            "model_provider_id": "model.example",
            "model_id": "example-model",
            "presenter_session_id": _id(14),
            "memory_mode": "disabled",
            "memory_recall_provider_id": None,
            "memory_observe_provider_id": None,
            "memory_scope_id": None,
            "resource_reference": descriptor.resource_reference,
            "computer_cwd": "/tmp",
            "computer_predicates": [
                {
                    "schema_id": "computer.execute.predicate.run_delegated.v1",
                    "schema_version": 1,
                    "predicate_ordinal": 1,
                    "approval_requirement": "run_delegated",
                    "predicate_kind": "exact_executable",
                    "executable": "/bin/printf",
                }
            ],
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 600,
            "request": {
                "schema_version": 1,
                "goal": [{"type": "text", "text": "vector"}],
            },
            "response_construction_selection": {
                "schema_id": "agent.run.sequential.response_construction_selection.v1",
                "schema_version": 1,
                "operator_provider_ids": [],
            },
        }
    )
    return new_sequential_run_response_construction_challenge_packet(
        challenge_id=_id(challenge_ordinal),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )


def _construction_input(
    packet,
    *,
    invocation_ordinal: int = 2,
    display_digest: str = _DISPLAY_DIGEST,
) -> SequentialHttpConstructionStartIdempotencyInput:
    return SequentialHttpConstructionStartIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": _AUTHORITY_SCOPE,
            "challenge_id": packet.challenge_id,
            "invocation_id": _id(invocation_ordinal),
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "binding_digest": _BINDING_DIGEST,
            "plan_commitment": _PLAN_COMMITMENT,
            "response_construction_display_digest": display_digest,
            "sink_adapter_id": (AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID),
        }
    )


def _preflight(
    packet,
    *,
    key: str,
    value: SequentialHttpConstructionStartIdempotencyInput | None = None,
) -> SequentialHttpResponseConstructionStartPreflight:
    exact = _construction_input(packet) if value is None else value
    return _new_response_construction_start_preflight(
        command=SequentialHttpResponseConstructionStartCommand(packet),
        idempotency_input=exact,
        expected_idempotency_input=exact,
        idempotency_key=key,
        verified_authority_scope=_AUTHORITY_SCOPE,
    )


def _lane(packet) -> _SequentialHttpChallengeLane:
    lane = _SequentialHttpChallengeLane(
        manager=object(),  # type: ignore[arg-type]
        factory=object(),  # type: ignore[arg-type]
        request=packet.prepare_request,
        preparation_reply=_TypedReply(),
        utc_now=lambda: datetime(2026, 8, 2, 10, 0, tzinfo=UTC),
        max_wake_seconds=0.1,
        abandon_retry_seconds=0.01,
        settlement_max_attempts=1,
    )
    with lane._lock:
        lane._challenge_id = packet.challenge_id
        lane._state = SequentialHttpChallengeLaneState.PREPARED
    return lane


def _reserve(
    coordinator: SequentialHttpIdempotencyCoordinator,
    preflight: SequentialHttpResponseConstructionStartPreflight,
    *,
    key: str,
):
    return coordinator.reserve_construction_start(
        value=preflight.idempotency_input,
        idempotency_key=key,
        now=_NOW,
    )


def _withhold_disclosure(custody):
    return custody.fail(
        failure_state=AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
        now=_LATER,
    )


def _minted(
    home: Path,
    *,
    key: str,
    challenge_ordinal: int = 1,
    invocation_ordinal: int = 2,
):
    packet = _v2_packet(challenge_ordinal=challenge_ordinal)
    value = _construction_input(packet, invocation_ordinal=invocation_ordinal)
    preflight = _preflight(packet, key=key, value=value)
    coordinator = SequentialHttpIdempotencyCoordinator(
        storage_provider=sqlite_storage_provider(home)
    )
    reservation = _reserve(coordinator, preflight, key=key)
    lane = _lane(packet)
    lane._register_response_construction_start_preflight(preflight)
    custody = lane._mint_response_construction_start_release_custody(
        preflight=preflight,
        reservation=reservation,
        idempotency_coordinator=coordinator,
    )
    return lane, coordinator, reservation, custody


class SequentialResponseConstructionHttpChallengeReleaseCustodyTests(unittest.TestCase):
    def test_secondary_registry_reclaim_preserves_durable_replay_and_later_success(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            packet = _v2_packet(challenge_ordinal=41)
            value = _construction_input(packet, invocation_ordinal=42)
            lane = _lane(packet)
            capacity = release_custody_module._MAX_PENDING_IDEMPOTENCY_PREFLIGHTS
            for ordinal in range(capacity):
                lane._register_response_construction_start_preflight(
                    _preflight(packet, key=f"pending-{ordinal}", value=value)
                )
            overflow_key = "pending-overflow"
            overflow = _preflight(packet, key=overflow_key, value=value)
            overflow_reservation = _reserve(
                coordinator,
                overflow,
                key=overflow_key,
            )

            with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
                lane._register_response_construction_start_preflight(overflow)

            state = lane._response_construction_release_state
            self.assertEqual(len(state.start_preflights), capacity)
            self.assertIsNone(state.start_preflight)
            self.assertIsNone(state.release_custody)
            self.assertFalse(state.terminal_attempted)
            self.assertFalse(overflow_reservation._terminal_attempted)
            self.assertIs(
                overflow_reservation.record.state,
                CommandIdempotencyRecordState.IN_PROGRESS,
            )
            state.close()
            self.assertEqual(state.start_preflights, set())

            restarted = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            duplicate = restarted.reserve_construction_start(
                value=value,
                idempotency_key=overflow_key,
                now=_LATER,
            )
            self.assertIs(
                duplicate.state,
                CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
            )
            replay_lane = _lane(packet)
            replay_preflight = _preflight(packet, key=overflow_key, value=value)
            replay_lane._register_response_construction_start_preflight(replay_preflight)
            with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
                replay_lane._mint_response_construction_start_release_custody(
                    preflight=replay_preflight,
                    reservation=duplicate,
                    idempotency_coordinator=restarted,
                )
            self.assertIsNone(replay_lane._response_construction_release_state.release_custody)

            success_packet = _v2_packet(challenge_ordinal=43)
            success_value = _construction_input(success_packet, invocation_ordinal=44)
            success_key = "later-unrelated-success"
            success_preflight = _preflight(
                success_packet,
                key=success_key,
                value=success_value,
            )
            success_reservation = restarted.reserve_construction_start(
                value=success_value,
                idempotency_key=success_key,
                now=_NOW,
            )
            success_lane = _lane(success_packet)
            success_lane._register_response_construction_start_preflight(success_preflight)
            custody = success_lane._mint_response_construction_start_release_custody(
                preflight=success_preflight,
                reservation=success_reservation,
                idempotency_coordinator=restarted,
            )
            terminal = custody.claim_release(now=_LATER)
            self.assertTrue(terminal.release_claim_proven)
            success_lane._response_construction_release_state.close()

            completed_restart = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            completed_duplicate = completed_restart.reserve_construction_start(
                value=success_value,
                idempotency_key=success_key,
                now=_LATER,
            )
            self.assertIs(
                completed_duplicate.state,
                CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
            )
            self.assertIs(
                completed_duplicate.record.state,
                CommandIdempotencyRecordState.COMPLETED,
            )
            completed_lane = _lane(success_packet)
            completed_preflight = _preflight(
                success_packet,
                key=success_key,
                value=success_value,
            )
            completed_lane._register_response_construction_start_preflight(completed_preflight)
            with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
                completed_lane._mint_response_construction_start_release_custody(
                    preflight=completed_preflight,
                    reservation=completed_duplicate,
                    idempotency_coordinator=completed_restart,
                )

    def test_operation_admission_is_exact_cross_custody_and_stale_state_safe(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            lane_a, _coordinator_a, _reservation_a, custody_a = _minted(
                home,
                key="operation-admission-a",
                challenge_ordinal=31,
                invocation_ordinal=32,
            )
            lane_b, _coordinator_b, _reservation_b, custody_b = _minted(
                home,
                key="operation-admission-b",
                challenge_ordinal=33,
                invocation_ordinal=34,
            )
            input_a = _construction_input(
                _v2_packet(challenge_ordinal=31),
                invocation_ordinal=32,
            )
            input_b = _construction_input(
                _v2_packet(challenge_ordinal=33),
                invocation_ordinal=34,
            )

            self.assertTrue(custody_a._admits_response_construction_operation(input_a))
            self.assertTrue(custody_b._admits_response_construction_operation(input_b))
            self.assertFalse(custody_a._admits_response_construction_operation(input_b))
            self.assertFalse(custody_b._admits_response_construction_operation(input_a))
            self.assertFalse(
                lane_a._admits_response_construction_operation(
                    custody=custody_b,
                    value=input_a,
                )
            )
            self.assertFalse(
                custody_a._admits_response_construction_operation(  # type: ignore[arg-type]
                    object()
                )
            )

            with lane_a._lock:
                lane_a._state = SequentialHttpChallengeLaneState.ABANDONING
            self.assertFalse(custody_a._admits_response_construction_operation(input_a))
            self.assertTrue(custody_b._admits_response_construction_operation(input_b))

            _withhold_disclosure(custody_b)
            self.assertFalse(custody_b._admits_response_construction_operation(input_b))

    def test_claimed_state_and_shutdown_winners_prevent_terminal_attempts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            lane, _coordinator, _reservation, custody = _minted(
                home,
                key="lost-claimed-state",
            )
            with lane._lock:
                lane._state = SequentialHttpChallengeLaneState.ABANDONING
            with (
                patch.object(
                    SequentialHttpIdempotencyCoordinator,
                    "claim_construction_start_release",
                ) as claimed,
                self.assertRaises(SequentialHttpChallengeOwnerUnavailableError),
            ):
                custody.claim_release(now=_LATER)
            claimed.assert_not_called()
            self.assertFalse(lane._response_construction_release_state.terminal_attempted)

        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            lane, _coordinator, _reservation, custody = _minted(
                home,
                key="shutdown-wins",
            )
            lane.request_host_shutdown()
            with (
                patch.object(
                    SequentialHttpIdempotencyCoordinator,
                    "claim_construction_start_release",
                ) as claimed,
                patch.object(
                    SequentialHttpIdempotencyCoordinator,
                    "fail_construction_start",
                ) as failed,
            ):
                with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
                    custody.claim_release(now=_LATER)
                with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
                    _withhold_disclosure(custody)
            claimed.assert_not_called()
            failed.assert_not_called()
            self.assertFalse(lane._response_construction_release_state.terminal_attempted)

    def test_release_holds_the_existing_shutdown_lock_through_strict_readback(self) -> None:
        entered = threading.Event()
        finish = threading.Event()
        shutdown_started = threading.Event()
        shutdown_finished = threading.Event()
        claim_result: list[object] = []
        claim_errors: list[BaseException] = []

        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            lane, _coordinator, _reservation, custody = _minted(
                home,
                key="claim-wins-shutdown-race",
            )
            original = SequentialHttpIdempotencyCoordinator.claim_construction_start_release

            def blocking_claim(
                coordinator: SequentialHttpIdempotencyCoordinator,
                *,
                reservation,
                now: str,
            ):
                entered.set()
                if not finish.wait(1.0):
                    raise RuntimeError("test terminalizer did not resume")
                return original(
                    coordinator,
                    reservation=reservation,
                    now=now,
                )

            def claim() -> None:
                try:
                    claim_result.append(custody.claim_release(now=_LATER))
                except BaseException as error:
                    claim_errors.append(error)

            def shutdown() -> None:
                shutdown_started.set()
                lane.request_host_shutdown()
                shutdown_finished.set()

            with patch.object(
                SequentialHttpIdempotencyCoordinator,
                "claim_construction_start_release",
                autospec=True,
                side_effect=blocking_claim,
            ):
                claim_thread = threading.Thread(target=claim)
                shutdown_thread = threading.Thread(target=shutdown)
                claim_thread.start()
                self.assertTrue(entered.wait(1.0))
                self.assertFalse(lane._lock.acquire(blocking=False))
                shutdown_thread.start()
                self.assertTrue(shutdown_started.wait(1.0))
                self.assertFalse(shutdown_finished.wait(0.05))
                self.assertFalse(lane._shutdown_requested)
                finish.set()
                claim_thread.join(1.0)
                shutdown_thread.join(1.0)

        self.assertFalse(claim_thread.is_alive())
        self.assertFalse(shutdown_thread.is_alive())
        self.assertEqual(claim_errors, [])
        self.assertEqual(len(claim_result), 1)
        self.assertTrue(claim_result[0].release_claim_proven)
        self.assertTrue(shutdown_finished.is_set())
        self.assertTrue(lane._shutdown_requested)


if __name__ == "__main__":
    unittest.main()
