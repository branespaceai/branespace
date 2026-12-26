from __future__ import annotations

import json
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.local_http.destination import (
    _open_local_http_response_construction_destination,
)
from branespace.app.services.agents.runs.sequential.construction.local_http.production import (
    ProductionSequentialHttpResponseConstructionExecutor,
)
from branespace.app.services.agents.runs.sequential.construction.operation import (
    source as source_module,
)
from branespace.app.services.agents.runs.sequential.construction.operation.operation import (
    _prepare_local_http_sequential_response_construction_operation,
)
from branespace.app.services.agents.runs.sequential.construction.operation.validation import (
    _http_operation_input,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpResponseConstructionStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.challenge.idempotency_gates import (
    _new_response_construction_start_preflight,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpFreshRowDisposition,
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.construction import sink as sink_module
from branespace.app.services.agents.runs.sequential.http.construction.handoff import (
    SequentialHttpResponseConstructionHandoffUnavailable,
)
from branespace.app.services.agents.runs.sequential.http.construction.release_custody import (
    _SequentialHttpResponseConstructionStartReleaseCustody,
)
from branespace.app.services.agents.runs.sequential.http.construction.sink import (
    SequentialHttpResponseConstructionSinkUnavailable,
    _execute_local_http_sequential_response_construction_operation,
)
from branespace.app.services.agents.runs.sequential.http.construction.transport_destination import (
    _acknowledge_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_lane_producer,
    _open_sequential_http_response_construction_response_destination,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    _TerminalSettlement,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
)
from tests.integration.agents.runs.response_construction.http.test_release_custody import (
    _LATER,
    _NOW,
    _lane,
)
from tests.support.substrate.home import sqlite_storage_provider
from tests.system.agents.runs.response_construction.test_operation import (
    PRIVATE_CANARY,
    _OperationFixture,
)


class SequentialResponseConstructionHttpSinkTests(unittest.TestCase):
    def test_success_prebuilds_before_completed_cas_and_hands_exact_bytes_once(self) -> None:
        with closing(
            _OperationFixture(text="selected HTTP disclosure", command_origin="local.http")
        ) as fixture:
            events: list[str] = []
            prepared = _http_operation(fixture, key="http-sink-success")
            original_prebuild = sink_module._prebuild_sequential_http_response_construction_result
            original_claim = _SequentialHttpResponseConstructionStartReleaseCustody.claim_release

            def prebuild(**values):
                events.append(f"prebuild:{values['result'].state.value}")
                return original_prebuild(**values)

            def claim(release, *, now: str):
                events.append("completed_cas")
                return original_claim(release, now=now)

            with (
                patch.object(
                    sink_module,
                    "_prebuild_sequential_http_response_construction_result",
                    new=prebuild,
                ),
                patch.object(
                    _SequentialHttpResponseConstructionStartReleaseCustody,
                    "claim_release",
                    new=claim,
                ),
            ):
                handoff = _execute_and_claim(prepared, now=_LATER)

            self.assertEqual(events, ["prebuild:succeeded", "completed_cas"])
            transport = handoff.take()
            result = _parse(transport.body)
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
            )
            self.assertIs(
                result.disclosure_disposition,
                AgentRunSequentialDisclosureDisposition.RELEASED,
            )
            assert result.disclosure is not None
            self.assertEqual(
                result.disclosure.payload["blocks"],
                [{"type": "text", "text": "selected HTTP disclosure"}],
            )
            self.assertEqual((transport.status_code, transport.cache_control), (200, "no-store"))
            self.assertNotIn(b"agent.run.sequential.command_result.v1", transport.body)
            self.assertIs(
                prepared.lane._response_construction_release_state.terminal_evidence.disposition,
                SequentialHttpFreshRowDisposition.COMPLETED,
            )
            with self.assertRaises(SequentialHttpResponseConstructionHandoffUnavailable):
                handoff.take()

    def test_preclaim_build_failure_known_fails_once_with_content_free_bytes(self) -> None:
        with closing(
            _OperationFixture(text=PRIVATE_CANARY, command_origin="local.http")
        ) as fixture:
            events: list[str] = []
            prepared = _http_operation(fixture, key="http-sink-withheld")
            original_prebuild = sink_module._prebuild_sequential_http_response_construction_result
            original_fail = _SequentialHttpResponseConstructionStartReleaseCustody.fail

            def prebuild(**values):
                events.append(f"prebuild:{values['result'].state.value}")
                return original_prebuild(**values)

            def fail(release, *, failure_state, now: str):
                events.append(f"failed_cas:{failure_state.value}")
                return original_fail(release, failure_state=failure_state, now=now)

            with (
                patch.object(
                    sink_module,
                    "_released_result",
                    side_effect=RuntimeError(PRIVATE_CANARY),
                ),
                patch.object(
                    sink_module,
                    "_prebuild_sequential_http_response_construction_result",
                    new=prebuild,
                ),
                patch.object(
                    _SequentialHttpResponseConstructionStartReleaseCustody,
                    "fail",
                    new=fail,
                ),
            ):
                handoff = _execute_and_claim(prepared, now=_LATER)

            self.assertEqual(
                events,
                ["prebuild:disclosure_withheld", "failed_cas:disclosure_withheld"],
            )
            transport = handoff.take()
            result = _parse(transport.body)
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
            )
            self.assertIsNone(result.disclosure)
            self.assertNotIn(PRIVATE_CANARY.encode(), transport.body)
            evidence = prepared.lane._response_construction_release_state.terminal_evidence
            self.assertIs(evidence.disposition, SequentialHttpFreshRowDisposition.FAILED)
            self.assertIs(evidence.record.state, CommandIdempotencyRecordState.FAILED)
            self.assertTrue(prepared.settlement._settled)
            self.assertIsNotNone(prepared.settlement._outcome)

    def test_completed_readback_uncertainty_discards_disclosure_and_never_falls_back(self) -> None:
        with closing(
            _OperationFixture(text=PRIVATE_CANARY, command_origin="local.http")
        ) as fixture:
            fail_calls = 0
            prepared = _http_operation(fixture, key="http-sink-unknown")
            original_fail = _SequentialHttpResponseConstructionStartReleaseCustody.fail

            def fail(*args, **kwargs):
                nonlocal fail_calls
                fail_calls += 1
                return original_fail(*args, **kwargs)

            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.construction.idempotency.read_command_idempotency",
                    side_effect=RuntimeError(PRIVATE_CANARY),
                ),
                patch.object(
                    _SequentialHttpResponseConstructionStartReleaseCustody,
                    "fail",
                    new=fail,
                ),
            ):
                handoff = _execute_and_claim(prepared, now=_LATER)

            result = _parse(handoff.take().body)
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
            )
            self.assertIsNone(result.disclosure)
            self.assertEqual(fail_calls, 0)
            self.assertTrue(prepared.lane._response_construction_release_state.terminal_attempted)
            self.assertFalse(
                prepared.lane._response_construction_release_state.terminal_evidence.finalization_proven
            )
            self.assertFalse(prepared.settlement._settled)
            self.assertIsNone(prepared.settlement._outcome)

    def test_shutdown_after_factory_blocks_x0_and_terminal_claim(self) -> None:
        with closing(
            _OperationFixture(text=PRIVATE_CANARY, command_origin="local.http")
        ) as fixture:
            prepared = _http_operation(fixture, key="http-sink-shutdown")
            with prepared.lane._lock:
                prepared.lane._shutdown_requested = True
            handoff = _execute_and_claim(prepared, now=_LATER)

            result = _parse(handoff.take().body)
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
            )
            self.assertIsNone(result.disclosure)
            self.assertFalse(prepared.lane._response_construction_release_state.terminal_attempted)
            self.assertIsNone(prepared.lane._response_construction_release_state.terminal_evidence)

    def test_wrong_input_and_cross_custody_do_not_consume_the_valid_operation(self) -> None:
        fixture_a = _OperationFixture(command_origin="local.http")
        fixture_b = None
        try:
            fixture_b = _OperationFixture(command_origin="local.http")
            first = _http_operation(fixture_a, key="http-sink-affinity-a")
            second = _http_operation(fixture_b, key="http-sink-affinity-b")
            raw = first.command_input.to_payload()
            raw["challenge_id"] = "00000000-0000-4000-8000-000000000099"
            wrong = SequentialHttpConstructionStartIdempotencyInput(raw)

            for command_input, custody in (
                (wrong, first.custody),
                (first.command_input, second.custody),
                (second.command_input, first.custody),
            ):
                with self.assertRaises(SequentialHttpResponseConstructionSinkUnavailable):
                    _execute_local_http_sequential_response_construction_operation(
                        operation=first.operation,
                        command_input=command_input,
                        release_custody=custody,
                        identity=first.identity,
                        settlement=first.settlement,
                        producer=first.producer,
                        now=_LATER,
                    )
            self.assertFalse(first.lane._response_construction_release_state.terminal_attempted)
            self.assertFalse(second.lane._response_construction_release_state.terminal_attempted)

            handoff = _execute_and_claim(first, now=_LATER)
            self.assertIs(
                _parse(handoff.take().body).state,
                AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
            )
        finally:
            try:
                fixture_a.close()
            finally:
                if fixture_b is not None:
                    fixture_b.close()


