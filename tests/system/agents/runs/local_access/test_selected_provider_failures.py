"""Provider diagnostics through composed HTTP sessions on either native store."""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.endpoints import (
    compose_session_endpoints,
)
from branespace.app.services.agents.runs.sequential.callbacks.model import facts as model_facts
from branespace.app.services.agents.runs.sequential.inspection.vocabulary import (
    SEQUENTIAL_INSPECTION_VOCABULARY,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from branespace.kernel.domain.models.model_invocations import MODEL_INVOCATION_FAILED_EVENT_TYPE
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.sequential.selected_runtime import (
    SHELL_ORIGIN,
    SelectedStandardAgentFixture,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService


class SelectedProviderFailureContract(SelectedStandardAgentFixture):
    def fail_model(self, *, after_computer=False):
        original = model_facts._invoke_typed_model_inference_provider
        calls = 0

        def rejected(prepared, **_kwargs):
            nonlocal calls
            calls += 1
            if after_computer and calls == 1:
                return original(prepared, **_kwargs)
            preparation = prepared.preparation
            return CapabilityProviderInvocationResult(
                app_home=preparation.app_home,
                command_name=preparation.command_name,
                command_origin=preparation.command_origin,
                command_allowed=preparation.command_allowed,
                command_reason=preparation.command_reason,
                caller_plugin_id=preparation.caller_plugin_id,
                capability_name=preparation.capability_name,
                requested_provider_id=preparation.requested_provider_id,
                invocation_state="provider_failed",
                invocation_reason="PRIVATE-PROVIDER-FAILURE-CANARY",
                preparation=preparation,
                request_envelope=prepared.request_envelope,
                response_envelope=None,
                provider_error_type="PRIVATE-PROVIDER-FAILURE-CANARY",
                provider_error_reason="authentication_failed",
                response_error=None,
            )

        with patch.object(model_facts, "_invoke_typed_model_inference_provider", rejected):
            result, _, _ = self.execute_standard(
                computer_decision=SequentialRunApprovalDecisionValue.APPROVE
                if after_computer
                else None
            )
        self.assertEqual(result.state, "failed", result)
        self.assertEqual(result.reason_code, "model_inference_failed", result)
        self.record_failed_turn(result)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            terminal = storage.events.list_events_by_type(
                event_types=(MODEL_INVOCATION_FAILED_EVENT_TYPE,), limit=2
            )
            self.assertEqual(len(terminal), 1)
            self.terminal = terminal[0]
            self.assertNotIn(
                "PRIVATE-PROVIDER-FAILURE-CANARY",
                repr([event.payload for event in storage.events.list_events()]),
            )
            expected = terminal[0].payload["provider_error_reason"]
            self.assertIsInstance(expected, str)
            rows = storage.sequential_diagnostics.read_failed_model_tail(
                job_id=result.job_id, vocabulary=SEQUENTIAL_INSPECTION_VOCABULARY
            )
            self.assertIsNotNone(rows)
            self.assertEqual(rows.page, ())
            self.assertTrue(rows.outer_shape_valid)
            self.assertEqual(rows.tail.move.sequence, rows.observed_total)
            self.rows = rows
            self.query_type = type(storage.sequential_diagnostics)
        return expected

    def diagnostic(self, client):
        response = client.get(
            f"/api/v1/agent-sessions/{self.claimed.conversation_id}/turns/{self.claimed.turn_id}",
            headers={"Authorization": "Bearer fixture"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], "failed")
        return response.json()["provider_failure_code"]

    def session_client(self):
        _, _, endpoints, close = compose_session_endpoints(
            app_home=self.home,
            source_roots=self.roots,
            storage_provider=self.reopen(),
            mounted_runtime=self.mounted,
            database_is_current=False,
            service=self.service,
            command=None,
            sequential_runner=self.runner,
            agent_run_endpoints={"function_tool_web_endpoint": None, "remote_tool_endpoint": None},
            activity_hub=None,
            authority_scope=self.authority,
            lifecycle_admission=None,
            presenter_registry=self.registry,
            shell_origin=SHELL_ORIGIN,
        )
        self.stack.callback(close)
        self.endpoint = endpoints["agent_session_endpoint"]
        return self.stack.enter_context(
            TestClient(
                create_asgi_app(
                    services=HttpServices(
                        status_service=StaticStatusService(KernelStatus(checks=())),
                        local_http_command_authority_verifier=FakeAuthorityVerifier(
                            authority_scope=self.authority
                        ),
                        agent_session_endpoint=self.endpoint,
                    )
                )
            )
        )

    def test_failed_provider_is_reported_after_endpoint_reconstruction(self):
        expected = self.fail_model()
        route = f"/api/v1/agent-sessions/{self.claimed.conversation_id}"
        headers = {"Authorization": "Bearer fixture"}
        for _ in range(2):
            client = self.session_client()
            self.assertEqual(client.get(route).status_code, 401)
            for suffix in ("", f"/turns/{self.claimed.turn_id}"):
                response = client.get(route + suffix, headers=headers)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("PRIVATE-PROVIDER-FAILURE-CANARY", response.text)
                value = response.json()
                turn = value["turns"][0] if not suffix else value
                self.assertEqual(turn["provider_failure_code"], expected)

    def test_failed_tail_preserves_completed_computer_prefix(self):
        expected = self.fail_model(after_computer=True)
        self.assertEqual((self.workspace.work / "approval-effect.txt").read_text(), "executed")
        # The configured Engine first recalls Memory, then models, executes the
        # approved computer operation and reaches the final failed model Move.
        self.assertEqual(self.rows.observed_total, 4)
        self.assertEqual(self.rows.completed_prefix_count, 3)
        self.assertEqual(self.rows.completed_computer_count, 1)
        self.assertEqual(self.diagnostic(self.session_client()), expected)

    def test_temporary_read_failure_recovers_and_cached_code_requires_current_history(self):
        expected = self.fail_model()
        client = self.session_client()
        with patch.object(self.query_type, "read_failed_model_tail", side_effect=OSError):
            self.assertIsNone(self.diagnostic(client))
        self.assertEqual(self.diagnostic(client), expected)
        reader = self.endpoint._provider_failure_code_reader
        history = reader._history
        reader._history = replace(
            history,
            history_id=str(uuid4()),
            transition_event_id=str(uuid4()),
            transition_sequence=1,
            transition_digest="a" * 64,
            cutover_iat=1,
            anchor_id=str(uuid4()),
            anchor_digest="b" * 64,
        )
        with patch.object(self.query_type, "read_failed_model_tail") as query:
            self.assertIsNone(self.diagnostic(client))
            query.assert_not_called()
        reader._history = history
        self.assertEqual(self.diagnostic(client), expected)

    def test_new_contradictory_event_invalidates_cached_diagnostic(self):
        expected = self.fail_model()
        client = self.session_client()
        self.assertEqual(self.diagnostic(client), expected)
        with self.reopen().session() as storage, storage.transaction():
            storage.events.append(
                event_type=self.terminal.event_type,
                actor_id=self.terminal.actor_id,
                source=self.terminal.source,
                payload=self.terminal.payload,
            )
        self.assertIsNone(self.diagnostic(client))
        self.assertIsNone(self.diagnostic(self.session_client()))

    def test_foreign_native_query_participant_is_rejected(self):
        with self.reopen().session() as first, self.reopen().session() as second:
            first.sequential_diagnostics = second.sequential_diagnostics
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("foreign diagnostic reader admitted")
            with self.assertRaises(TransactionScopeError), first.transaction():
                self.fail("foreign diagnostic writer admitted")


class SQLiteSelectedProviderFailureTests(SelectedProviderFailureContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedProviderFailureTests(SelectedProviderFailureContract, unittest.TestCase):
    setUp = native.PostgreSQLConversationStorageTests.setUp
    reopen = native.PostgreSQLConversationStorageTests.reopen
