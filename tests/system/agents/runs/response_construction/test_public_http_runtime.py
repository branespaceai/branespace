from __future__ import annotations

import tempfile
import unittest
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
)
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_persistence import (
    read_durable_sequential_run_response_construction_challenge,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agents.runs.sequential.http.commands.commands import (
    SequentialHttpAgentRunCommandCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.construction import (
    production_owner as owner_module,
)
from branespace.app.services.agents.runs.sequential.http.construction.commands import (
    SequentialHttpResponseConstructionCommandCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.construction.production_owner import (
    ProductionSequentialHttpResponseConstructionChallengeOwnerFactory,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    parse_sequential_run_response_construction_prepare_result,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.runs.response_construction.http.test_production_owner import (
    _request,
)
from tests.integration.agents.runs.response_construction.preparation.test_preparation import (
    _PRIVATE_GOAL,
)
from tests.integration.agents.runs.sequential.admission.test_http_preparation import (
    _proof,
    _web_presenter,
)
from tests.support.agents.sequential.runtime import (
    sequential_runtime_fixture,
)
from tests.support.agents.storage_inspection.commands import (
    SQLiteSequentialHttpDurableMetadataAdapter,
)
from tests.support.agents.storage_inspection.construction import (
    SQLiteSequentialHttpResponseConstructionMetadataAdapter,
)
from tests.support.http.fakes import StaticStatusService
from tests.support.secrets.recording_vault import RecordingReadWriteVault

_AUTHORIZATION = "Bearer local-secret"
_ORIGIN = "http://127.0.0.1:8766"
_CHALLENGES = "/api/v1/agent-runs/sequential/challenges"
_START = "/api/v1/agent-runs/sequential"
_PRIVATE_LINK = "https://private.example/http-secret"
_PUBLIC_RESPONSE = f"before {_PRIVATE_LINK} after"
_LINK_HANDLER_SOURCE = f"""def handle(request, context):
    return {{'schema_version': 1, 'output': [{{'type': 'text', 'text': {_PUBLIC_RESPONSE!r}}}]}}
"""


class SequentialResponseConstructionPublicHttpRuntimeTests(unittest.TestCase):
    def test_prepare_approve_start_duplicate_and_restart_are_real_http(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_LINK_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                with_response_construction_provider=True,
            ) as fixture,
            _web_presenter(fixture) as presenter,
            patch.object(
                owner_module,
                "default_secret_vault_registry",
                return_value=RecordingReadWriteVault(),
            ),
        ):
            graph = _http_graph(fixture, presenter=presenter)
            try:
                with TestClient(graph.app) as client:
                    prepare = client.post(
                        _CHALLENGES,
                        headers=_headers(origin=True),
                        json=to_json_compatible(
                            _request(
                                fixture,
                                presenter_session_id=presenter.session.presenter_session_id,
                            ).payload
                        ),
                    )
                    self.assertEqual(prepare.status_code, 201, prepare.text)
                    self.assertEqual(prepare.headers["cache-control"], "no-store")
                    prepare_result = parse_sequential_run_response_construction_prepare_result(
                        prepare.json()
                    )
                    challenge = read_durable_sequential_run_response_construction_challenge(
                        app_home=fixture.app_home,
                        storage_provider=runtime_storage_provider(
                            fixture.app_home, fixture.mounted_runtime.loading_result
                        ),
                        expected_history=None,
                        challenge_id=prepare_result.challenge_packet.challenge_id,
                    )
                    self.assertIsNotNone(challenge)
                    presenter.clock.value += timedelta(seconds=1)
                    approval = client.post(
                        f"{_CHALLENGES}/{prepare_result.challenge_packet.challenge_id}/approval-decisions",
                        headers=_headers(origin=True),
                        json={
                            "schema_id": ("agent.run.approval_decision.sequential_trusted_host.v2"),
                            "schema_version": 2,
                            "challenge_packet": to_json_compatible(
                                prepare_result.challenge_packet.to_transport_payload()
                            ),
                            "decision": "approve",
                            "presenter_proof": _proof(
                                challenge=challenge,
                                session=presenter.session,
                                decision=SequentialRunApprovalDecisionValue.APPROVE,
                            ).to_payload(),
                        },
                    )
                    self.assertEqual(approval.status_code, 200, approval.text)
                    self.assertEqual(approval.json()["state"], "approved")
                    first = client.post(
                        _START,
                        headers=_headers(idempotency_key="selected-v2-public-rehearsal"),
                        json=to_json_compatible(
                            prepare_result.challenge_packet.to_transport_payload()
                        ),
                    )
                    self.assertEqual(first.status_code, 200, first.text)
                    self.assertEqual(first.headers["cache-control"], "no-store")
                    self.assertEqual(first.headers["content-type"], "application/json")
                    first_result = parse_agent_run_sequential_response_construction_command_result(
                        first.json()
                    )
                    self.assertIs(
                        first_result.state,
                        AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
                    )
                    self.assertIsNotNone(first_result.disclosure)
                    assert first_result.disclosure is not None
                    self.assertEqual(
                        first_result.disclosure.payload["blocks"],
                        [{"type": "text", "text": "before [link removed] after"}],
                    )
                    self.assertNotIn(_PRIVATE_LINK, first.text)
                    with patch.object(
                        type(graph.response_factory),
                        "create_owner",
                        side_effect=AssertionError("duplicate invoked live owner"),
                    ):
                        duplicate = client.post(
                            _START,
                            headers=_headers(idempotency_key="selected-v2-public-rehearsal"),
                            json=to_json_compatible(
                                prepare_result.challenge_packet.to_transport_payload()
                            ),
                        )
                    _assert_duplicate(self, duplicate)
            finally:
                graph.close()

            restarted = _http_graph(fixture, presenter=presenter)
            try:
                with (
                    patch.object(
                        type(restarted.response_factory),
                        "create_owner",
                        side_effect=AssertionError("duplicate invoked live owner"),
                    ),
                    TestClient(restarted.app) as client,
                ):
                    duplicate_after_restart = client.post(
                        _START,
                        headers=_headers(idempotency_key="selected-v2-public-rehearsal"),
                        json=to_json_compatible(
                            prepare_result.challenge_packet.to_transport_payload()
                        ),
                    )
                    _assert_duplicate(self, duplicate_after_restart)
            finally:
                restarted.close()


@dataclass(slots=True)
class _HttpGraph:
    app: object
    custody: SequentialHttpChallengeCustodyManager
    lanes: SequentialHttpServerExecutionLanes
    response_factory: ProductionSequentialHttpResponseConstructionChallengeOwnerFactory

    def close(self) -> None:
        evidence = self.custody.close()
        self.lanes.close_after_custody_settlement()
        if not evidence.complete:
            raise AssertionError("HTTP challenge custody did not settle")


class _UnusedV1OwnerFactory:
    def create_owner(self):
        raise AssertionError("selected-v2 request entered the v1 owner")


def _http_graph(fixture, *, presenter) -> _HttpGraph:
    app_home = fixture.app_home
    provider = runtime_storage_provider(app_home, fixture.mounted_runtime.loading_result)
    authority_scope = f"app_home:{app_home}"
    metadata = SQLiteSequentialHttpDurableMetadataAdapter(app_home=app_home)
    gates = ComputerExecutionProcessGates()
    response_factory = ProductionSequentialHttpResponseConstructionChallengeOwnerFactory(
        home=app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        verified_authority_scope=authority_scope,
        computer_process_gates=gates,
        metadata_classifier=metadata,
        presenter_registry=presenter.registry,
        shell_origin=presenter.session.shell_origin,
    )
    custody = SequentialHttpChallengeCustodyManager(
        owner_factory=_UnusedV1OwnerFactory(),
        response_construction_owner_factory=response_factory,
        cancellation_preflight_reader=metadata,
    )
    v1_commands = SequentialHttpAgentRunCommandCoordinator(
        custody_manager=custody,
        idempotency_coordinator=SequentialHttpIdempotencyCoordinator(storage_provider=provider),
        metadata_classifier=metadata,
        start_preflight_reader=metadata,
        cancellation_preflight_reader=metadata,
    )
    response_commands = SequentialHttpResponseConstructionCommandCoordinator(
        custody_manager=custody,
        idempotency_coordinator=SequentialHttpIdempotencyCoordinator(storage_provider=provider),
        metadata_reader=SQLiteSequentialHttpResponseConstructionMetadataAdapter(app_home=app_home),
    )
    lanes = SequentialHttpServerExecutionLanes()
    endpoint = AppSequentialAgentRunsHttpEndpoint(
        app_home=app_home,
        storage_provider=provider,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        authority_scope=authority_scope,
        challenge_custody=custody,
        command_coordinator=v1_commands,
        response_construction_command_coordinator=response_commands,
        execution_lanes=lanes,
        shell_origin=presenter.session.shell_origin,
    )
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    app = create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="local-secret",
                authority_scope=authority_scope,
            ),
            sequential_agent_runs_http_endpoint=endpoint,
        )
    )
    return _HttpGraph(
        app=app,
        custody=custody,
        lanes=lanes,
        response_factory=response_factory,
    )


def _headers(
    *,
    origin: bool = False,
    idempotency_key: str | None = None,
) -> dict[str, str]:
    headers = {"Authorization": _AUTHORIZATION}
    if origin:
        headers["Origin"] = _ORIGIN
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def _assert_duplicate(test: unittest.TestCase, response) -> None:
    test.assertEqual(response.status_code, 200, response.text)
    test.assertEqual(response.headers["cache-control"], "no-store")
    test.assertEqual(response.headers["content-type"], "application/json")
    result = parse_agent_run_sequential_response_construction_command_result(response.json())
    test.assertIs(
        result.state,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
    )
    test.assertIsNone(result.disclosure)


if __name__ == "__main__":
    unittest.main()