def _http_operation(fixture: _OperationFixture, *, key: str):
    initialize_database(fixture.runtime.app_home)
    live_custody = fixture.live_custody()
    facts = live_custody._operation._facts
    command_input = _http_operation_input(facts)
    packet = fixture.prepare_result.challenge_packet
    preflight = _new_response_construction_start_preflight(
        command=SequentialHttpResponseConstructionStartCommand(packet),
        idempotency_input=command_input,
        expected_idempotency_input=command_input,
        idempotency_key=key,
        verified_authority_scope=command_input.authority_scope,
    )
    coordinator = SequentialHttpIdempotencyCoordinator(
        storage_provider=sqlite_storage_provider(fixture.runtime.app_home)
    )
    reservation = coordinator.reserve_construction_start(
        value=command_input,
        idempotency_key=key,
        now=_NOW,
    )
    lane = _lane(packet)
    lane._register_response_construction_start_preflight(preflight)
    custody = lane._mint_response_construction_start_release_custody(
        preflight=preflight,
        reservation=reservation,
        idempotency_coordinator=coordinator,
    )
    identity = SequentialHttpConsumedRunIdentity(
        challenge_id=facts.consumed_challenge.challenge_id,
        invocation_id=facts.consumed_challenge.payload["invocation_id"],
        job_id=facts.consumed_challenge.payload["job_id"],
        run_id=facts.consumed_challenge.payload["run_id"],
        delegation_id=facts.consumed_challenge.payload["delegation_id"],
        memory_mode=facts.binding.payload["memory_mode"],
    )
    settlement = _TerminalSettlement()
    destination = _open_sequential_http_response_construction_response_destination(
        command_input=command_input
    )
    producer = _claim_sequential_http_response_construction_lane_producer(destination)
    operation_destination = _open_local_http_response_construction_destination(
        command_input=command_input,
        release_custody=custody,
        response_producer=producer,
    )
    source = object.__new__(ProductionSequentialHttpResponseConstructionExecutor)
    operation_destination._bind_source(source=source)
    operation_destination._live = live_custody
    operation_destination._state = "bound"
    with patch.object(
        source_module,
        "_strictly_read_sequential_execution_evidence",
        return_value=fixture.evidence,
    ):
        _prepare_local_http_sequential_response_construction_operation(
            live_custody=live_custody,
            execution=fixture.execution,
            http_release_authority=custody,
            destination=operation_destination,
        )
    operation = operation_destination._claim_operation(source=source)
    operation_destination._acknowledge_operation(source=source, operation=operation)
    return SimpleNamespace(
        operation=operation,
        command_input=command_input,
        custody=custody,
        lane=lane,
        identity=identity,
        settlement=settlement,
        producer=producer,
        destination=destination,
    )


def _execute_and_claim(prepared, *, now: str):
    _execute_local_http_sequential_response_construction_operation(
        operation=prepared.operation,
        command_input=prepared.command_input,
        release_custody=prepared.custody,
        identity=prepared.identity,
        settlement=prepared.settlement,
        producer=prepared.producer,
        now=now,
    )
    handoff = _claim_sequential_http_response_construction_handoff(prepared.destination)
    _acknowledge_sequential_http_response_construction_handoff(
        prepared.destination,
        handoff=handoff,
    )
    return handoff


def _parse(body: bytes):
    return parse_agent_run_sequential_response_construction_command_result(json.loads(body))


if __name__ == "__main__":
    unittest.main()
