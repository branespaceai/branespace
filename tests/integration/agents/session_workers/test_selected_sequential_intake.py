"""Native standard-Agent acceptance through the actual HTTP surface.

The R&D host explicitly admits the existing standard profile for this scenario.
Presenter readiness is synthetic; acceptance does not prove Agent execution.
"""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.server.features.artifacts.composition import AppArtifactImportEndpoint
from branespace.app.server.features.governance.computer_delegation_policy import (
    AppComputerDelegationPolicyEndpoint,
)
from branespace.app.services.agents.composition_presets import create_agent_run_composition_preset
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    run_limits_from_accepted_event,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.artifacts.routes import ARTIFACT_IMPORT_CONTENT_TYPE
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    PATH,
    route_services,
)
from tests.integration.agents.sessions.test_captured_run_limits import DEFAULTS, _Control
from tests.integration.agents.sessions.test_http_sequential_presenter_preflight import (
    REQUEST_PRESENTER_SESSION_ID,
    SHELL_ORIGIN,
)
from tests.integration.substrate.artifacts.test_http_artifact_import import _envelope
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.runs.session_service import (
    CORE_PLUGIN_SOURCE_ROOT,
    TEST_COMPUTER_SELECTION_ID,
)


class SelectedSequentialIntakeContract:
    def arrange(self):
        ensure_home(self.home)
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.preset = create_agent_run_composition_preset(
            home=self.home,
            storage_provider=self.provider,
            display_name="Companion",
            agent_provider_id="ai.example.agent.default",
            agent_provider_plugin_id="ai.example.agent",
            model_provider_id="ai.example.model.default",
            model_provider_plugin_id="ai.example.model",
            model_id="example-model",
            command_origin="local.cli",
        ).preset
        self.sequential = create_sequential_agent_run_composition_preset_v5(
            home=self.home,
            storage_provider=self.provider,
            display_name="Standard Agent",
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
        self.bind(self.provider)
        created = self.client.post(
            PATH, headers={**AUTHORIZATION, "Idempotency-Key": "create"}, json={}
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.session_id = created.json()["session"]["session_id"]
        self.url = f"{PATH}/{self.session_id}/turns"
        self.body = {
            "preset_id": self.preset.preset_id,
            "preset_revision": self.preset.revision,
            "sequential_preset_id": self.sequential.preset_id,
            "sequential_preset_revision": self.sequential.revision,
            "model_id": None,
            "goal": [{"type": "text", "text": "Hello."}],
        }
        self.headers = {
            **AUTHORIZATION,
            "Idempotency-Key": "submit",
            "Origin": SHELL_ORIGIN,
            "Branespace-Presenter-Session-Id": REQUEST_PRESENTER_SESSION_ID,
        }

    def bind(self, provider):
        self.service = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            storage_provider=provider,
            execution_storage=PersonalExecutionStorage(provider, _legacy_allowed=True),
        )
        endpoint = AppAgentSessionEndpoint(
            service=self.service, worker=None, sequential_control=self.control
        )
        services = replace(
            route_services(endpoint),
            artifact_import_endpoint=AppArtifactImportEndpoint(
                app_home=self.home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                storage_provider=provider,
            ),
            computer_delegation_policy_endpoint=AppComputerDelegationPolicyEndpoint(
                storage_provider=provider
            ),
        )
        self.client = TestClient(create_asgi_app(services=services))
        self.addCleanup(self.client.close)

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

    def events(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events()

    def test_invalid_skill_refuses_before_acceptance_with_no_private_text(self):
        self.arrange()
        before = self.events()
        rejected = self.submit(goal=[{"type": "text", "text": "Use $private-reference"}])
        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(rejected.json(), {"detail": "skill_reference_invalid"})
        self.assertEqual(self.events(), before)

    def test_acceptance_and_replay_preserve_captured_limits_after_reopen(self):
        self.arrange()
        self.set_policy(4, 900)
        accepted = self.submit(run_defaults=DEFAULTS)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        turn_id = accepted.json()["turn"]["turn_id"]
        self.assertEqual(accepted.json()["turn"]["state"], "queued")
        self.set_policy(1, 300)
        self.control.available = False
        self.bind(self.reopen())
        before = self.events()
        repeated = self.submit(run_defaults=DEFAULTS)
        self.assertEqual(repeated.status_code, 202, repeated.text)
        self.assertTrue(repeated.json()["duplicate"])
        self.assertEqual(repeated.json()["turn"]["turn_id"], turn_id)
        self.assertEqual(self.control.lifetimes, [900])
        self.assertEqual(self.events(), before)
        claimed = self.service.claim_next_turn(generation_id="00000000-0000-4000-8000-000000000151")
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.turn_id, turn_id)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            event = session.events.get_event(claimed.accepted_event_id)
        self.assertEqual(
            run_limits_from_accepted_event(event, claimed=claimed).payload(),
            {
                "computer_allowance": 4,
                "delegation_lifetime_seconds": 900,
            },
        )

    def test_concurrent_exact_submissions_accept_and_claim_only_once(self):
        self.arrange()
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = tuple(pool.map(lambda _: self.submit(run_defaults=DEFAULTS), range(2)))
        self.assertEqual([response.status_code for response in responses], [202, 202])
        results = [response.json() for response in responses]
        self.assertEqual(sorted(result["duplicate"] for result in results), [False, True])
        self.assertEqual(len({result["turn"]["turn_id"] for result in results}), 1)
        generation = "00000000-0000-4000-8000-000000000151"
        claimed = self.service.claim_next_turn(generation_id=generation)
        self.assertIsNotNone(claimed)
        self.assertIsNone(self.service.claim_next_turn(generation_id=generation))

    def test_queued_contextual_intent_reopens_relationally_before_http_acceptance(self):
        self.arrange()
        self.set_policy(4, 900)
        imported = self.client.post(
            "/api/v1/artifact-imports",
            content=_envelope("queued.txt", "text/plain", b"queued Agent input"),
            headers={
                **AUTHORIZATION,
                "Idempotency-Key": "queue-import",
                "Content-Type": ARTIFACT_IMPORT_CONTENT_TYPE,
            },
        )
        self.assertEqual(imported.status_code, 201, imported.text)
        artifact = imported.json()["artifact"]
        attachment = dict(
            position=1,
            artifact_id=artifact["artifact_id"],
            artifact_version_id=artifact["version_id"],
            content_object_id=artifact["content_object_id"],
            display_name=artifact["display_name"],
            media_type=artifact["media_type"],
            size_bytes=artifact["content_size_bytes"],
        )
        command = dict(
            family="ordinary",
            submission=self.body
            | dict(
                run_defaults=DEFAULTS, attachments=[attachment], attachment_egress_confirmed=True
            ),
        )
        queue = PendingInputs(self.home, execution=self.service._execution)
        item = queue.enqueue(
            session_id=self.session_id, input_id=str(uuid4()), mode="queue", command=command
        )
        self.bind(self.reopen())
        reopened = PendingInputs(self.home, execution=self.service._execution)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            content_type = type(session.structured_content)
        with patch.object(content_type, "read", side_effect=AssertionError("command JSON read")):
            recovered = reopened.command(item)
        self.assertEqual(recovered, command)
        accepted = self.client.post(self.url, headers=self.headers, json=recovered["submission"])
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertEqual(
            accepted.json()["turn"]["attachments"][0]["artifact_version_id"],
            attachment["artifact_version_id"],
        )
        claimed = self.service.claim_next_turn(generation_id="00000000-0000-4000-8000-000000000151")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            event = session.events.get_event(claimed.accepted_event_id)
        self.assertEqual(
            run_limits_from_accepted_event(event, claimed=claimed).request_defaults(), DEFAULTS
        )


class SQLiteSelectedSequentialIntakeTests(SelectedSequentialIntakeContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedSequentialIntakeTests(SelectedSequentialIntakeContract, unittest.TestCase):
    setUp = native.PostgreSQLConversationStorageTests.setUp
    reopen = native.PostgreSQLConversationStorageTests.reopen
