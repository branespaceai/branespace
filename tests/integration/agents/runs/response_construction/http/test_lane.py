from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from threading import get_ident

from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    SequentialRunResponseConstructionInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpChallengeOwnershipDisposition,
    SequentialHttpInitialApprovalOutcome,
    SequentialHttpResponseConstructionChallengePreparationResult,
    SequentialHttpResponseConstructionInitialApprovalCommand,
    SequentialHttpResponseConstructionStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.construction.command_projections import (
    project_sequential_http_response_construction_outcome_unknown,
)
from branespace.app.services.agents.runs.sequential.http.construction.transport_destination import (
    _acknowledge_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_lane_producer,
    _open_sequential_http_response_construction_response_destination,
    _publish_sequential_http_response_construction_metadata_result,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProof,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    new_sequential_run_approval_decision_result,
)
from tests.integration.agents.runs.response_construction.http.test_metadata_projection import (
    _BEFORE_EXPIRY,
    _construction_input,
    _http_fixture,
)
from tests.integration.agents.runs.response_construction.http.test_routes import (
    _selected_decision_payload,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class _UnusedCancellationReader:
    def preflight_cancellation(self, *_args: object, **_kwargs: object) -> None:
        raise AssertionError("selected-v2 start must not enter cancellation metadata")


class _SelectedOwner:
    def __init__(self) -> None:
        self.thread_id = get_ident()
        self.packet, _plan, self.prepare_result, _challenge = _http_fixture()
        self.closed = False
        self.v1_calls = 0

    def prepare_response_construction(self, request):
        self._require_thread()
        self.assert_exact(request, self.packet.prepare_request)
        return SequentialHttpResponseConstructionChallengePreparationResult(
            state=SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED,
            prepare_result=self.prepare_result,
        )

    def decide_response_construction_initial_approval(self, command):
        self._require_thread()
        self.assert_exact(command.challenge_packet, self.packet)
        return self._approved()

    def classify_response_construction_initial_approval(self):
        self._require_thread()
        return self._approved()

    def preflight_response_construction_start(
        self,
        command,
        *,
        verified_authority_scope,
    ):
        self._require_thread()
        self.assert_exact(command.challenge_packet, self.packet)
        value = _construction_input()
        self.assert_exact(verified_authority_scope, value.authority_scope)
        return value

    def start_response_construction(
        self,
        command,
        *,
        command_input,
        release_custody,
        live_control,
        response_producer,
    ):
        self._require_thread()
        self.assert_exact(command.challenge_packet, self.packet)
        self.assert_exact(command_input, _construction_input())
        self.assertTrue(release_custody._admits_response_construction_operation(command_input))
        self.assertIsNotNone(live_control)
        result = project_sequential_http_response_construction_outcome_unknown(
            command_input=command_input,
            evidence=None,
        )
        _publish_sequential_http_response_construction_metadata_result(
            producer=response_producer,
            command_input=command_input,
            result=result,
        )
        return None

    def abandon(self, _reason) -> None:
        self._require_thread()

    def close(self) -> None:
        self._require_thread()
        self.closed = True

    def prepare(self, *_args: object, **_kwargs: object) -> None:
        self.v1_calls += 1
        raise AssertionError("selected-v2 lane entered v1 preparation")

    def decide_initial_approval(self, *_args: object, **_kwargs: object) -> None:
        self.v1_calls += 1
        raise AssertionError("selected-v2 lane entered v1 approval")

    def classify_initial_approval(self) -> None:
        self.v1_calls += 1
        raise AssertionError("selected-v2 lane entered v1 classification")

    def preflight_start(self, *_args: object, **_kwargs: object) -> None:
        self.v1_calls += 1
        raise AssertionError("selected-v2 lane entered v1 start preflight")

    def start(self, *_args: object, **_kwargs: object) -> None:
        self.v1_calls += 1
        raise AssertionError("selected-v2 lane entered v1 start")

    def _approved(self) -> SequentialHttpInitialApprovalOutcome:
        return SequentialHttpInitialApprovalOutcome(
            result=new_sequential_run_approval_decision_result(
                challenge_id=self.packet.challenge_id,
                state=SequentialRunApprovalDecisionResultState.APPROVED,
            ),
            ownership_disposition=(SequentialHttpChallengeOwnershipDisposition.RETAIN_PREPARED),
        )

    def _require_thread(self) -> None:
        self.assertEqual(get_ident(), self.thread_id)

    @staticmethod
    def assert_exact(left: object, right: object) -> None:
        if left != right:
            raise AssertionError("exact selected-v2 correlation failed")

    @staticmethod
    def assertTrue(value: object) -> None:
        if value is not True:
            raise AssertionError("selected-v2 custody was not admitted")

    @staticmethod
    def assertIsNotNone(value: object) -> None:
        if value is None:
            raise AssertionError("selected-v2 live publication is missing")

    @staticmethod
    def assertEqual(left: object, right: object) -> None:
        if left != right:
            raise AssertionError("selected-v2 owner thread drifted")


class _SelectedFactory:
    def __init__(self) -> None:
        self.owner: _SelectedOwner | None = None

    def create_owner(self) -> _SelectedOwner:
        self.owner = _SelectedOwner()
        return self.owner


class SequentialResponseConstructionHttpLaneTests(unittest.TestCase):
    def test_exact_v2_prepare_approval_and_start_never_enter_v1_owner_family(self) -> None:
        packet, plan, _result, _challenge = _http_fixture()
        factory = _SelectedFactory()
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            idempotency = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            manager = SequentialHttpChallengeCustodyManager(
                owner_factory=factory,
                response_construction_owner_factory=factory,
                cancellation_preflight_reader=_UnusedCancellationReader(),
                utc_now=lambda: datetime(2026, 7, 26, 12, 0, 2, tzinfo=UTC),
            )
            preparation = manager.prepare_response_construction(packet.prepare_request)
            decision_payload = _selected_decision_payload()
            approval = manager.decide_response_construction_initial_approval(
                challenge_id=packet.challenge_id,
                command=SequentialHttpResponseConstructionInitialApprovalCommand(
                    challenge_packet=packet,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                    presenter_proof=WebShellPresenterProof.from_payload(
                        decision_payload["presenter_proof"]
                    ),
                ),
            )
            value = _construction_input()
            preflight = manager.preflight_response_construction_start(
                command=SequentialHttpResponseConstructionStartCommand(packet),
                verified_authority_scope=plan.payload["authority_scope"],
                idempotency_key="selected-v2-lane-start",
                expected_idempotency_input=value,
            )
            reservation = idempotency.reserve_construction_start(
                value=value,
                idempotency_key="selected-v2-lane-start",
                now=_BEFORE_EXPIRY,
            )
            destination = _open_sequential_http_response_construction_response_destination(
                command_input=value
            )
            response_producer = _claim_sequential_http_response_construction_lane_producer(
                destination
            )
            self.assertIsNone(
                manager.start_response_construction(
                    preflight=preflight,
                    reservation=reservation,
                    idempotency_coordinator=idempotency,
                    response_producer=response_producer,
                )
            )
            handoff = _claim_sequential_http_response_construction_handoff(destination)
            _acknowledge_sequential_http_response_construction_handoff(
                destination,
                handoff=handoff,
            )
            transport = handoff.take()
            manager.close()

        self.assertIs(
            preparation.state,
            SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED,
        )
        self.assertIs(approval.state, SequentialRunApprovalDecisionResultState.APPROVED)
        result = parse_agent_run_sequential_response_construction_command_result(
            json.loads(transport.body)
        )
        self.assertIs(
            result.state,
            AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(transport.cache_control, "no-store")
        self.assertIsNotNone(factory.owner)
        assert factory.owner is not None
        self.assertTrue(factory.owner.closed)
        self.assertEqual(factory.owner.v1_calls, 0)


if __name__ == "__main__":
    unittest.main()
