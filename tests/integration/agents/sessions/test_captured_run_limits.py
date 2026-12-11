from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.server.features.agents.response_construction_selection import (
    AppResponseConstructionSelectionEndpoint,
)
from branespace.app.server.features.governance.computer_delegation_policy import (
    AppComputerDelegationPolicyEndpoint,
)
from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionConflict
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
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
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    PATH,
    route_services,
)
from tests.integration.agents.sessions.test_http_sequential_presenter_preflight import (
    CURRENT_PRESENTER_SESSION_ID,
    REQUEST_PRESENTER_SESSION_ID,
    SHELL_ORIGIN,
)
from tests.support.agents.runs.session_service import (
    CORE_PLUGIN_SOURCE_ROOT,
    TEST_COMPUTER_SELECTION_ID,
    configured_service,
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
        self.addCleanup(self.service.close)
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
            computer_delegation_policy_endpoint=AppComputerDelegationPolicyEndpoint(
                storage_provider=self.service._execution.provider
            ),
            response_construction_selection_endpoint=AppResponseConstructionSelectionEndpoint(
                storage_provider=SQLiteConversationStorageProvider(
                    database_path(self.service.app_home)
                )
            ),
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

    def set_policy(self, allowance, lifetime):
        path = "/api/v1/computer-delegation-policy"
        current = self.client.get(path, headers=AUTHORIZATION)
        self.assertEqual(current.status_code, 200, current.text)
        changed = self.client.put(
            path,
            headers=AUTHORIZATION,
            json={
                "expected_revision": current.json()["revision"],
                "policy": {
                    "maximum_computer_allowance": allowance,
                    "maximum_delegation_lifetime_seconds": lifetime,
                },
            },
        )
        self.assertEqual(changed.status_code, 200, changed.text)

    def claimed_and_event(self):
        claimed = self.service.claim_next_turn(generation_id="00000000-0000-4000-8000-000000000151")
        self.assertIsNotNone(claimed)
        with closing(connect_readonly_database(database_path(self.service.app_home))) as connection:
            event = SQLiteEventStore(connection).get_event(claimed.accepted_event_id)
            limits = read_sequential_conversation_run_limits(connection, claimed=claimed)
        return claimed, event, limits

    def test_captured_acceptance_survives_changed_policy_and_exact_retry(self):
        path = "/api/v1/computer-delegation-policy"
        initial = self.client.get(path, headers=AUTHORIZATION)
        self.assertEqual(initial.status_code, 200, initial.text)
        saved = self.client.put(
            path,
            headers=AUTHORIZATION,
            json={
                "expected_revision": initial.json()["revision"],
                "policy": {
                    "maximum_computer_allowance": 42,
                    "maximum_delegation_lifetime_seconds": 7200,
                },
            },
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    self.services,
                    computer_delegation_policy_endpoint=AppComputerDelegationPolicyEndpoint(
                        storage_provider=self.service._execution.provider
                    ),
                )
            )
        )
        self.addCleanup(self.client.close)
        reloaded = self.client.get(path, headers=AUTHORIZATION)
        self.assertEqual(reloaded.status_code, 200, reloaded.text)
        self.assertEqual(reloaded.json(), saved.json())
        policy = reloaded.json()["policy"]
        captured = {
            "computer_allowance": policy["maximum_computer_allowance"],
            "delegation_lifetime_seconds": policy["maximum_delegation_lifetime_seconds"],
            "response_operators": None,
        }
        accepted = self.submit(run_defaults=captured)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertEqual(self.control.lifetimes, [7200])
        replaced = self.client.put(
            path,
            headers=AUTHORIZATION,
            json={
                "expected_revision": reloaded.json()["revision"],
                "policy": {
                    "maximum_computer_allowance": 1,
                    "maximum_delegation_lifetime_seconds": 3600,
                },
            },
        )
        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.control.available = False
        duplicate = self.submit(run_defaults=captured)
        self.assertEqual(duplicate.status_code, 202, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(self.control.lifetimes, [7200])
        changed = self.submit(run_defaults={**DEFAULTS, "computer_allowance": 3})
        self.assertEqual(changed.status_code, 422, changed.text)
        self.assertIn("idempotency key was already used", changed.text)
        claimed, event, limits = self.claimed_and_event()
        self.assertEqual(event.payload["schema_version"], 2)
        self.assertEqual(dict(event.payload["run_limits"]), limits.payload())
        self.assertEqual(limits.computer_allowance, 42)
        self.assertEqual(limits.delegation_lifetime_seconds, 7200)
        self.assertNotIn("run_defaults", event.payload)
        self.assertNotIn("response_operators", event.payload)
        self.assertIsNone(limits.response_operators)
        self.assert_real_runner_capture(claimed, limits)

    def test_explicit_empty_filters_are_captured_and_distinct_from_disabled(self):
        self.assert_selected_capture([])

    def test_filter_order_and_repeated_stages_are_captured_exactly(self):
        self.assert_selected_capture(["operator.first", "operator.second", "operator.first"])

    def assert_selected_capture(self, operators):
        from branespace.app.services.agents.sessions.lifecycle import submission

        defaults = {**DEFAULTS, "response_operators": operators}
        with patch.object(
            submission,
            "command_idempotency_request_digest",
            wraps=submission.command_idempotency_request_digest,
        ) as digest:
            accepted = self.submit(run_defaults=defaults)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertEqual(digest.call_args.kwargs["payload"]["run_defaults"], defaults)
        path = "/api/v1/response-construction-selection"
        current = self.client.get(path, headers=AUTHORIZATION)
        replaced = self.client.put(
            path,
            headers=AUTHORIZATION,
            json={
                "expected_revision": current.json()["revision"],
                "operator_provider_ids": ["operator.changed"],
            },
        )
        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.control.available = False
        duplicate = self.submit(run_defaults=defaults)
        self.assertEqual(duplicate.status_code, 202, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(self.control.lifetimes, [900])
        changed = self.submit(run_defaults=DEFAULTS)
        self.assertEqual(changed.status_code, 422, changed.text)
        self.assertIn("idempotency key was already used", changed.text)
        claimed, event, limits = self.claimed_and_event()
        self.assertEqual(event.payload["schema_version"], 3)
        self.assertEqual(tuple(event.payload["response_operators"]), tuple(operators))
        self.assertEqual(limits.response_operators, tuple(operators))
        self.assertEqual(limits.request_defaults(), defaults)
        self.assertEqual(dict(event.payload["run_limits"]), limits.payload())
        self.assertNotIn("response_operators", limits.payload())
        self.assertNotIn("run_defaults", event.payload)
        self.assertEqual(run_limits_from_accepted_event(event, claimed=claimed), limits)
        changed_operators = [*operators, "operator.different"]
        changed = self.submit(run_defaults={**defaults, "response_operators": changed_operators})
        self.assertEqual(changed.status_code, 422, changed.text)
        self.assertIn("idempotency key was already used", changed.text)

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
            runtime_snapshot=load_plugin_runtime_providers(
                home=self.service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                storage_provider=self.service._execution.provider,
            ),
            computer_resources=SimpleNamespace(
                resolve_current_resource_reference_for_selection=lambda **_: (
                    "40000000-0000-4000-8000-000000000002"
                ),
                inspect_ready_selection=lambda **_: (
                    TEST_COMPUTER_SELECTION_ID,
                    SimpleNamespace(platform_family="macos"),
                    None,
                ),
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
            self.assertEqual(
                presenter.call_args.kwargs["minimum_remaining_seconds"],
                300 + limits.delegation_lifetime_seconds,
            )
            with (
                self.service._execution.provider.session() as session,
                session.transaction() as scope,
            ):
                runner._revalidate_turn(
                    session,
                    scope=scope,
                    claimed=claimed,
                    prepare_request=request,
                    conversation_history=history,
                    workspace=workspace,
                )
                with self.assertRaisesRegex(
                    RuntimeError, "durable conversation turn selection changed"
                ):
                    runner._revalidate_turn(
                        session,
                        scope=scope,
                        claimed=claimed,
                        prepare_request=SequentialRunPrepareRequest(
                            {**request.payload, "computer_allowance": 1}
                        ),
                        conversation_history=history,
                        workspace=workspace,
                    )

    def test_omitted_envelope_captures_policy_without_changing_request_digest(self):
        from branespace.app.services.agents.sessions.lifecycle import submission

        self.set_policy(3, 600)
        with patch.object(
            submission,
            "command_idempotency_request_digest",
            wraps=submission.command_idempotency_request_digest,
        ) as digest:
            accepted = self.submit()
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertNotIn("run_defaults", digest.call_args.kwargs["payload"])
        self.assertNotIn("run_limits", digest.call_args.kwargs["payload"])
        self.assertEqual(self.control.lifetimes, [600])
        self.set_policy(1, 300)
        self.control.available = False
        duplicate = self.submit()
        self.assertEqual(duplicate.status_code, 202, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        explicit = self.submit(
            run_defaults={**DEFAULTS, "computer_allowance": 16, "delegation_lifetime_seconds": 1800}
        )
        self.assertEqual(explicit.status_code, 422, explicit.text)
        claimed, event, limits = self.claimed_and_event()
        self.assertEqual(event.payload["schema_version"], 2)
        self.assertEqual(dict(event.payload["run_limits"]), limits.payload())
        self.assertIsNone(limits.response_operators)
        self.assertEqual(
            limits.payload(), {"computer_allowance": 3, "delegation_lifetime_seconds": 600}
        )

        # Historical omission still has its original meaning, independently of
        # both the present policy and the newly captured envelope.
        legacy_payload = dict(event.payload)
        legacy_payload.pop("run_limits")
        legacy_payload["schema_version"] = 1
        historical = run_limits_from_accepted_event(
            replace(event, payload=legacy_payload), claimed=claimed
        )
        self.assertEqual(
            historical.payload(),
            {
                "computer_allowance": 16,
                "delegation_lifetime_seconds": 1800,
            },
        )

    def test_explicit_envelope_above_current_policy_is_rejected_before_acceptance(self):
        self.set_policy(3, 600)
        for allowance, lifetime in ((4, 600), (3, 601)):
            with self.subTest(allowance=allowance, lifetime=lifetime):
                rejected = self.submit(
                    run_defaults={
                        "computer_allowance": allowance,
                        "delegation_lifetime_seconds": lifetime,
                        "response_operators": None,
                    }
                )
                self.assertEqual(rejected.status_code, 422, rejected.text)
                self.assertIn("policy", rejected.text.lower())
        self.assertEqual(self.control.lifetimes, [])
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)

    def test_invalid_filters_and_limits_reject_before_storage(self):
        invalid = [
            None,
            {},
            {**DEFAULTS, "response_operators": "operator.example"},
            {**DEFAULTS, "response_operators": ["invalid operator"]},
            {**DEFAULTS, "response_operators": [""]},
            {**DEFAULTS, "response_operators": ["x" * 256]},
            {**DEFAULTS, "response_operators": ["operator.example"] * 33},
            {**DEFAULTS, "response_operators": [True]},
            {**DEFAULTS, "computer_allowance": True},
            {**DEFAULTS, "computer_allowance": 0},
            {**DEFAULTS, "computer_allowance": 2**53},
            {**DEFAULTS, "delegation_lifetime_seconds": 0},
            {**DEFAULTS, "delegation_lifetime_seconds": 2**53},
        ]
        with (
            patch(
                "branespace.app.services.agents.sessions.lifecycle.submission.prepare_text_blocks_content"
            ) as content,
            patch.object(type(self.service._execution.provider), "session") as storage_session,
        ):
            for value in invalid:
                with self.subTest(value=value):
                    rejected = self.submit(run_defaults=value)
                    self.assertEqual(rejected.status_code, 422, rejected.text)
            content.assert_not_called()
            storage_session.assert_not_called()
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)

    def test_selected_filters_require_trusted_web_before_content_storage(self):
        with patch(
            "branespace.app.services.agents.sessions.lifecycle.submission.prepare_text_blocks_content"
        ) as content:
            for operators in ([], ["operator.first"]):
                with (
                    self.subTest(operators=operators),
                    self.assertRaisesRegex(AgentSessionConflict, "require a trusted Web presenter"),
                ):
                    self.service.submit_turn(
                        session_id=self.session_id,
                        preset_id=self.body["preset_id"],
                        preset_revision=self.body["preset_revision"],
                        sequential_preset_id=self.body["sequential_preset_id"],
                        sequential_preset_revision=self.body["sequential_preset_revision"],
                        run_defaults={**DEFAULTS, "response_operators": operators},
                        model_id=None,
                        text_blocks=("Hello.",),
                        command_origin="local.cli",
                        authority_scope="app_home:disposable",
                        idempotency_key="selected-cli",
                    )
            content.assert_not_called()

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
            replace(event, payload={**event.payload, "schema_version": True}),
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

    def test_selected_filter_acceptance_has_a_closed_canonical_shape(self):
        accepted = self.submit(run_defaults={**DEFAULTS, "response_operators": []})
        self.assertEqual(accepted.status_code, 202, accepted.text)
        claimed, event, _ = self.claimed_and_event()
        mutations = [
            {**event.payload, "schema_version": True},
            {**event.payload, "schema_version": 1},
            {**event.payload, "schema_version": 2},
            {**event.payload, "schema_version": 4},
            {**event.payload, "extra": True},
            {**event.payload, "response_operators": None},
            {**event.payload, "response_operators": "operator.first"},
            {**event.payload, "response_operators": ["bad operator"]},
            {**event.payload, "response_operators": ["operator.first"] * 33},
            {key: value for key, value in event.payload.items() if key != "response_operators"},
            {key: value for key, value in event.payload.items() if key != "run_limits"},
            {
                **event.payload,
                "run_limits": {**event.payload["run_limits"], "response_operators": []},
            },
            {
                **{key: value for key, value in event.payload.items() if key != "run_limits"},
                "schema_version": 1,
            },
        ]
        for payload in mutations:
            with self.subTest(payload=payload), self.assertRaises(AgentSessionTurnValidationError):
                run_limits_from_accepted_event(replace(event, payload=payload), claimed=claimed)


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
