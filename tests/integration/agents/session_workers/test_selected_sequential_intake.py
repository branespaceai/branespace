"""Native standard-Agent acceptance through the actual HTTP surface.

The R&D host explicitly admits the existing standard profile for this scenario.
Presenter readiness is synthetic; acceptance does not prove Agent execution.
"""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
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
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.substrate_inspection.work.queries import read_background_work
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    run_limits_from_accepted_event,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.surfaces.http.application.asgi import create_asgi_app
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
from tests.integration.substrate.artifacts.test_http_artifact_import import (
    ARTIFACT_IMPORT_CONTENT_TYPE,
    _envelope,
)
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

    def test_settlement_requires_private_conversation_admission_on_every_provider(self):
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionNotFound
        from branespace.app.services.agents.sessions.personal.sequential_completion import (
            sequential_turn_session,
        )

        self.arrange()
        accepted = self.submit(run_defaults=DEFAULTS)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        claimed = self.service.claim_next_turn(generation_id="00000000-0000-4000-8000-000000000151")
        self.assertIsNotNone(claimed)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            conversations_type = type(session.conversations)
            history = session.history.current()
        before = self.events()
        for readonly in (True, False):
            with (
                self.subTest(readonly=readonly),
                patch.object(
                    conversations_type, "get_private_session", return_value=None
                ) as lookup,
            ):
                with (
                    self.assertRaises(AgentSessionNotFound),
                    sequential_turn_session(
                        self.provider, claimed=claimed, expected_history=history, readonly=readonly
                    ),
                ):
                    self.fail("Settlement admitted a conversation without private ownership.")
                lookup.assert_called_once()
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

    def test_omitted_limits_capture_policy_and_explicit_empty_filters_stay_distinct(self):
        self.arrange()
        self.set_policy(3, 600)
        accepted = self.submit()
        self.assertEqual(accepted.status_code, 202, accepted.text)
        turn_id = accepted.json()["turn"]["turn_id"]
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            record = session.turns.get(turn_id)
            event = session.events.get_event(record.accepted_event_id)
            limits = run_limits_from_accepted_event(event, claimed=record)
        self.assertEqual(
            limits.payload(),
            {
                "computer_allowance": 3,
                "delegation_lifetime_seconds": 600,
            },
        )
        self.assertIsNone(limits.response_operators)
        self.assertEqual(event.payload["schema_version"], 2)
        before = self.events()
        changed = self.submit(
            run_defaults={
                "computer_allowance": 3,
                "delegation_lifetime_seconds": 600,
                "response_operators": [],
            }
        )
        self.assertEqual(changed.status_code, 422, changed.text)
        self.assertEqual(self.events(), before)

    def test_explicit_response_filter_order_is_canonical(self):
        self.arrange()
        operators = ["operator.first", "operator.second", "operator.first"]
        accepted = self.submit(run_defaults={**DEFAULTS, "response_operators": operators})
        self.assertEqual(accepted.status_code, 202, accepted.text)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            record = session.turns.get(accepted.json()["turn"]["turn_id"])
            event = session.events.get_event(record.accepted_event_id)
            limits = run_limits_from_accepted_event(event, claimed=record)
        self.assertEqual(event.payload["schema_version"], 3)
        self.assertEqual(limits.response_operators, tuple(operators))

    def test_failed_policy_and_presenter_checks_leave_no_acceptance_or_receipt(self):
        self.arrange()
        self.set_policy(1, 300)
        before = self.events()
        rejected = self.submit(run_defaults=DEFAULTS)
        self.assertEqual(rejected.status_code, 422, rejected.text)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.control.lifetimes, [])
        self.control.available = False
        rejected = self.submit()
        self.assertEqual(rejected.status_code, 503, rejected.text)
        self.assertEqual(self.events(), before)
        self.control.available = True
        accepted = self.submit()
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertFalse(accepted.json()["duplicate"])

    def test_failure_after_turn_write_rolls_back_and_explicit_retry_can_succeed(self):
        self.arrange()
        before = self.events()
        provider = self.provider

        class FailingFinalParticipant:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as session:
                    if readonly:
                        yield session
                    else:
                        with patch.object(
                            session.schedules,
                            "link_submission",
                            side_effect=ConversationStorageError("synthetic_private_native_detail"),
                        ):
                            yield session

        self.bind(FailingFinalParticipant())
        rejected = self.submit(run_defaults=DEFAULTS)
        self.assertEqual(rejected.status_code, 503, rejected.text)
        self.assertNotIn("synthetic_private", rejected.text)
        self.assertEqual(self.events(), before)
        self.bind(self.reopen())
        accepted = self.submit(run_defaults=DEFAULTS)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertFalse(accepted.json()["duplicate"])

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

    def test_contextual_acceptance_preserves_owned_attachment_and_confirmation(self):
        self.arrange()
        imported = self.client.post(
            "/api/v1/artifact-imports",
            content=_envelope("proof.txt", "text/plain", b"selected standard Agent input"),
            headers={
                **AUTHORIZATION,
                "Idempotency-Key": "import",
                "Content-Type": ARTIFACT_IMPORT_CONTENT_TYPE,
            },
        )
        self.assertEqual(imported.status_code, 201, imported.text)
        artifact = imported.json()["artifact"]
        attachment = {
            "position": 1,
            "artifact_id": artifact["artifact_id"],
            "artifact_version_id": artifact["version_id"],
            "content_object_id": artifact["content_object_id"],
            "display_name": artifact["display_name"],
            "media_type": artifact["media_type"],
            "size_bytes": artifact["content_size_bytes"],
        }
        before = self.events()
        rejected = self.submit(attachments=[attachment], attachment_egress_confirmed=False)
        self.assertEqual(rejected.status_code, 422, rejected.text)
        self.assertEqual(self.events(), before)
        accepted = self.submit(attachments=[attachment], attachment_egress_confirmed=True)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertEqual(
            accepted.json()["turn"]["execution_profile"],
            AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
        )
        before = self.events()
        work = read_background_work(self.home, storage_provider=self.reopen())
        self.assertEqual(work.total_count, 1)
        (item,) = work.items
        self.assertEqual(item.turn_id, accepted.json()["turn"]["turn_id"])
        self.assertEqual(item.owner_state, "queued")
        self.assertIsNone(item.job_id)
        self.assertEqual(self.events(), before)
        self.bind(self.reopen())
        replay = self.submit(attachments=[attachment], attachment_egress_confirmed=True)
        self.assertEqual(replay.status_code, 202, replay.text)
        self.assertTrue(replay.json()["duplicate"])
        self.assertEqual(
            replay.json()["turn"]["attachments"][0]["artifact_version_id"],
            attachment["artifact_version_id"],
        )

    def test_receipt_cannot_replay_a_different_turn_with_identical_content(self):
        self.arrange()
        first = self.submit()
        self.assertEqual(first.status_code, 202, first.text)
        first_id = first.json()["turn"]["turn_id"]
        self.service.cancel_turn(
            session_id=self.session_id,
            turn_id=first_id,
            command_origin="local.http",
            authority_scope="test:agent-sessions",
            idempotency_key="cancel-first",
        )
        self.headers["Idempotency-Key"] = "second"
        second = self.submit()
        self.assertEqual(second.status_code, 202, second.text)
        second_id = second.json()["turn"]["turn_id"]
        self.headers["Idempotency-Key"] = "submit"
        replay = self.submit()
        self.assertEqual(replay.status_code, 202, replay.text)
        self.assertEqual(replay.json()["turn"]["turn_id"], first_id)
        # Deliberate corruption of the native receipt pointer. Its canonical
        # acceptance trace still names the first turn; content matches both.
        with self.provider.session() as session, session.transaction():
            marker = "%s" if hasattr(self, "destination") else "?"
            changed = session._connection.execute(
                f"UPDATE command_idempotency SET invocation_id = {marker} "
                f"WHERE command_name = {marker} AND authority_scope = {marker} "
                f"AND idempotency_key = {marker}",
                (second_id, AGENT_SESSION_TURN_SUBMIT_COMMAND, "test:agent-sessions", "submit"),
            )
            self.assertEqual(changed.rowcount, 1)
        before = self.events()
        rejected = self.submit()
        self.assertEqual(rejected.status_code, 503, rejected.text)
        self.assertEqual(self.events(), before)

    def test_queue_snapshot_inspects_standard_turn_without_promoting_work(self):
        self.arrange()
        response = self.submit()
        self.assertEqual(response.status_code, 202, response.text)
        turn_id = response.json()["turn"]["turn_id"]
        for cancelled in (False, True):
            if cancelled:
                self.service.cancel_turn(
                    session_id=self.session_id,
                    turn_id=turn_id,
                    command_origin="local.http",
                    authority_scope="test:agent-sessions",
                    idempotency_key="cancel-for-queue-inspection",
                )
            self.bind(self.reopen())
            queue = PendingInputs(self.home, execution=self.service._execution)
            before = self.events()
            snapshot = queue.snapshot(self.session_id)
            self.assertEqual(snapshot["items"], [])
            self.assertIsNone(snapshot["steering_turn_id"])
            self.assertEqual(snapshot["control"]["paused"], cancelled)
            after = self.events()
            self.assertEqual(after[: len(before)], before)
            self.assertEqual(
                [event.event_type for event in after[len(before) :]],
                ["kernel.conversation_inputs.control.updated"] if cancelled else [],
            )
            self.assertEqual(queue.snapshot(self.session_id), snapshot)
            self.assertEqual(self.events(), after)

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

    def test_unowned_conversation_is_not_an_admission_target(self):
        self.arrange()
        # Canonical conversation metadata alone conveys no personal ownership.
        foreign, _ = create_conversation(
            provider=self.provider,
            clock=lambda: datetime.now(UTC),
            authority_scope="test:unowned",
            idempotency_key="unowned",
            actor_id="local.node.operator",
            origin="local.http",
        )
        before = self.events()
        rejected = self.client.post(
            f"{PATH}/{foreign.conversation_id}/turns",
            headers=self.headers,
            json=self.body,
        )
        self.assertEqual(rejected.status_code, 404, rejected.text)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.control.lifetimes, [])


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
