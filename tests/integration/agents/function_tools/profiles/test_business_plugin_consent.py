"""Remembered typed consent through actual CRM/ERP plugins and disposable Runs."""

from __future__ import annotations

import json
import unittest
from contextlib import contextmanager
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_cli_initial_run,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    prepare_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.tools.authority.consent_management import (
    list_remembered_tool_consents,
    revoke_remembered_tool_consent,
)
from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.queries import (
    query_domain_records,
    read_domain_record,
)
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_EVENT,
    TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA,
)
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_typed_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tools.profiles import (
    test_business_plugin_dml as business,
)
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as initial


def contact(name):
    return {
        "operation": "insert",
        "record_type_id": "crm.contact.v2",
        "document": {"full_name": name, "lifecycle_stage": "lead"},
    }


class BusinessPluginRememberedConsentTests(unittest.TestCase):
    def setUp(self):
        for name in ("crm.simple", "erp.simple"):
            if not (business.SIBLINGS / name / "plugin.json").is_file():
                self.skipTest("Independent CRM and ERP source checkouts are required")
        harness_setup = profile_fixture.FunctionToolProfilePreparationTests.harness

        def with_business_tools(owner, **values):
            harness = harness_setup(owner, **values)
            catalog = FunctionToolOptionsCatalog(
                home=harness.home,
                plugin_source_roots=(harness.root,),
                mounted_runtime=harness.mounted,
            )
            try:
                snapshot = catalog.issue(**business.fixture.QUERY)
                bindings = catalog.resolve(
                    tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
                    binding_ids=[
                        option.binding_id
                        for option in snapshot.options
                        if option.public_name in {"crm_dml", "erp_dml"}
                    ],
                    **business.fixture.QUERY,
                )
                profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                    owner, harness, function_tool_bindings=bindings
                )
            finally:
                catalog.close()
            return harness

        with (
            patch.object(
                business.fixture.FunctionToolOptionsTests, "setUp", business.business_setup
            ),
            patch.object(
                profile_fixture.FunctionToolProfilePreparationTests, "harness", with_business_tools
            ),
        ):
            # Business tool schemas exceed the tiny default compaction fixture.
            # Keep exact measurement with the same ample window as contextual fixtures.
            coordinator.TypedFunctionToolCoordinatorTests.setUp(
                self, public_submission=True, context_limit=65536
            )
        self.bindings = {
            binding.payload["public_name"]: binding
            for binding in self.f.owner.profile.record.document.function_tool_bindings.bindings
        }
        self.assertEqual(set(self.bindings), {"crm_dml", "erp_dml"})

    def _run(self, statements, choices, *, before_model=None):
        self.responses = [
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": self.bindings[name].definition.payload["tool_alias"],
                    "arguments_json": json.dumps({"statement_json": json.dumps(statement)}),
                },
            }
            for name, statement in statements
        ] + [deepcopy(worker.FINAL)]
        decisions = iter(choices)
        displays = []
        original = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference
        owner = self
        model_calls = 0

        def model(host, **values):
            nonlocal model_calls
            model_calls += 1
            if before_model is not None:
                before_model(model_calls)
            owner.f.owner.harness.set_response(owner.responses.pop(0))
            return original(host, **values)

        class Terminal:
            def present_and_select_exact(self, **values):
                displays.append(values["display_bytes"])
                prefixes = tuple(phrase.split(b" ", 1)[0] for phrase in values["accepted_phrases"])
                owner.assertEqual(prefixes, (b"APPROVE", b"CONVERSATION", b"DENY"))
                choice = next(decisions)
                prefix = b"APPROVE" if choice == "once" else choice.upper().encode("ascii")
                return prefixes.index(prefix)

            def present_and_confirm_prepared(self, **values):
                owner.fail("The eligible typed tool did not offer conversation consent")

        @contextmanager
        def terminal():
            yield Terminal()

        with (
            patch.object(FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", model),
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.cli_presenter.open_local_computer_execution_controlling_terminal",
                side_effect=terminal,
            ),
        ):
            result = execute_function_tool_cli_turn(self.initialized.custody)
        self.assertEqual(result.state.value, "completed", result.reason_code)
        self.assertIsNotNone(result.output_message_id)
        self.assertEqual(model_calls, len(statements) + 1)
        self.assertEqual(list(decisions), [], "Not all expected approvals were requested")
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.owner.profile.home),
            home=self.f.owner.profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspected["classification"], "completed")
        return result, displays

    def _next_turn(self, *, same_conversation=True):
        owner = self.f.owner
        profile = prepare_function_tool_profile(
            **profile_fixture.FunctionToolProfilePreparationTests.arguments(owner, owner.harness)
        )
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(
            owner, owner.harness
        )
        owner.profile, owner.computer = profile, computer
        owner.grants = FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.addCleanup(owner.grants.close)
        owner.authorize(owner.grants.inspect())
        service = AgentSessionService(
            app_home=profile.home,
            plugin_source_roots=(business.REPOSITORY_ROOT / "plugins",),
        )
        session_id = self.f.turn.conversation_id
        if not same_conversation:
            session_id = service.create_session(
                command_origin="local.cli",
                authority_scope=f"app_home:{profile.home}",
                idempotency_key=str(uuid4()),
            ).session.session_id
        _, claimed = submit_function_tool_cli_turn(
            service=service,
            profile=profile,
            session_id=session_id,
            text_blocks=("Continue the disposable CRM test.",),
            generation_id=str(uuid4()),
            idempotency_key=str(uuid4()),
        )
        self.assertIsNotNone(claimed)
        self.f.turn = claimed
        _, request, _ = initial.payloads(profile.record.document.execution_profile)
        self.f.prepared = prepare_function_tool_cli_turn(
            profile=profile,
            computer=computer,
            claimed=claimed,
            computer_predicates=request["computer_predicates"],
            read_requests=[],
        )
        pending = prepare_function_tool_cli_initial_run(self.f.prepared)
        self.addCleanup(pending.close)
        with patch(
            "branespace.app.services.agents.runs.function_tools.preparation.owner.LocalSequentialRunInitialChallengePresenter.present",
            return_value=True,
        ):
            self.initialized = pending.present_and_consume()
        self.assertEqual(self.initialized.state.value, "initialized")
        self.addCleanup(self.initialized.custody.close)

    def _records(self, record_type="crm.contact.v2"):
        profile = self.f.owner.profile
        record = next(
            item
            for item in list_activated_domain_record_types(
                app_home=profile.home, plugin_source_roots=profile.source_roots
            )
            if item.declaration.record_type_id == record_type
        )
        values = {
            "app_home": profile.home,
            "plugin_source_roots": profile.source_roots,
            "declaring_plugin_id": record.declaring_plugin_id,
            "record_type_id": record_type,
            "declaration_digest": record.declaration_digest,
        }
        page = query_domain_records(**values, limit=50, cursor=None)
        self.assertIsNone(page.next_cursor)
        return [
            read_domain_record(**values, record_id=item.record_id).document for item in page.records
        ]

    def _consents(self):
        profile = self.f.owner.profile
        return list_remembered_tool_consents(
            storage_provider=sqlite_storage_provider(profile.home),
            profile_id=profile.record.preset_id,
        )["approvals"]

    def test_one_choice_covers_schema_then_distinct_writes_with_fresh_approvals(self):
        self._run(
            [
                ("crm_dml", {"operation": "schema"}),
                ("crm_dml", contact("First permitted contact")),
                ("crm_dml", contact("Second permitted contact")),
            ],
            ["conversation"],
        )
        self.assertEqual(
            {item["full_name"] for item in self._records()},
            {"First permitted contact", "Second permitted contact"},
        )
        events = self.f.owner.harness.events.list_events()
        consent = [
            event.payload["record"]
            for event in events
            if event.event_type == REMEMBERED_TOOL_APPROVAL_EVENT
        ]
        self.assertEqual(len(consent), 1)
        self.assertEqual(consent[0]["schema_id"], TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA)
        self.assertEqual(consent[0]["scope"], "conversation")
        self.assertEqual(consent[0]["conversation_id"], self.f.turn.conversation_id)
        self.assertIsNone(self._consents()[0]["connection_binding_digest"])
        derived = [
            event.payload["record"]
            for event in events
            if event.event_type == "kernel.agent_tool.operation_approval.transitioned"
            and event.payload["record"]["schema_id"]
            == TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID
        ]
        self.assertEqual([item["state"] for item in derived], ["approved", "consumed"] * 2)
        self.assertEqual(len({item["approval_id"] for item in derived}), 2)
        self.assertEqual(len({item["canonical_request_digest"] for item in derived}), 2)
        self.assertTrue(
            all(item["remembered_approval_id"] == consent[0]["consent_id"] for item in derived)
        )
        self.assertTrue(all(item["presenter_decision_proof_digest"] is None for item in derived))
        created = [event for event in events if event.event_type == "crm.contact.created"]
        self.assertEqual(len(created), 2)
        self.assertTrue(
            all(
                event.actor_id == self.f.owner.profile.record.document.agent_provider_plugin_id
                for event in created
            )
        )

    def test_later_run_reuses_only_the_exact_conversation_and_tool(self):
        first, _ = self._run([("crm_dml", {"operation": "schema"})], ["conversation"])
        conversation = self.f.turn.conversation_id
        self._next_turn()
        self.assertEqual(self.f.turn.conversation_id, conversation)
        second, displays = self._run(
            [
                ("crm_dml", contact("Allowed in original conversation")),
                (
                    "erp_dml",
                    {
                        "operation": "insert",
                        "record_type_id": "erp.warehouse.v1",
                        "document": {
                            "name": "Must not create",
                            "warehouse_code": "DENIED",
                            "status": "active",
                        },
                    },
                ),
            ],
            ["deny"],
        )
        self.assertNotEqual(first.run_id, second.run_id)
        self.assertEqual(len(displays), 1)
        self.assertIn(self.bindings["erp_dml"].payload["capability_name"].encode(), displays[0])
        self.assertEqual(len(self._records()), 1)
        self.assertEqual(self._records("erp.warehouse.v1"), [])
        self._next_turn(same_conversation=False)
        self.assertNotEqual(self.f.turn.conversation_id, conversation)
        _, displays = self._run([("crm_dml", contact("Must not cross conversations"))], ["deny"])
        self.assertEqual(len(displays), 1)
        self.assertEqual(
            [item["full_name"] for item in self._records()], ["Allowed in original conversation"]
        )
        self.assertEqual(len(self._consents()), 1)

    def test_revocation_between_calls_requires_a_new_choice_without_replaying_the_write(self):
        def revoke_after_first_call(call):
            if call != 2:
                return
            (record,) = self._consents()
            profile = self.f.owner.profile
            revoked = revoke_remembered_tool_consent(
                storage_provider=sqlite_storage_provider(profile.home),
                profile_id=profile.record.preset_id,
                consent_id=record["consent_id"],
                expected_revision=record["revision"],
                command_origin="local.cli",
            )
            self.assertEqual(revoked["state"], "revoked")

        _, displays = self._run(
            [
                ("crm_dml", contact("Before revocation")),
                ("crm_dml", contact("Must not create after revocation")),
            ],
            ["conversation", "deny"],
            before_model=revoke_after_first_call,
        )
        self.assertEqual(len(displays), 2)
        self.assertEqual([item["full_name"] for item in self._records()], ["Before revocation"])
        self.assertEqual([record["state"] for record in self._consents()], ["revoked"])
