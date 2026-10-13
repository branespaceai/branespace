"""Explicit remembered MCP consent through actual CLI/Web owners and the worker."""

import unittest
from copy import deepcopy
from unittest.mock import patch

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
        derived = [
            event.payload["record"]
            for event in events
            if event.event_type == "kernel.agent_tool.operation_approval.transitioned"
            and event.payload["record"]["schema_id"] == TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID
        ]
        self.assertEqual([item["state"] for item in derived], ["approved", "consumed"])
        self.assertEqual(derived[0]["remembered_approval_id"], consent[0]["consent_id"])
        self.assertIsNone(derived[0]["presenter_decision_proof_digest"])


class RememberedWebCoordinatorTests(unittest.TestCase):
    setUp = fixture.FunctionToolWebCoordinatorTests.setUp
    execute = fixture.FunctionToolWebCoordinatorTests.execute

    def test_profile_choice_is_authenticated_and_allows_second_request(self):
        two_requests(self.responses)
        result, seen, receipt = self.execute(remember_scope="profile")
        self.assertEqual(result.state.value, "completed")
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(len(seen), 2)
        consent = [
            event.payload["record"]
            for event in self.h.events.list_events()
            if event.event_type == REMEMBERED_TOOL_APPROVAL_EVENT
        ]
        self.assertEqual(len(consent), 1)
        self.assertEqual(consent[0]["scope"], "profile")
        self.assertIsNone(consent[0]["conversation_id"])
        self.assertIsNotNone(consent[0]["source_approval"]["presenter_decision_proof_digest"])
        self._revoke_through_http(consent[0])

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
