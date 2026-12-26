"""Explicit remembered MCP consent through actual CLI/Web owners and the worker."""

import unittest
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.tools.authority.consent_management import (
    list_remembered_tool_consents,
    revoke_remembered_tool_consent,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_EVENT,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as authority_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as remote_fixture,
)
from tests.support.extensions.mcp_gateway import reply
from tests.support.substrate.home import sqlite_storage_provider


def two_requests(responses):
    second = deepcopy(responses[0])
    second["proposal"]["arguments_json"] = (
        '{"message":"a different, subsequently proposed argument"}'
    )
    responses.insert(1, second)


def remembered_operations(events):
    return [
        event.payload["record"]
        for event in events
        if event.event_type == "kernel.agent_tool.operation_approval.transitioned"
        and event.payload["record"]["schema_id"] == TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID
    ]


class RememberedCliCoordinatorTests(unittest.TestCase):
    setUp = fixture.FunctionToolCoordinatorTests.setUp
    execute = fixture.FunctionToolCoordinatorTests.execute

    def test_profile_choice_is_reused_by_a_new_run_in_another_conversation(self):
        terminal, seen = self.execute(decision="profile", runner=execute_function_tool_cli_turn)
        self.assertEqual(terminal.state.value, "completed", terminal.reason_code)
        self.assertEqual(len(seen), 1)
        source = self.f.owner

        def same_home_setup(owner):
            owner.harness, owner.catalog, owner.http = source.harness, source.catalog, source.http
            owner.profile = prepare_function_tool_profile(
                **remote_fixture.RemoteFunctionToolPreparationTests.arguments(owner)
            )
            owner.computer = profile_fixture.FunctionToolProfilePreparationTests.computer(
                owner, owner.harness
            )
            owner.clock = 100.0
            owner.grants = FunctionToolProfileAuthority(
                profile=owner.profile, computer=owner.computer, monotonic=lambda: owner.clock
            )
            owner.addCleanup(owner.grants.close)

        second = fixture.FunctionToolCoordinatorTests()
        self.addCleanup(second.doCleanups)
        with patch.object(
            authority_fixture.RemoteFunctionToolAuthorityTests, "setUp", same_home_setup
        ):
            second.setUp(public_submission=True)
        self.assertNotEqual(second.f.turn.conversation_id, self.f.turn.conversation_id)
        self.assertEqual(
            second.f.prepared.profile.record.preset_id, self.f.prepared.profile.record.preset_id
        )
        second.responses[0]["proposal"]["arguments_json"] = (
            '{"message":"new conversation, new arguments"}'
        )
        other, seen = second.execute(decision=False, runner=execute_function_tool_cli_turn)
        self.assertEqual(other.state.value, "completed", other.reason_code)
        self.assertEqual(len(seen), 1)
        self.assertEqual(second.displays, [])
        records = list_remembered_tool_consents(
            storage_provider=sqlite_storage_provider(source.harness.home),
            profile_id=source.profile.record.preset_id,
        )["approvals"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["scope"], "profile")

    def test_revocation_between_calls_requires_another_explicit_choice(self):
        two_requests(self.responses)
        home = self.f.prepared.profile.home
        profile = self.f.prepared.profile.record.preset_id
        calls = []

        def behavior(body, _):
            calls.append(body)
            if len(calls) == 1:
                record = list_remembered_tool_consents(
                    storage_provider=sqlite_storage_provider(home), profile_id=profile
                )["approvals"][0]
                revoked = revoke_remembered_tool_consent(
                    storage_provider=sqlite_storage_provider(home),
                    profile_id=profile,
                    consent_id=record["consent_id"],
                    expected_revision=record["revision"],
                    command_origin="local.cli",
                )
                self.assertEqual(revoked["state"], "revoked")
            return reply(body, {"content": [{"type": "text", "text": "disposable result"}]})

        result, seen = self.execute(decision="conversation", behavior=behavior)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(seen), 2)
        self.assertEqual(len(self.displays), 2)
        records = list_remembered_tool_consents(
            storage_provider=sqlite_storage_provider(home), profile_id=profile
        )["approvals"]
        self.assertEqual(sorted(item["state"] for item in records), ["active", "revoked"])

    def test_conversation_choice_covers_later_arguments_with_one_prompt(self):
        two_requests(self.responses)
        result, seen = self.execute(decision="conversation")
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(seen), 2)
        self.assertEqual(len(self.displays), 1)
        events = self.f.owner.harness.events.list_events()
        consent = [
            event.payload["record"]
            for event in events
            if event.event_type == REMEMBERED_TOOL_APPROVAL_EVENT
        ]
        self.assertEqual(len(consent), 1)
        self.assertEqual(consent[0]["scope"], "conversation")
        self.assertIsNotNone(consent[0]["conversation_id"])
        derived = remembered_operations(events)
        self.assertEqual([item["state"] for item in derived], ["approved", "consumed"])
        self.assertEqual(derived[0]["remembered_approval_id"], consent[0]["consent_id"])
        self.assertIsNone(derived[0]["presenter_decision_proof_digest"])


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

    def test_request_choice_covers_later_arguments_only_in_the_reviewed_run(self):
        two_requests(self.responses)
        result, seen, receipt = self.execute(remember_scope="request")
        self.assertEqual(result.state.value, "completed", result.reason_code)
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(len(seen), 2)
        (consent,) = self._consents()
        self.assertEqual(consent["scope"], "request")
        self.assertEqual(consent["conversation_id"], self.turn.conversation_id)
        self.assertEqual(consent["source_approval"]["run_id"], self.turn.run_id)
        standing = list_remembered_tool_consents(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            profile_id=consent["source_profile_id"],
        )
        self.assertEqual(standing["approvals"], [])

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

    def test_second_tool_on_same_mcp_connection_gets_its_own_review(self):
        bindings, other = self._second_tool_proposal()
        self.responses.insert(1, other)
        result, seen, _ = self.execute(
            remember_scope="request", additional_decisions=(("approve", "request"),)
        )
        self.assertEqual(result.state.value, "completed", result.reason_code)
        self.assertEqual(len(seen), 2)
        consents = self._consents()
        self.assertEqual(
            {c["tool_name"] for c in consents}, {b.payload["remote_tool_id"] for b in bindings}
        )
        self.assertEqual(len({c["source_id"] for c in consents}), 1)
        self.assertEqual([c["scope"] for c in consents], ["request", "request"])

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

    def test_followup_in_same_conversation_prompts_again_and_can_be_denied(self):
        self._prepare_followup("request")
        _, calls, receipt = self.execute(decision="deny")
        self.assertEqual(receipt.state, "denied")
        self.assertEqual(calls, [])

    def test_conversation_choice_covers_only_the_same_tool_in_a_new_run(self):
        self._prepare_followup("conversation")
        self.responses[0]["proposal"]["arguments_json"] = '{"message":"follow-up"}'
        bindings, other = self._second_tool_proposal()

        def after_first_call(body, _):
            # A spurious first review must fail the test without waiting for a second decision.
            if body["params"]["name"] == bindings[0].payload["remote_tool_id"]:
                self.responses.insert(0, other)
            return reply(body, {"content": [{"type": "text", "text": "first result"}]})

        outcome = self.execute(decision="deny", behavior=after_first_call)
        (consent,) = self._consents()
        self._assert_conversation_followup(outcome, bindings[0], consent)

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

    def test_conversation_connection_covers_sibling_until_revoked_in_a_new_run(self):
        self._prepare_followup("conversation_connection")
        original = self.responses[0]
        original["proposal"]["arguments_json"] = '{"message":"follow-up"}'
        bindings, sibling = self._second_tool_proposal()
        self.responses[0] = sibling
        (consent,) = self._consents()
        self.assertEqual(set(consent["members"]), {tool.digest for tool in bindings})
        for tool in bindings:
            self.assertIn(f'"{tool.payload["remote_tool_id"]}"', consent["tool_name"])
        revoked = []

        def after_sibling(body, _):
            # Only queue the two fresh reviews if the sibling actually reached MCP.
            if not revoked:
                revoked.append(
                    revoke_remembered_tool_consent(
                        storage_provider=sqlite_storage_provider(self.h.home),
                        profile_id=consent["profile_id"],
                        consent_id=consent["consent_id"],
                        expected_revision=consent["revision"],
                        command_origin="local.http",
                    )
                )
                self.responses[:0] = [sibling, original]
            return reply(body, {"content": [{"type": "text", "text": "sibling result"}]})

        outcome = self.execute(
            decision="deny", behavior=after_sibling, additional_decisions=(("deny", None),)
        )
        self._assert_conversation_followup(outcome, bindings[1], consent)
        active, withdrawn = self._consents()
        self.assertEqual(active, consent)
        self.assertEqual(withdrawn["consent_id"], consent["consent_id"])
        self.assertEqual(withdrawn["state"], "revoked")

    def _assert_conversation_followup(self, outcome, binding, consent):
        result, calls, receipt = outcome
        self.assertEqual(result.state.value, "completed", result.reason_code)
        self.assertEqual(receipt.state, "denied")
        self.assertEqual(len(calls), 1)
        _, _, body = calls[0]
        self.assertEqual(body["params"]["name"], binding.payload["remote_tool_id"])
        self.assertEqual(body["params"]["arguments"], {"message": "follow-up"})
        self.assertEqual(consent["scope"], "conversation")
        self.assertEqual(consent["conversation_id"], self.turn.conversation_id)
        self.assertIsNotNone(consent["source_approval"]["presenter_decision_proof_digest"])
        derived = remembered_operations(self.h.events.list_events())
        self.assertEqual([item["state"] for item in derived], ["approved", "consumed"])
        for item in derived:
            self.assertEqual(item["run_id"], self.turn.run_id)
            self.assertEqual(item["remembered_approval_id"], consent["consent_id"])
            self.assertIsNone(item["presenter_decision_proof_digest"])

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
        from tests.integration.agents.function_tools.profiles.test_http_presets import (
            AUTHORIZATION,
            services,
        )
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
