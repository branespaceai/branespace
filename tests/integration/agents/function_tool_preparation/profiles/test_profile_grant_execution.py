from __future__ import annotations

import unittest
from contextlib import closing
from threading import Event, Thread, current_thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.sqlite.transactions.write_queue import SQLiteWriterAdmissionTimeout
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.authority.read_authority import (
    TypedToolReadAuthorityScope,
)
from branespace.kernel.domain.tools.agent.authority.scopes import CONTEXTUAL_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tools.execution import test_remote as execution_fixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class FunctionToolProfileGrantExecutionTests(unittest.TestCase):
    def test_authorization_waits_for_currentness_without_holding_the_writer(self):
        harness = profile_fixture.FunctionToolProfilePreparationTests.harness(self)
        profile = prepare_function_tool_profile(
            **profile_fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        grants = FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.addCleanup(grants.close)
        inspection = grants.inspect()
        held, requested = Event(), Event()
        observed = {}
        owner_thread, real_gate = current_thread(), snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK
        original = grants._require_current

        class ObservedGate:
            def __enter__(self):
                if current_thread() is owner_thread:
                    requested.set()
                real_gate.acquire()

            def __exit__(self, *_args):
                real_gate.release()

        def currentness(session, scope):
            # Retained plugin callbacks can enter this runtime lane.
            with snapshot_imports.plugin_runtime_callback_gate():
                return original(session, scope)

        def other_run():
            with snapshot_imports.plugin_runtime_callback_gate():
                held.set()
                observed["requested"] = requested.wait(2)
                with closing(connect_existing_database(database_path(harness.home))) as database:
                    database.execute("PRAGMA busy_timeout = 100")
                    try:
                        with SQLiteUnitOfWork(database).transaction():
                            observed["writer_available"] = True
                    except SQLiteWriterAdmissionTimeout:
                        observed["writer_available"] = False

        with (
            patch.object(snapshot_imports, "_PLUGIN_RUNTIME_IMPORT_LOCK", ObservedGate()),
            patch.object(grants, "_require_current", side_effect=currentness),
        ):
            thread = Thread(target=other_run)
            thread.start()
            try:
                self.assertTrue(held.wait(2))
                grants.authorize_all(
                    grant_requirements_snapshot_id=inspection.grant_requirements_snapshot_id,
                    expected_preset_revision=inspection.preset_revision,
                    idempotency_key=str(uuid4()),
                    command_origin="local.http",
                )
            finally:
                thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertTrue(observed["requested"])
        self.assertTrue(observed["writer_available"])
        self.assertTrue(
            all(item.grant_status == "active" for item in grants.inspect().requirements)
        )
        self.assertEqual(harness.requests(), [])

    def test_explicit_empty_contextual_profile_requires_only_its_two_exact_disclosure_grants(self):
        harness = profile_fixture.FunctionToolProfilePreparationTests.harness(
            self, profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE
        )
        profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
            self, harness, function_tool_bindings=SavedToolBindingSet(())
        )
        profile = prepare_function_tool_profile(
            **profile_fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        grants = FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.addCleanup(grants.close)
        before = harness.events.list_events()
        inspection = grants.inspect()
        self.assertEqual(
            [item.grant.authority_scope_schema_id for item in inspection.requirements],
            [
                "model.infer.contextual_tools.authority_scope.v1",
                "agent.run.conversation_context_egress_authority_scope.v5",
            ],
        )
        self.assertEqual(harness.events.list_events(), before)
        grants.authorize_all(
            grant_requirements_snapshot_id=inspection.grant_requirements_snapshot_id,
            expected_preset_revision=inspection.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        self.assertEqual(
            [event.event_type for event in harness.events.list_events()[len(before) :]],
            ["kernel.permission.scoped_granted"] * 2,
        )

    def test_exact_profile_grants_are_consumed_by_model_mcp_and_model_moves(self):
        fixture = execution_fixture.RemoteFunctionToolExecutionTests()
        fixture.addCleanup = self.addCleanup
        fixture.setUp(remote_only=True)
        harness = fixture.harness
        command = fixture.proposal(index=0)
        with fault_server(
            fixture.base.http,
            lambda body, _: reply(
                body, {"content": [{"type": "text", "text": "Exact grant result"}]}
            ),
        ) as seen:
            result = fixture.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        harness.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "Finished",
                "stop_reason": "complete",
            }
        )
        harness.invoke()
        moves = harness.store.list_moves_for_run(harness.run.id)
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(item.state is MoveState.COMPLETED for item in moves))
        self.assertEqual(
            harness.requests()[-1]["tool_exchange"][-1]["text_content"], "Exact grant result"
        )
        self.assertNotIn("Exact grant result", repr(harness.events.list_events()))

    def test_typed_read_profile_requires_separate_exact_agent_use_and_leaf_grants(self):
        harness = profile_fixture.FunctionToolProfilePreparationTests.harness(self)
        profile = prepare_function_tool_profile(
            **profile_fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        before = harness.events.list_events()
        grants = FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.addCleanup(grants.close)
        inspection = grants.inspect()
        saved = profile.record.document.function_tool_bindings.bindings[0]
        agent_use = next(item for item in inspection.requirements if item.role == "agent_use")
        leaf = next(item for item in inspection.requirements if item.role == "leaf_effect")
        self.assertEqual(agent_use.tool_binding_id, saved.payload["binding_id"])
        self.assertEqual(leaf.tool_binding_id, saved.payload["binding_id"])
        self.assertEqual(
            agent_use.grant.authority_scope_schema_id, "agent.run.tool_use.authority_scope.v1"
        )
        self.assertEqual(leaf.grant.authority_scope_schema_id, "agent.tool.read.authority_scope.v1")
        self.assertEqual(
            leaf.grant.authority_scope_digest, TypedToolReadAuthorityScope(saved).digest
        )
        self.assertEqual(leaf.grant.capability_name, saved.payload["capability_name"])
        self.assertEqual(leaf.destination, saved.payload["provider_id"])
        self.assertEqual(harness.events.list_events(), before)
        # The execution fixture already granted both scopes independently.
        # Withdrawing leaf authority must not withdraw or borrow Agent-use.
        self.assertEqual((agent_use.grant_status, leaf.grant_status), ("active", "active"))
        grants.revoke(
            requirement_id=leaf.requirement_id,
            expected_preset_revision=inspection.preset_revision,
            expected_grant_revision=leaf.grant_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        inspection = grants.inspect()
        self.assertEqual(
            {
                item.role: item.grant_status
                for item in inspection.requirements
                if item.tool_binding_id
            },
            {"agent_use": "active", "leaf_effect": "revoked"},
        )
        missing_count = sum(item.grant_status != "active" for item in inspection.requirements)
        before = harness.events.list_events()
        grants.authorize_all(
            grant_requirements_snapshot_id=inspection.grant_requirements_snapshot_id,
            expected_preset_revision=inspection.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        self.assertTrue(
            all(item.grant_status == "active" for item in grants.inspect().requirements)
        )
        self.assertEqual(
            [event.event_type for event in harness.events.list_events()[len(before) :]],
            ["kernel.permission.scoped_granted"] * missing_count,
        )
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())


if __name__ == "__main__":
    unittest.main()
