"""Two authenticated turns through actual Engine/model handlers on both engines.

This disposable R&D proof does not admit PostgreSQL as a startup provider.
"""

import json
import os
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.composition import (
    AppAgentRunCommand,
    compose_agent_run_metadata_endpoints,
)
from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
    AppAgentSessionEndpoint,
)
from branespace.app.services.agents.composition_presets import create_agent_run_composition_preset
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.agents.runs.core import grant_agent_run_model_authority
from branespace.app.services.agents.sequential_presets.storage import SequentialProfileStorage
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.context.selection import read_context_selection
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE as PROFILE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from branespace.kernel.domain.models.model_inference import MODEL_INFER_REQUEST_SCHEMA_ID
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.agent_runs.facts import validate_agent_run_facts
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.runs.invocation import test_external_conversation_history as plugins
from tests.integration.agents.sessions.http_session_fixtures import PATH, route_services
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture

AUTHORITY = "test:personal-native-worker"
TOKEN = "synthetic-personal-worker-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


class PersonalWorkerContract:
    activate = runtime_fixture.RuntimeStorageContract.activate

    def prepare(self):
        # Native Core stores metadata; personal text remains in the local object home.
        ensure_home(self.home)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.provider = replace(self.provider, expected_history=history)
        engine_root = Path(
            os.environ.get("BRANESPACE_TEST_ENGINE_ROOT", plugins.EXTERNAL_PLUGIN_SOURCE_ROOT)
        )
        self.assertTrue((engine_root / "agentic_engine" / "plugin.json").is_file())
        sources = self.home / "fixture-sources"
        self.call_log = self.home / "model-calls.jsonl"
        plugins._write_capturing_model_provider(sources, call_log=self.call_log)
        source = sources / "external_history_model" / "external_history_model_runtime.py"
        source.write_text(
            source.read_text()
            .replace(
                repr(MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID), repr(MODEL_INFER_REQUEST_SCHEMA_ID)
            )
            .replace("provider_class='cloud_api'", "provider_class='deterministic_test'")
            .replace("data_egress_class='external_provider'", "data_egress_class='none'")
        )
        self.roots = (plugins.CORE_PLUGIN_SOURCE_ROOT, sources, engine_root)
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        for plugin_id in (
            plugins.MODEL_PLUGIN_ID,
            "ai.branespace.context.compaction",
            plugins.EXTERNAL_AGENT_PLUGIN_ID,
        ):
            result = self.activate(plugin_id, self.roots)
            self.assertTrue(result.activated, result)
        self.preset = create_agent_run_composition_preset(
            home=self.home,
            storage_provider=self.provider,
            display_name="Native worker proof",
            agent_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
            agent_provider_plugin_id=plugins.EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=plugins.MODEL_PROVIDER_ID,
            model_provider_plugin_id=plugins.MODEL_PLUGIN_ID,
            model_id=plugins.MODEL_ID,
            command_origin="local.cli",
            actor_id="local.node.operator",
        ).preset
        runtime = self.load_runtime(self.provider)
        granted = grant_agent_run_model_authority(
            home=self.home,
            storage_provider=self.provider,
            runtime_snapshot=runtime,
            plugin_source_roots=self.roots,
            command_origin="local.http",
            actor_id="local.node.operator",
            agent_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
            expected_agent_provider_plugin_id=plugins.EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=plugins.MODEL_PROVIDER_ID,
            expected_model_provider_plugin_id=plugins.MODEL_PLUGIN_ID,
            model_id=plugins.MODEL_ID,
            execution_profile=PROFILE,
        )
        self.assertTrue(granted.conjunction_active, granted)
        self.assertEqual(
            {item.kind for item in granted.required_grants}, {"leaf_model", "conversation_history"}
        )

    def load_runtime(self, provider):
        return load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=self.roots,
            storage_provider=provider,
            expected_history=self.provider.expected_history,
        )

    def client(self, provider):
        provider = replace(provider, expected_history=self.provider.expected_history)
        service = AgentSessionService(
            app_home=self.home, plugin_source_roots=self.roots, storage_provider=provider
        )
        command = AppAgentRunCommand(
            app_home=self.home,
            plugin_source_roots=self.roots,
            runtime_loading_result=self.load_runtime(provider),
            storage_provider=provider,
        )
        worker = AgentSessionWorker(
            service=service,
            command=command,
            authority_scope=AUTHORITY,
            generation_id=new_worker_generation_id(),
            poll_seconds=0.01,
        )
        endpoint = AppAgentSessionEndpoint(service=service, worker=worker)
        services = replace(
            route_services(
                endpoint,
                verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token=TOKEN, authority_scope=AUTHORITY
                ),
            ),
            lifespan_startup_service=worker,
        )
        return TestClient(create_asgi_app(services=services))

    def authority_selection(self):
        return dict(
            agent_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
            expected_agent_provider_plugin_id=plugins.EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=plugins.MODEL_PROVIDER_ID,
            expected_model_provider_plugin_id=plugins.MODEL_PLUGIN_ID,
            model_id=plugins.MODEL_ID,
            execution_profile=PROFILE,
        )

    def authority_client(self, provider, *, runtime=None):
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            expected_history = storage.history.current()
        endpoints = compose_agent_run_metadata_endpoints(
            self.home,
            self.roots,
            self.load_runtime(provider) if runtime is None else runtime,
            storage_provider=provider,
            expected_history=expected_history,
            computer_process_gates=None,
            sequential_storage_context=SequentialProfileStorage(provider),
        )
        services = replace(
            route_services(
                None,
                verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token=TOKEN, authority_scope=AUTHORITY
                ),
            ),
            agent_run_model_authority_endpoint=endpoints["agent_run_model_authority_endpoint"],
        )
        return TestClient(create_asgi_app(services=services))

    def authority_events(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events()

    def test_profile_authority_http_grants_revoke_and_reopen(self):
        self.prepare()
        path = "/api/v1/agent-runs/model-authority"
        selection = self.authority_selection()
        with self.authority_client(self.provider) as client:
            before = self.authority_events()
            denied = client.put(path, json=selection)
            self.assertEqual(denied.status_code, 401, denied.text)
            self.assertEqual(self.authority_events(), before)
            inspected = client.get(path, headers=HEADERS, params=selection)
            self.assertEqual(inspected.status_code, 200, inspected.text)
            self.assertTrue(inspected.json()["conjunction_active"])
            revoked = client.request("DELETE", path, headers=HEADERS, json=selection)
            self.assertEqual(revoked.status_code, 200, revoked.text)
            self.assertEqual(
                {g["kind"]: g["state"] for g in revoked.json()["required_grants"]},
                {"leaf_model": "active", "conversation_history": "revoked"},
            )
        with self.authority_client(self.reopen()) as client:
            inspected = client.get(path, headers=HEADERS, params=selection)
            self.assertEqual(inspected.status_code, 200, inspected.text)
            self.assertFalse(inspected.json()["conjunction_active"])
            granted = client.put(path, headers=HEADERS, json=selection)
            self.assertEqual(granted.status_code, 200, granted.text)
            self.assertTrue(granted.json()["conjunction_active"])
            before = self.authority_events()
            repeated = client.put(path, headers=HEADERS, json=selection)
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertTrue(repeated.json()["already_granted"])
            self.assertEqual(self.authority_events(), before)
        self.assertFalse(self.call_log.exists())

    def assert_authority_unavailable(self, client):
        path = "/api/v1/agent-runs/model-authority"
        selection = self.authority_selection()
        before = self.authority_events()
        responses = (
            client.get(path, headers=HEADERS, params=selection),
            client.put(path, headers=HEADERS, json=selection),
            client.request("DELETE", path, headers=HEADERS, json=selection),
        )
        for response in responses:
            self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.authority_events(), before)
        self.assertFalse(self.call_log.exists())

    def test_profile_authority_rejects_provider_and_history_substitution(self):
        self.prepare()
        runtime = self.load_runtime(self.provider)
        publication = runtime._publication_metadata
        foreign_history_id = str(uuid4())
        foreign = replace(
            runtime,
            _publication_metadata=replace(
                publication,
                history=replace(
                    publication.history,
                    identity=replace(publication.history.identity, history_id=foreign_history_id),
                    history_id=foreign_history_id,
                ),
            ),
        )
        for changed, provider, snapshot in (
            ("provider", self.reopen(), runtime),
            ("history", self.provider, foreign),
        ):
            with (
                self.subTest(changed=changed),
                self.authority_client(provider, runtime=snapshot) as client,
            ):
                self.assert_authority_unavailable(client)

    def test_profile_authority_rejects_runtime_invalidated_after_composition(self):
        self.prepare()
        with self.authority_client(self.provider) as client:
            disable_plugin(
                home=self.home,
                plugin_id=plugins.MODEL_PLUGIN_ID,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            self.assert_authority_unavailable(client)

    def test_profile_authority_cannot_renew_derived_grants_with_a_new_runtime(self):
        from branespace.app.services.agents.runs.core import model_authority as owner

        self.prepare()
        path = "/api/v1/agent-runs/model-authority"
        selection = self.authority_selection()
        with self.authority_client(self.provider) as client:
            revoked = client.request("DELETE", path, headers=HEADERS, json=selection)
            self.assertEqual(revoked.status_code, 200, revoked.text)
        current = [self.load_runtime(self.provider)]
        derive = owner._derive_authority
        after_remount = []

        def derive_then_remount(**kwargs):
            result = derive(**kwargs)
            disable_plugin(
                home=self.home,
                plugin_id=plugins.MODEL_PLUGIN_ID,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            current[0] = self.load_runtime(self.provider)
            after_remount.append(self.authority_events())
            return result

        with (
            self.authority_client(self.provider, runtime=current[0]) as client,
            patch.object(
                owner, "current_runtime_loading_result", side_effect=lambda source: current[0]
            ),
            patch.object(owner, "_derive_authority", side_effect=derive_then_remount),
        ):
            response = client.put(path, headers=HEADERS, json=selection)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(len(after_remount), 1)
        self.assertEqual(self.authority_events(), after_remount[0])
        self.assertFalse(self.call_log.exists())

    def test_profile_authority_http_preserves_unknown_committed_outcome(self):
        self.prepare()
        path = "/api/v1/agent-runs/model-authority"
        selection = self.authority_selection()
        with self.authority_client(self.provider) as client:
            revoked = client.request("DELETE", path, headers=HEADERS, json=selection)
            self.assertEqual(revoked.status_code, 200, revoked.text)
        selected = self.provider

        class LostAcknowledgement:
            def runtime_catalog_facts(self, **kwargs):
                return selected.runtime_catalog_facts(**kwargs)

            def preparation_reader(self):
                return selected.preparation_reader()

            def runtime_session(self, *, readonly=False):
                return self.session(readonly=readonly)

            @contextmanager
            def session(self, *, readonly=False, wait_for_locks=True):
                with selected.session(readonly=readonly, wait_for_locks=wait_for_locks) as session:
                    yield session
                if not readonly:
                    raise ConversationStorageError("synthetic profile acknowledgement failure")

        with self.authority_client(LostAcknowledgement()) as client:
            granted = client.put(path, headers=HEADERS, json=selection)
            self.assertEqual(granted.status_code, 503, granted.text)
            self.assertIn("outcome is unknown", granted.json()["detail"])
            self.assertNotIn("synthetic", granted.text)
        with self.authority_client(self.reopen()) as client:
            inspected = client.get(path, headers=HEADERS, params=selection)
            self.assertEqual(inspected.status_code, 200, inspected.text)
            self.assertTrue(inspected.json()["conjunction_active"])
        self.assertFalse(self.call_log.exists())

    def submit(self, client, session_id, *, key, text):
        response = client.post(
            f"{PATH}/{session_id}/turns",
            headers={**HEADERS, "Idempotency-Key": key},
            json={
                "preset_id": self.preset.preset_id,
                "preset_revision": self.preset.revision,
                "goal": [{"type": "text", "text": text}],
            },
        )
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["turn"]["turn_id"]

    def wait_for_completed(self, client, session_id, turn_id):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            response = client.get(f"{PATH}/{session_id}", headers=HEADERS)
            self.assertEqual(response.status_code, 200, response.text)
            turn = next(item for item in response.json()["turns"] if item["turn_id"] == turn_id)
            if turn["state"] == "completed":
                self.assertEqual(turn["output_text_blocks"], ["captured history"])
                return turn
            self.assertIn(turn["state"], {"queued", "running"}, turn)
            time.sleep(0.02)
        self.fail(f"worker did not complete turn: {turn}")

    def test_authenticated_worker_reopens_two_turn_history_in_selected_storage(self):
        self.prepare()
        with self.client(self.provider) as client:
            rejected = client.post(PATH, headers={"Idempotency-Key": "unauthenticated"}, json={})
            self.assertEqual(rejected.status_code, 401)
            created = client.post(PATH, headers={**HEADERS, "Idempotency-Key": "create"}, json={})
            self.assertEqual(created.status_code, 201, created.text)
            session_id = created.json()["session"]["session_id"]
            first_id = self.submit(client, session_id, key="first", text="First question")
            first = self.wait_for_completed(client, session_id, first_id)

        # Reconstruct storage, service, runtime handlers and worker before using history.
        with self.client(self.reopen()) as client:
            reloaded = client.get(f"{PATH}/{session_id}", headers=HEADERS)
            self.assertEqual(reloaded.status_code, 200, reloaded.text)
            self.assertEqual(reloaded.json()["turns"][0]["turn_id"], first_id)
            second_id = self.submit(client, session_id, key="second", text="Second question")
            second = self.wait_for_completed(client, session_id, second_id)
            duplicate_id = self.submit(client, session_id, key="second", text="Second question")
            self.assertEqual(duplicate_id, second_id)

        calls = [json.loads(line) for line in self.call_log.read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        plugins._assert_blocks_appear_once_in_order(
            self,
            input_blocks=calls[1]["input"],
            required_blocks=(
                {"type": "text", "text": "First question"},
                {"type": "text", "text": "captured history"},
                {"type": "text", "text": "Second question"},
            ),
        )
        self.assertNotIn("Second question", repr(calls[0]))
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events()
            contexts = [
                event
                for event in events
                if event.event_type == AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE
            ]
            self.assertEqual(len(contexts), 2)
            selections = [read_context_selection(session.events, event) for event in contexts]
            self.assertEqual(selections[0]["selected_turns"], [])
            self.assertEqual(len(selections[1]["selected_turns"]), 1)
            self.assertEqual(selections[1]["selected_turns"][0]["turn_id"], first_id)
            self.assertEqual(selections[1]["turn_id"], second_id)
            for event_type in (
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            ):
                self.assertEqual(sum(event.event_type == event_type for event in events), 2)
            for message_id, expected_count in (
                (first["submitted_message_id"], 2),
                (first["output_message_id"], 1),
                (second["submitted_message_id"], 1),
                (second["output_message_id"], 0),
            ):
                relations = tuple(
                    relation
                    for relation in session.relations.list_relations_for_brane(message_id)
                    if relation.relation_type
                    == CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE
                )
                self.assertEqual(len(relations), expected_count)
            for turn in (first, second):
                facts = validate_agent_run_facts(
                    runtime=session.runtime,
                    events=session.events,
                    relations=session.relations,
                    job_id=turn["job_id"],
                )
                self.assertEqual(facts.validation_state, "completed", facts)
                self.assertEqual(facts.agent_run_invocation_id, turn["agent_run_invocation_id"])
                for kind in ("job", "run", "move"):
                    self.assertEqual(getattr(facts, kind).id, turn[f"{kind}_id"])
                    self.assertEqual(getattr(facts, kind).state, "completed")
                receipt = session.idempotency.get(
                    scope=CommandIdempotencyScope(
                        command_name=AGENT_RUN_INVOKE_COMMAND,
                        command_origin="local.http",
                        authority_scope=AUTHORITY,
                        capability_name=AGENT_RUN_CAPABILITY_NAME,
                        requested_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
                    ),
                    idempotency_key=f"agent-session-turn-{turn['turn_id']}",
                )
                self.assertEqual(receipt.state, "completed")
                self.assertEqual(receipt.invocation_id, facts.agent_run_invocation_id)
                self.assertEqual(receipt.trace_event_id, facts.outer_trace_event.id)


class SQLitePersonalWorkerTests(PersonalWorkerContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLPersonalWorkerTests(PersonalWorkerContract, unittest.TestCase):
    reopen = native.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(self.drop_disposable_namespace)

    def drop_disposable_namespace(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        self.assertTrue(self.destination.namespace.startswith("rd_conversation_"))
        with open_connection(self.destination) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.destination.namespace))
            )
