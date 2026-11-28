"""A changed admitted catalog rejects stale Profile controls before acceptance."""

from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tool_grants import (
    AppFunctionToolGrantReviews,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityToolsChanged,
)
from branespace.app.services.agents.sessions.runtime import (
    function_tool_preparation,
    function_tool_web,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesToolsChanged,
)
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileToolsChanged,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as authority_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission_receipt as receipt_fixture,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import PATH, services
from tests.support.extensions.mcp_gateway import fault_server, reply, tool
from tests.support.substrate.home import sqlite_storage_provider


class FunctionToolCatalogChangeResponseTests(unittest.TestCase):
    def setUp(self):
        self.f = receipt_fixture.FunctionToolSubmissionReceiptTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.h, self.endpoint = self.f.h, self.f.endpoint
        self.remote = self.f.f.f.f.f
        hosted = self.f.f.f
        self.profile = hosted.roles.profile
        self.sessions = hosted.f.sessions
        self.grant_store = SQLiteScopedPermissionGrantStore(self.h.connection)
        self.presets = SQLiteSequentialAgentRunCompositionPresetStore(self.h.connection)
        grant_endpoint = AppFunctionToolGrantReviews(
            home=self.profile.home,
            plugin_source_roots=self.profile.source_roots,
            mounted_runtime=self.profile.mounted_runtime,
            remote_catalog=self.remote.catalog,
            presenter_registry=hosted.registry,
            shell_origin=self.f.headers["Origin"],
        )
        self.addCleanup(grant_endpoint.close)
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    services(grant_endpoint, verifier=self.f.verifier),
                    function_tool_web_endpoint=self.endpoint,
                )
            )
        )
        self.addCleanup(self.client.close)
        self.grant_path = f"{PATH}/{self.profile.record.preset_id}/grant-requirements"
        self.grant_query = dict(
            expected_revision=self.profile.record.revision,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
        )

    def _durable_and_effect_state(self):
        return (
            self.h.events.list_events(),
            self.sessions.get_session(session_id=self.f.session_id).turns,
            self.grant_store.list_grants(),
            self.h.store.list_jobs(),
            self.h.requests(),
            self.h.computer_calls.exists(),
            self.presets.get(self.profile.record.preset_id),
        )

    def _discover(self, *, changed_description=False):
        tools = [tool("first"), tool("second")]
        if changed_description:
            original = dict(tools[0])
            tools[0] = original | {"description": "Description wording changed for the same tool."}
            self.assertNotEqual(tools[0]["description"], original["description"])
            self.assertEqual(
                {key: value for key, value in tools[0].items() if key != "description"},
                {key: value for key, value in original.items() if key != "description"},
            )
        with fault_server(
            self.remote.http,
            lambda body, _: reply(body, {"tools": tools}),
        ) as seen:
            observed = self.remote.catalog.discover(**self.remote.command)
        self.assertEqual(observed.status, "observed", observed)
        self.assertEqual(len(seen), 1)
        facts = [
            event
            for event in self.h.events.list_events()
            if event.event_type == "kernel.agent_tool.catalog.observed"
            and event.payload["operation_id"] == observed.operation_id
        ]
        self.assertEqual(len(facts), 1)
        return facts[0].payload["catalog_digest"]

    def _assert_controls_reject_without_effects(self, key):
        headers = self.f.headers | {"Idempotency-Key": key}
        before = self._durable_and_effect_state()
        with (
            fault_server(
                self.remote.http,
                lambda body, _: reply(body, {"content": []}),
            ) as seen,
            patch("socket.getaddrinfo", side_effect=AssertionError("Rejection performed DNS")),
            self.assertNoLogs(
                "branespace.app.services.agents.runs.sequential.preparation.session.diagnostics",
                level="WARNING",
            ),
        ):
            rejected = self.client.post(self.f.path, headers=headers, json=self.f.body)
            self.assertEqual(rejected.status_code, 409, rejected.text)
            self.assertEqual(rejected.json(), {"detail": "profile_tools_changed"})
            owner = self.endpoint._owners[key][1]
            self.assertTrue(owner._finished.wait(timeout=10))
            self.assertIsNone(owner._turn)
            original_thread = owner._thread
            responses = (
                self.client.get(f"{self.f.path}/submission", headers=headers),
                self.client.get(self.grant_path, headers=headers, params=self.grant_query),
                self.client.post(self.f.path, headers=headers, json=self.f.body),
            )
            for response in responses:
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(response.json(), {"detail": "profile_tools_changed"})
                self.assertEqual(response.headers.get("cache-control"), "no-store")
            self.assertIs(self.endpoint._owners[key][1], owner)
            self.assertIs(owner._thread, original_thread)
        self.assertEqual(seen, [])
        self.assertEqual(self._durable_and_effect_state(), before)
        self.assertEqual(self.sessions.get_session(session_id=self.f.session_id).turns, ())
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())

    def test_changed_catalog_and_later_change_back_reject_stale_profile_without_effects(self):
        saved = {
            binding.payload["observed_catalog_digest"]
            for binding in self.profile.record.document.function_tool_bindings.bindings
            if binding.payload["source_class"] == "remote_mcp"
        }
        self.assertEqual(len(saved), 1)
        saved_digest = saved.pop()
        self.assertNotEqual(self._discover(changed_description=True), saved_digest)
        self._assert_controls_reject_without_effects(self.f.key)

        # An independently admitted return to A cannot revive the old A lineage.
        self.assertEqual(self._discover(), saved_digest)
        self._assert_controls_reject_without_effects(str(uuid4()))
        retained = self.client.get(f"{self.f.path}/submission", headers=self.f.headers)
        self.assertEqual(retained.status_code, 409, retained.text)
        self.assertEqual(retained.json(), {"detail": "profile_tools_changed"})

    def test_reselected_gateway_rejects_old_profile_and_receipt_without_effects(self):
        binding = next(
            value.payload
            for value in self.profile.record.document.function_tool_bindings.bindings
            if value.payload["source_class"] == "remote_mcp"
        )
        query = dict(
            source_id=binding["source_id"], connection_id=self.remote.connection.connection_id
        )
        authority = self.remote.authority
        previous = authority._options.read_selection(**query)
        options = authority.client_options(**query)
        self.assertNotEqual(
            options.remote_client_options_snapshot_id,
            binding["remote_client_options_snapshot_id"],
        )
        selected = authority.save_client_selection(
            **query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
            expected_revision=previous.payload["revision"],
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        self.assertEqual(selected.selection.payload["revision"], previous.payload["revision"] + 1)
        self._assert_controls_reject_without_effects(self.f.key)

    def test_role_capacity_refusal_requires_positive_evidence_and_an_unused_key(self):
        busy = TransactionAdmissionBusy()
        wrapped = RuntimeError("preparation unavailable")
        wrapped.__context__ = busy
        uncertain = TransactionCommitOutcomeUnknownError()
        uncertain.__context__ = busy
        before = self._durable_and_effect_state()
        key_is_unreserved = function_tool_web.FunctionToolWebTurn._submission_key_is_unreserved
        for error, key_absent, expected in (
            (wrapped, True, "profile_preparation_storage_busy"),
            (wrapped, False, "outcome is unknown"),
            (uncertain, True, "Web controls are unavailable"),
            (ValueError("storage_admission_busy"), True, "Web controls are unavailable"),
        ):
            headers = self.f.headers | {"Idempotency-Key": str(uuid4())}
            with (
                self.subTest(error=type(error).__name__, key_absent=key_absent),
                patch.object(
                    function_tool_preparation, "prepare_function_tool_profile", side_effect=error
                ) as prepare,
                patch.object(
                    function_tool_web.FunctionToolWebTurn,
                    "_submission_key_is_unreserved",
                    autospec=True,
                    side_effect=key_is_unreserved if key_absent else lambda owner: False,
                ) as check,
            ):
                for response in (
                    self.client.post(self.f.path, headers=headers, json=self.f.body),
                    self.client.get(f"{self.f.path}/submission", headers=headers),
                    self.client.post(self.f.path, headers=headers, json=self.f.body),
                ):
                    self.assertEqual(response.status_code, 503, response.text)
                    self.assertIn(expected, response.json()["detail"])
                self.assertEqual(prepare.call_count, 1)
                self.assertEqual(check.call_count, int(error is wrapped))
        self.assertEqual(self._durable_and_effect_state(), before)

    def test_missing_gateway_selection_does_not_claim_a_known_profile_change(self):
        before = self._durable_and_effect_state()
        with patch.object(self.remote.authority._options, "read_selection", return_value=None):
            submitted = self.client.post(self.f.path, headers=self.f.headers, json=self.f.body)
            self.assertEqual(submitted.status_code, 503, submitted.text)
            owner = self.endpoint._owners[self.f.key][1]
            self.assertTrue(owner._finished.wait(timeout=10))
            receipt = self.client.get(f"{self.f.path}/submission", headers=self.f.headers)
            self.assertEqual(receipt.status_code, 503, receipt.text)
            for response in (submitted, receipt):
                self.assertNotEqual(response.json(), {"detail": "profile_tools_changed"})
        self.assertIsNone(owner._turn)
        self.assertEqual(self._durable_and_effect_state(), before)

    def test_catalog_change_after_acceptance_preserves_accepted_submission_receipt(self):
        with (
            patch.object(
                function_tool_web,
                "prepare_function_tool_web_turn",
                side_effect=FunctionToolRunRolesToolsChanged(),
            ) as preparing,
            patch("socket.getaddrinfo", side_effect=AssertionError("Accepted failure used DNS")),
        ):
            accepted = self.client.post(self.f.path, headers=self.f.headers, json=self.f.body)
            self.assertEqual(accepted.status_code, 202, accepted.text)
            owner = self.endpoint._owners[self.f.key][1]
            self.assertTrue(owner._finished.wait(timeout=10))
            self.assertEqual(preparing.call_count, 1)
            self.assertIsNotNone(owner._turn)
            before = self._durable_and_effect_state()
            receipt = self.client.get(f"{self.f.path}/submission", headers=self.f.headers)
            self.assertEqual(receipt.status_code, 200, receipt.text)
            self.assertEqual(receipt.json(), {"state": "accepted", "submission": accepted.json()})
            self.assertEqual(self._durable_and_effect_state(), before)
        self.assertEqual(len(self.sessions.get_session(session_id=self.f.session_id).turns), 1)
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())

    def test_accepted_request_replayed_after_owner_restart_and_catalog_change_is_not_retryable(
        self,
    ):
        with patch.object(
            function_tool_web,
            "prepare_function_tool_web_turn",
            side_effect=FunctionToolRunRolesToolsChanged(),
        ):
            accepted = self.client.post(self.f.path, headers=self.f.headers, json=self.f.body)
            self.assertEqual(accepted.status_code, 202, accepted.text)
            owner = self.endpoint._owners[self.f.key][1]
            self.assertTrue(owner._finished.wait(timeout=10))
        turns = self.sessions.get_session(session_id=self.f.session_id).turns
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].turn_id, accepted.json()["turn"]["turn_id"])

        hosted = self.f.f.f
        restarted = AppFunctionToolWebEndpoint(
            storage_provider=sqlite_storage_provider(self.profile.home),
            app_home=self.profile.home,
            plugin_source_roots=self.profile.source_roots,
            mounted_runtime=self.profile.mounted_runtime,
            remote_catalog=self.remote.catalog,
            presenter_registry=hosted.registry,
            shell_origin=self.f.headers["Origin"],
            computer_process_gates=hosted.computer_gates,
        )
        self.addCleanup(restarted.close)
        client = TestClient(
            create_asgi_app(
                services=replace(
                    services(None, verifier=self.f.verifier), function_tool_web_endpoint=restarted
                )
            )
        )
        self.addCleanup(client.close)
        self.assertEqual(len(restarted._owners), 0)
        self._discover(changed_description=True)
        before = self._durable_and_effect_state()
        with (
            fault_server(self.remote.http, lambda body, _: reply(body, {"content": []})) as seen,
            patch("socket.getaddrinfo", side_effect=AssertionError("Replay performed DNS")),
        ):
            replay = client.post(self.f.path, headers=self.f.headers, json=self.f.body)
            self.assertEqual(replay.status_code, 503, replay.text)
            self.assertIn("outcome is unknown", replay.json()["detail"])
            self.assertNotEqual(replay.json(), {"detail": "profile_tools_changed"})
            self.assertTrue(restarted._owners[self.f.key][1]._finished.wait(timeout=10))
        self.assertEqual(seen, [])
        self.assertEqual(self._durable_and_effect_state(), before)
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())


