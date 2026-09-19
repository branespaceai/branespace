from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.defaults import AppAgentRunDefaultsEndpoint
from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agent_runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agent_runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agent_runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agent_sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agent_sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.sequential_agent_run_composition_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.data_layer.sqlite.agents.conversation_turns.run_limits import (
    read_sequential_conversation_run_limits,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareRequest,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    run_limits_from_accepted_event,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.sessions.test_agent_sessions import (
    TEST_COMPUTER_SELECTION_ID,
    configured_service,
)
from tests.integration.agents.sessions.test_http_agent_sessions import (
    AUTHORIZATION,
    PATH,
    route_services,
)
from tests.integration.agents.sessions.test_http_sequential_presenter_preflight import (
    CURRENT_PRESENTER_SESSION_ID,
    REQUEST_PRESENTER_SESSION_ID,
    SHELL_ORIGIN,
)

DEFAULTS = {
    "computer_allowance": 4,
    "delegation_lifetime_seconds": 900,
    "response_operators": None,
}


class CapturedRunLimitsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.service, preset_id, preset_revision = configured_service(Path(temporary.name))
        sequential = create_sequential_agent_run_composition_preset_v5(
            home=self.service.app_home,
            display_name="Captured limits",
            agent_provider_id="ai.example.agent.sequential_trusted_host",
            agent_provider_plugin_id="ai.example.agent",
            model_provider_id="ai.example.model.default",
            model_provider_plugin_id="ai.example.model",
            model_id="example-model",
            memory_mode="bound",
            memory_plugin_id="ai.example.memory",
            memory_recall_provider_id="ai.example.memory.recall",
            memory_observe_provider_id="ai.example.memory.observe",
            memory_scope_id="default",
            computer_selection_id=TEST_COMPUTER_SELECTION_ID,
            image_generation_provider_id=None,
            image_generation_provider_plugin_id=None,
            image_generation_model_id=None,
            web_search_provider_id=None,
            web_search_provider_plugin_id=None,
            web_search_model_id=None,
            command_origin="local.cli",
        ).preset
        self.control = _Control()
        endpoint = AppAgentSessionEndpoint(
            service=self.service, worker=None, sequential_control=self.control
        )
        self.services = replace(
            route_services(endpoint),
            agent_run_defaults_endpoint=AppAgentRunDefaultsEndpoint(app_home=self.service.app_home),
        )
        self.client = TestClient(create_asgi_app(services=self.services))
        self.addCleanup(self.client.close)
        created = self.client.post(
            PATH, headers={**AUTHORIZATION, "Idempotency-Key": "create"}, json={}
        )
        self.session_id = created.json()["session"]["session_id"]
        self.url = f"{PATH}/{self.session_id}/turns"
        self.body = {
            "preset_id": preset_id,
            "preset_revision": preset_revision,
            "sequential_preset_id": sequential.preset_id,
            "sequential_preset_revision": sequential.revision,
            "model_id": None,
            "goal": [{"type": "text", "text": "Hello."}],
        }
        self.headers = {
            **AUTHORIZATION,
            "Idempotency-Key": "submit",
            "Origin": SHELL_ORIGIN,
            "Branespace-Presenter-Session-Id": REQUEST_PRESENTER_SESSION_ID,
        }

    def submit(self, **extra):
        return self.client.post(self.url, headers=self.headers, json={**self.body, **extra})

    def claimed_and_event(self):
        claimed = self.service.claim_next_turn(generation_id="00000000-0000-4000-8000-000000000151")
        self.assertIsNotNone(claimed)
        with closing(connect_readonly_database(database_path(self.service.app_home))) as connection:
            event = SQLiteEventStore(connection).get_event(claimed.accepted_event_id)
            limits = read_sequential_conversation_run_limits(connection, claimed=claimed)
        return claimed, event, limits

    def test_captured_acceptance_survives_changed_defaults_and_exact_retry(self):
        path = "/api/v1/agent-run-defaults"
        initial = self.client.get(path, headers=AUTHORIZATION)
        self.assertEqual(initial.status_code, 200, initial.text)
        saved = self.client.put(
            path,
            headers=AUTHORIZATION,
            json={
                "expected_revision": initial.json()["revision"],
                "defaults": DEFAULTS,
            },
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    self.services,
                    agent_run_defaults_endpoint=AppAgentRunDefaultsEndpoint(
                        app_home=self.service.app_home
                    ),
                )
            )
        )
        self.addCleanup(self.client.close)
        reloaded = self.client.get(path, headers=AUTHORIZATION)
        self.assertEqual(reloaded.status_code, 200, reloaded.text)
        self.assertEqual(reloaded.json(), saved.json())
        captured = reloaded.json()["defaults"]
        accepted = self.submit(run_defaults=captured)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertEqual(self.control.lifetimes, [900])
        replaced = self.client.put(
            path,
            headers=AUTHORIZATION,
            json={
                "expected_revision": reloaded.json()["revision"],
                "defaults": {
                    "computer_allowance": 1,
                    "delegation_lifetime_seconds": 3600,
                    "response_operators": ["operator.new"],
                },
            },
        )
        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.control.available = False
        duplicate = self.submit(run_defaults=captured)
        self.assertEqual(duplicate.status_code, 202, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(self.control.lifetimes, [900])
        changed = self.submit(run_defaults={**DEFAULTS, "computer_allowance": 3})
        self.assertEqual(changed.status_code, 422, changed.text)
        self.assertIn("idempotency key was already used", changed.text)
        claimed, event, limits = self.claimed_and_event()
        self.assertEqual(event.payload["schema_version"], 2)
        self.assertEqual(dict(event.payload["run_limits"]), limits.payload())
        self.assertEqual(limits.computer_allowance, 4)
        self.assertEqual(limits.delegation_lifetime_seconds, 900)
        self.assertNotIn("run_defaults", event.payload)
        self.assertNotIn("response_operators", event.payload)
        self.assert_real_runner_capture(claimed, limits)

    def assert_real_runner_capture(self, claimed, limits):
        presenter = Mock(return_value=SimpleNamespace())
        preparation = Mock(
            return_value=SimpleNamespace(
                state=SequentialRunInitialChallengePreparationState.UNAVAILABLE,
                reason=None,
                prepare_result=None,
            )
        )
        runner = ProductionAgentSessionSequentialRunner(
            app_home=self.service.app_home,
            authority_scope="app_home:disposable",
            host_generation_id=claimed.claimed_generation_id,
            shell_origin=SHELL_ORIGIN,
            presenter_registry=SimpleNamespace(resolve_active_successor=presenter),
            runtime_snapshot=None,
            computer_resources=SimpleNamespace(
                resolve_current_resource_reference_for_selection=lambda **_: (
                    "40000000-0000-4000-8000-000000000002"
                )
            ),
            challenge_custody=SimpleNamespace(prepare_conversation=preparation),
            command_coordinator=None,
            generated_artifact_handoff=SequentialGeneratedArtifactHandoff(),
        )
        history = AgentRunConversationHistorySource(messages=(), truncated=False)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("inputs", "work", "outputs"):
                (root / name).mkdir()
            workspace = AgentSessionOperationWorkspace(
                root=root,
                inputs=root / "inputs",
                work=root / "work",
                outputs=root / "outputs",
                _outputs_device=0,
                _outputs_inode=0,
            )
            with patch(
                "branespace.app.services.agent_runs.defaults.inspect_agent_run_defaults",
                side_effect=AssertionError("Execution must not read mutable defaults"),
            ):
                runner.invoke(
                    claimed=claimed,
                    goal_text_blocks=("Hello.",),
                    artifact_blocks=(),
                    conversation_history=history,
                    workspace=workspace,
                    activity_sink=lambda *_args: None,
                )
                preparation.assert_called_once()
                request = preparation.call_args.args[0]
                for key, value in limits.payload().items():
                    self.assertEqual(request.payload[key], value)
                self.assertEqual(presenter.call_args.kwargs["minimum_remaining_seconds"], 1200)
                with closing(
                    connect_readonly_database(database_path(self.service.app_home))
                ) as connection:
                    runner._revalidate_turn(
                        connection,
                        claimed=claimed,
                        prepare_request=request,
                        conversation_history=history,
                        workspace=workspace,
                    )
                    with self.assertRaisesRegex(
                        RuntimeError, "durable conversation turn selection changed"
                    ):
                        runner._revalidate_turn(
                            connection,
                            claimed=claimed,
                            prepare_request=SequentialRunPrepareRequest(
                                {**request.payload, "computer_allowance": 1}
                            ),
                            conversation_history=history,
                            workspace=workspace,
                        )

    def test_legacy_omission_preserves_event_and_digest_shape(self):
        from branespace.app.services.agent_sessions.lifecycle import submission

        with patch.object(
            submission,
            "command_idempotency_request_digest",
            wraps=submission.command_idempotency_request_digest,
        ) as digest:
            accepted = self.submit()
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertNotIn("run_defaults", digest.call_args.kwargs["payload"])
        self.assertNotIn("run_limits", digest.call_args.kwargs["payload"])
        self.control.available = False
        duplicate = self.submit()
        self.assertEqual(duplicate.status_code, 202, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        explicit = self.submit(
            run_defaults={**DEFAULTS, "computer_allowance": 16, "delegation_lifetime_seconds": 1800}
        )
        self.assertEqual(explicit.status_code, 422, explicit.text)
        _, event, limits = self.claimed_and_event()
        self.assertEqual(event.payload["schema_version"], 1)
        self.assertNotIn("run_limits", event.payload)
        self.assertEqual(
            limits.payload(), {"computer_allowance": 16, "delegation_lifetime_seconds": 1800}
        )

    def test_unsupported_filters_and_invalid_limits_reject_before_storage(self):
        invalid = [
            None,
            {},
            {**DEFAULTS, "response_operators": []},
            {**DEFAULTS, "response_operators": ["operator.example"]},
            {**DEFAULTS, "computer_allowance": True},
            {**DEFAULTS, "computer_allowance": 0},
            {**DEFAULTS, "computer_allowance": 17},
            {**DEFAULTS, "delegation_lifetime_seconds": 0},
            {**DEFAULTS, "delegation_lifetime_seconds": 3601},
        ]
        with (
            patch(
                "branespace.app.services.agent_sessions.lifecycle.submission.store_text_blocks_content"
            ) as content,
            patch(
                "branespace.app.services.agent_sessions.lifecycle.submission.SQLiteCommandIdempotencyRegistry"
            ) as idempotency,
        ):
            for value in invalid:
                with self.subTest(value=value):
                    rejected = self.submit(run_defaults=value)
                    self.assertEqual(rejected.status_code, 422, rejected.text)
            content.assert_not_called()
            idempotency.assert_not_called()
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)

    def test_canonical_limits_require_exact_event_and_valid_version(self):
        accepted = self.submit(run_defaults=DEFAULTS)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        claimed, event, _ = self.claimed_and_event()
        mutations = [
            None,
            replace(event, sequence=event.sequence + 1),
            replace(event, source="kernel.other"),
            replace(event, event_type="kernel.conversation.turn.completed"),
            replace(
                event, payload={**event.payload, "turn_id": "00000000-0000-4000-8000-000000000999"}
            ),
            replace(event, payload={**event.payload, "schema_version": 1}),
            replace(event, payload={**event.payload, "schema_version": 3}),
            replace(event, payload={**event.payload, "run_limits": {"computer_allowance": 1}}),
            replace(
                event,
                payload={
                    **event.payload,
                    "run_limits": {"computer_allowance": True, "delegation_lifetime_seconds": 900},
                },
            ),
            replace(
                event,
                payload={key: value for key, value in event.payload.items() if key != "run_limits"},
            ),
        ]
        for malformed in mutations:
            with self.subTest(event=malformed), self.assertRaises(AgentSessionTurnValidationError):
                run_limits_from_accepted_event(malformed, claimed=claimed)


class _Control:
    available = True

    def __init__(self):
        self.lifetimes = []

    def resolve_presenter_session_for_turn_submission(
        self, *, delegation_lifetime_seconds=1800, **_selection
    ):
        self.lifetimes.append(delegation_lifetime_seconds)
        return CURRENT_PRESENTER_SESSION_ID if self.available else None

    def challenge_id_for_turn(self, *, turn_id):
        return None
