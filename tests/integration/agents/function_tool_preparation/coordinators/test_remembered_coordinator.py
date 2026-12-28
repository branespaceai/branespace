"""Explicit remembered MCP consent through actual CLI/Web owners and the worker."""

import unittest
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_EVENT,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as fixture,
)
from tests.support.substrate.home import sqlite_storage_provider


def two_requests(responses):
    second = deepcopy(responses[0])
    second["proposal"]["arguments_json"] = (
        '{"message":"a different, subsequently proposed argument"}'
    )
    responses.insert(1, second)


class RememberedWebCoordinatorTests(unittest.TestCase):
    setUp = fixture.FunctionToolWebCoordinatorTests.setUp
    execute = fixture.FunctionToolWebCoordinatorTests.execute

    def _consents(self):
        return [
            event.payload["record"]
            for event in self.h.events.list_events()
            if event.event_type == REMEMBERED_TOOL_APPROVAL_EVENT
        ]

    def _second_tool_proposal(self):
        bindings = self.f.prepared.profile.record.document.function_tool_bindings.bindings
        other = deepcopy(self.responses[0])
        other["proposal"]["tool_alias"] = bindings[1].definition.payload["tool_alias"]
        return bindings, other

    def test_profile_choice_is_authenticated_and_allows_second_request(self):
        two_requests(self.responses)
        result, seen, receipt = self.execute(remember_scope="profile")
        self.assertEqual(result.state.value, "completed")
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(len(seen), 2)
        consent = self._consents()
        self.assertEqual(len(consent), 1)
        self.assertEqual(consent[0]["scope"], "profile")
        self.assertIsNone(consent[0]["conversation_id"])
        self.assertIsNotNone(consent[0]["source_approval"]["presenter_decision_proof_digest"])
        self._revoke_through_http(consent[0])

    def test_connection_choice_uses_one_signed_review_for_both_selected_tools(self):
        self._check_connection_choice("request")

    def test_conversation_connection_covers_both_tools_in_the_first_run(self):
        self._check_connection_choice("conversation")

    def _check_connection_choice(self, duration):
        bindings, other = self._second_tool_proposal()
        self.responses.insert(1, other)
        result, seen, receipt = self.execute(remember_scope=f"{duration}_connection")
        self.assertEqual(result.state.value, "completed", result.reason_code)
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(len(seen), 2)
        (consent,) = self._consents()
        self.assertEqual(set(consent["members"]), {item.digest for item in bindings})
        self.assertEqual(consent["scope"], duration)

    def _prepare_followup(self, remember_scope):
        from branespace.app.services.agents.runs.function_tools.preparation.owner import (
            prepare_function_tool_web_initial_run,
        )
        from branespace.app.services.agents.sessions.context.function_tool_context import (
            prepare_function_tool_web_turn,
        )
        from tests.integration.agents.function_tool_preparation.initial_consent import (
            test_owner as web,
        )

        responses = deepcopy(self.responses)
        first, _, receipt = self.execute(remember_scope=remember_scope)
        self.assertEqual(first.state.value, "completed")
        self.assertEqual(receipt.state, "approved")
        roles, _ = self.f.f.web_roles()
        self.f.session = self.f.f.web_session
        _, turn = self.f.f.submit_web(roles, idempotency_key=str(uuid4()))
        _, plan, _ = web.consent_fixture.payloads(turn.execution_profile)
        self.f.prepared = prepare_function_tool_web_turn(
            roles=roles,
            claimed=turn,
            computer_predicates=plan["computer_predicates"],
        )
        self.f.owner = prepare_function_tool_web_initial_run(self.f.prepared)
        self.addCleanup(self.f.owner.close)
        self.f.initial = self.f.read()
        self.initialized = self.f.owner.decide_web_and_consume(**self.f.inputs())
        self.addCleanup(self.initialized.custody.close)
        self.turn = self.initialized.custody._turn
        self.assertEqual(self.turn.conversation_id, first.conversation_id)
        self.assertNotEqual(self.turn.run_id, first.run_id)
        self.responses = responses

    def test_overlapping_reviews_cannot_leave_two_active_connection_approvals(self):
        self._prepare_followup("conversation_connection")
        (original,) = self._consents()
        # Simulate another review prepared before the first approval became visible.
        with patch(
            "branespace.app.services.agents.tools.authority.operation_approval.find_remembered_consent",
            return_value=None,
        ):
            result, calls, receipt = self.execute(remember_scope="conversation_connection")
        self.assertEqual(
            (result.state.value, len(calls), receipt.state), ("completed", 1, "approved")
        )
        self.assertEqual(self._consents(), [original])

    def _revoke_through_http(self, record):
        from dataclasses import replace

        from fastapi.testclient import TestClient

        from branespace.app.server.features.agents.agent_sessions.function_tools import (
            AppFunctionToolWebEndpoint,
        )
        from branespace.app.services.agents.runs.function_tools.inspection.runs import (
            inspect_function_tool_run,
        )
        from branespace.surfaces.http.application.asgi import create_asgi_app
        from tests.integration.agents.function_tools.profiles.test_http_presets import AUTHORIZATION
        from tests.support.http.agent_presets import services
        from tests.support.http.fakes import FakeAuthorityVerifier

        profile = self.f.prepared.profile
        parent = self.f.session
        endpoint = AppFunctionToolWebEndpoint(
            storage_provider=sqlite_storage_provider(profile.home),
            app_home=profile.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            remote_catalog=None,
            presenter_registry=self.f.registry,
            shell_origin=parent.shell_origin,
            computer_process_gates=None,
        )
        app = create_asgi_app(
            services=replace(
                services(
                    None, verifier=FakeAuthorityVerifier(authority_scope=parent.authority_scope)
                ),
                function_tool_web_endpoint=endpoint,
            )
        )
        headers = {
            **AUTHORIZATION,
            "Origin": parent.shell_origin,
            "Branespace-Presenter-Session-Id": parent.presenter_session_id,
        }
        root = "/api/v1/agent-tools/remembered-approvals"
        with TestClient(app) as client:
            listed = client.get(
                root, params={"profile_id": profile.record.preset_id}, headers=headers
            )
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(listed.json()["approvals"][0]["consent_id"], record["consent_id"])
            body = {"profile_id": profile.record.preset_id, "expected_revision": 1}
            path = root + "/" + record["consent_id"] + "/revoke"
            self.assertGreaterEqual(
                client.post(path, json=body, headers=AUTHORIZATION).status_code, 400
            )
            revoked = client.post(path, json=body, headers=headers)
            self.assertEqual(revoked.status_code, 200, revoked.text)
            self.assertEqual(revoked.json()["state"], "revoked")
            self.assertEqual(client.post(path, json=body, headers=headers).json(), revoked.json())
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(profile.home),
            home=profile.home,
            job_id=record["source_approval"]["job_id"],
        )
        self.assertEqual(inspected["classification"], "completed")