class FunctionToolCatalogChangeGrantRollbackTests(unittest.TestCase):
    def test_catalog_change_after_grant_writes_rolls_back_before_typed_rejection(self):
        fixture = authority_fixture.RemoteFunctionToolAuthorityTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        inspection = fixture.grants.inspect()
        before_events = fixture.harness.events.list_events()
        store = SQLiteScopedPermissionGrantStore(fixture.harness.connection)
        before_grants = store.list_grants()
        missing = ((None, None),) * len(inspection.requirements)
        self.assertEqual(fixture.states(inspection), missing)
        original_grant = ScopedPermissionGrantService.grant_many_in_current_transaction
        original_current = fixture.grants._require_current
        writes, checks = [], []

        def grant_then_observe(service, **arguments):
            result = original_grant(service, **arguments)
            self.assertEqual(len(result), len(inspection.requirements))
            self.assertEqual(
                len(service._events.list_events()),
                len(before_events) + len(inspection.requirements),
            )
            writes.append(result)
            return result

        def require_current(session, scope=None):
            checks.append(None)
            if len(checks) == 2:
                self.assertEqual(len(writes), 1)
                raise FunctionToolProfileToolsChanged("profile_tools_changed")
            return original_current(session, scope)

        with (
            patch.object(
                ScopedPermissionGrantService,
                "grant_many_in_current_transaction",
                grant_then_observe,
            ),
            patch.object(fixture.grants, "_require_current", side_effect=require_current),
            self.assertRaisesRegex(FunctionToolAuthorityToolsChanged, "profile_tools_changed"),
        ):
            fixture.authorize(inspection)
        self.assertEqual(len(checks), 2)
        self.assertEqual(len(writes), 1)
        self.assertEqual(fixture.harness.events.list_events(), before_events)
        self.assertEqual(store.list_grants(), before_grants)
        self.assertEqual(fixture.states(inspection), missing)
        self.assertEqual(fixture.harness.requests(), [])
        self.assertFalse(fixture.harness.computer_calls.exists())
