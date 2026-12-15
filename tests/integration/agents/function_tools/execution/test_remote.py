"""Real model -> MCP -> model, with fixture outer consent and operation presentation.

The gateway, scope admission, grants, proposal custody and journals are actual
host implementations. Outer Run consent and presenter proof are explicit test
seams; this is not the complete conversation or OAuth composition.
"""

from __future__ import annotations

import copy
import json
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolLeafScope,
    FunctionToolRunAdmission,
    FunctionToolRuntimeEvidence,
)
from branespace.app.services.agents.tools.execution.custody import (
    RunToolCustody,
    ToolCustodyError,
)
from branespace.app.services.agents.tools.execution.local import (
    LocalFunctionToolExecutor,
    LocalToolSettlement,
    ToolInvocationOutcomeUnknown,
)
from branespace.app.services.agents.tools.execution.model import (
    _BoundFunctionToolModel,
)
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.app.services.agents.tools.preparation.tools import (
    resolve_typed_tool_projection,
)
from branespace.app.services.governance.connections.execution.tools import (
    RemoteFunctionToolExecutor,
    RemoteToolExecutionUnavailable,
    RemoteToolSettlementUnavailable,
)
from branespace.app.services.governance.connections.network.policy import (
    RemoteNetworkPolicyUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_operation_approvals import (
    SQLiteToolOperationApprovalStore,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.declarations.bindings import CONNECTION_COMMITMENT_FIELDS
from branespace.kernel.domain.tools.agent.execution.operations import RunToolLimits
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.tools.agent.test_run_approvals import DIGEST, approval_payload
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as remote_fixture,
)
from tests.integration.agents.function_tools.execution import test_model_moves as model_fixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class RemoteFunctionToolExecutionTests(unittest.TestCase):
    def setUp(
        self,
        *,
        remote_only=False,
        worker_initializer=None,
        session_initializer=None,
        static_bearer=False,
        base=None,
        selected_storage=False,
        run_minutes=2,
    ):
        self.base = base
        if self.base is None:
            self.base = remote_fixture.RemoteFunctionToolPreparationTests()
            self.addCleanup(self.base.doCleanups)
            self.base.setUp(remote_only=remote_only, static_bearer=static_bearer)
        h = self.harness = self.base.harness
        prepared = prepare_function_tool_profile(**self.base.arguments())
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(self, h)
        h.binding = prepared.bind_memory_disabled(computer=computer)
        h.document, h.prepared_model = prepared.record.document, prepared.agent.model
        h.bindings, h.scope = h.document.function_tool_bindings, h.prepared_model.authority_scope
        # Remote preparation publishes a new mounted generation. Bind execution
        # to that generation's selected owner, never the replaced fixture root.
        h.run_storage.close()
        h.run_storage = RunStorage(
            prepared.agent.generation._publication_metadata.storage_provider, h.history
        )
        self.addCleanup(h.run_storage.close)
        if session_initializer is not None:
            h.claim = session_initializer(
                home=h.home,
                binding=h.binding,
                computer=computer,
                storage_provider=h.run_storage.provider,
            )
            h.job, h.run = h.claim.job, h.claim.run
        runtime = prepared.agent.generation
        activated = next(
            item
            for item in runtime.activated_manifest_digests
            if item.plugin_id == "ai.branespace.provider.mcp"
        )
        path = h.root / "provider.mcp" / "plugin.json"
        manifest = PluginManifest.from_mapping(json.loads(path.read_text()))
        gateway = ActivatedPluginManifest(
            plugin_id=manifest.id,
            manifest=manifest,
            name=manifest.name,
            version=manifest.version,
            manifest_path=path,
            manifest_digest=activated.manifest_digest,
            runtime_artifact_revision=activated.runtime_artifact_revision,
        )
        h.evidence = FunctionToolRuntimeEvidence(
            runtime, (*h.evidence.activated_manifests, gateway)
        )
        self.leaves = (
            *(() if remote_only else (h.leaf,)),
            *(
                FunctionToolLeafScope(item.authority_scope.schema_id, item.authority_scope.payload)
                for item in prepared.remote_tools
            ),
        )
        if worker_initializer is not None:
            h.worker = worker_initializer(h, prepared, computer)
        self.persistence = dict(storage=h.run_storage, expected_history=h.history)
        h.admission = FunctionToolRunAdmission(
            **self.persistence,
            binding=h.binding,
            job_id=h.job.id,
            run_id=h.run.id,
            worker_generation=h.worker,
            leaf_scopes=self.leaves,
            read_initial_boundary=h.current_boundary,
            read_current_boundary=h.current_boundary,
            remote_tools=prepared.remote_tools,
        )
        self.addCleanup(h.admission.close)
        if remote_only:
            self.profile_grants = FunctionToolProfileAuthority(profile=prepared, computer=computer)
            self.addCleanup(self.profile_grants.close)
            inspection = self.profile_grants.inspect()
            self.profile_grants.authorize_all(
                grant_requirements_snapshot_id=inspection.grant_requirements_snapshot_id,
                expected_preset_revision=inspection.preset_revision,
                idempotency_key=str(uuid4()),
                command_origin="local.cli",
            )
        with h.transactions.transaction() as scope:
            if not remote_only:
                self.grant("model.infer", h.scope, scope=scope)
                self.grant("model.infer", h.admission.context_egress_scope, scope=scope)
                for index, leaf in enumerate(self.leaves):
                    self.grant(
                        h.bindings.bindings[index].payload["capability_name"], leaf, scope=scope
                    )
                    self.grant(
                        "agent.run.tool_use", h.admission.agent_use_scopes[index], scope=scope
                    )
        with h.run_storage.write("fixture_remote_requirements") as phase:
            h.requirements = h.admission.derive_requirements(scope=phase.scope, phase=phase)
        h.now = datetime.now(UTC).replace(microsecond=0)
        h.deadline = (h.now + timedelta(minutes=run_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        h.custody = RunToolCustody(
            bindings=h.bindings,
            run_id=h.run.id,
            worker_generation=h.worker,
            model_scope=h.scope,
            tool_scopes=h.admission.agent_use_scopes,
            expires_at=h.deadline,
        )
        self.addCleanup(h.custody.close)
        h.identity = replace(
            h.identity,
            worker_generation_id=h.worker,
            binding_digest=h.binding.digest,
            model_authority_scope_schema_id=h.scope.schema_id,
            model_authority_scope_digest=h.scope.digest,
            **(
                {
                    "job_id": h.claim.job.id,
                    "run_id": h.claim.run.id,
                    "invocation_id": h.claim.job.payload["invocation_id"],
                    "authority_scope_schema_id": h.claim.authority_scope.payload["schema_id"],
                    "authority_scope_digest": h.claim.authority_scope.digest,
                    "delegation_id": h.claim.delegation.delegation_id,
                    "delegation_scope_digest": h.claim.delegation.delegation_scope_digest,
                }
                if h.claim is not None
                else {}
            ),
        )
        model_arguments = h.bound_arguments()
        model_arguments.update(self.persistence, configured_profile=prepared)
        h.bound = _BoundFunctionToolModel(**model_arguments)
        with h.bound._storage.read("test.run.initialize") as phase:
            h.moves = FunctionToolModelMoves(
                phase=phase,
                bound=h.bound,
                deadline=h.deadline,
                utc_now=lambda: h.now,
            )
        self.addCleanup(h.moves.close)

    def grant(self, capability, authority, *, scope):
        h = self.harness
        risk = (
            "critical"
            if capability in ("agent.run.tool_use", "mcp.tool.invoke")
            else "high"
            if capability == "model.infer"
            else "low"
        )
        key = dict(
            caller_plugin_id=model_fixture.AGENT_PLUGIN,
            capability_name=capability,
            risk_class=RiskClass(risk),
            authority_scope_schema_id=authority.schema_id,
            authority_scope_digest=authority.digest,
        )
        service = ScopedPermissionGrantService(
            grants=h.grants, events=h.events, transactions=h.transactions
        )
        # The older outer fixture seeds projections directly. Replace any such
        # fixture grant through the actual canonical service for this lane.
        if h.grants.get(**key) is not None:
            service.revoke_in_current_transaction(
                scope=scope, **key, actor_id="local.node.operator"
            )
        return service.grant_in_current_transaction(
            scope=scope, **key, authority_scope=authority.payload, actor_id="local.node.operator"
        )

    def proposal(self, index=1, *, prepare_approval=True, arguments=None):
        h = self.harness
        binding = h.bindings.bindings[index]
        arguments = (
            arguments
            if arguments is not None
            else (
                {"message": "private-mcp-argument"}
                if binding.payload["source_class"] == "remote_mcp"
                else {"document_id": "private-typed-argument"}
            )
        )
        h.set_response(
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": binding.definition.payload["tool_alias"],
                    "arguments_json": json.dumps(arguments),
                },
            }
        )
        source = h.invoke()
        call_id = str(uuid4())
        proposal = h.custody.admit_proposal(
            source_model_move_id=source.move.id,
            model_call_id=call_id,
            **source.response.payload["proposal"],
        )
        raw = approval_payload()
        raw.update(
            approval_id=str(uuid4()),
            challenge_id=str(uuid4()),
            nonce=str(uuid4()),
            job_id=h.job.id,
            run_id=h.run.id,
            worker_generation=h.worker,
            source_model_move_id=source.move.id,
            proposal_id=call_id,
            saved_profile_tool_binding_set_digest=h.bindings.digest,
            saved_profile_tool_binding_digest=binding.digest,
            agent_use_scope_digest=h.admission.agent_use_scopes[index].digest,
            leaf_scope_schema_id=self.leaves[index].schema_id,
            leaf_scope_digest=self.leaves[index].digest,
            leaf_consumer_requirement_digest=h.requirements[index].digest,
            provider={key: binding.payload[key] for key in raw["provider"]},
            destination_model={
                "provider_id": h.identity.model_provider_id,
                "provider_plugin_id": h.identity.model_provider_plugin_id,
                "model_id": h.identity.model_id,
                "authority_scope_schema_id": h.scope.schema_id,
                "authority_scope_digest": h.scope.digest,
            },
            source_class=binding.payload["source_class"],
            authentication_class=binding.payload["authentication_class"],
            **{key: binding.payload[key] for key in CONNECTION_COMMITMENT_FIELDS},
            endpoint_digest=binding.payload["endpoint_digest"],
            canonical_request_digest=binding.request_commitment(arguments),
            effect_class=binding.payload["effective_policy"]["effect_floor"],
            data_egress_class=binding.payload["effective_policy"]["data_egress_floor"],
            issued_at=h.now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            deadline=h.deadline,
        )
        prepared = ToolOperationApproval(raw)
        approved = prepared.transition(
            "approved",
            expected_revision=1,
            now=raw["issued_at"],
            presenter_decision_proof_digest=DIGEST,
        )
        approvals = SQLiteToolOperationApprovalStore(h.connection, transactions=h.transactions)
        if prepare_approval:
            with h.transactions.transaction() as scope:
                approvals.create_prepared(scope=scope, approval=prepared)
                approvals.compare_and_set(
                    scope=scope,
                    expected=prepared,
                    replacement=approved,
                    transitioned_at=raw["issued_at"],
                )
        self.journal = FunctionToolInvocationJournal(
            **self.persistence,
            bindings=h.bindings,
            limits=RunToolLimits.from_bindings(
                h.bindings, issued_at=raw["issued_at"], deadline=h.deadline
            ),
            run_id=h.run.id,
            worker_generation=h.worker,
            requirements=h.requirements,
            agent_use_scopes=h.admission.agent_use_scopes,
            leaf_scopes=tuple((item.schema_id, item.digest) for item in self.leaves),
            model_scope=h.scope,
            require_current=h.admission.require_current,
            **({"utc_now": lambda: h.now} if not prepare_approval else {}),
        )
        self.addCleanup(self.journal.close)
        if binding.payload["source_class"] == "remote_mcp":
            self.executor = RemoteFunctionToolExecutor(
                admission=h.admission, journal=self.journal, custody=h.custody
            )
        else:
            resolved = resolve_typed_tool_projection(
                h.evidence.runtime, projection_id=binding.payload["projection_id"]
            )
            self.executor = LocalFunctionToolExecutor(
                bindings=h.bindings,
                journal=self.journal,
                custody=h.custody,
                prepared=((resolved, lambda response: LocalToolSettlement("succeeded")),),
            )
        self.addCleanup(self.executor.close)
        self.approved = approved
        return dict(
            proposal=proposal.handle,
            tool=proposal.tool,
            arguments=proposal.arguments,
            **({"approval": approved} if prepare_approval else {}),
        )

    def test_actual_model_gateway_and_model_share_exact_durable_moves_without_private_receipts(
        self,
    ):
        command = self.proposal()
        h = self.harness

        def behavior(body, _):
            self.assertEqual(body["method"], "tools/call")
            self.assertEqual(body["params"]["name"], "second")
            self.assertEqual(body["params"]["arguments"], {"message": "private-mcp-argument"})
            # This separate connection proves the marker committed before bytes arrived.
            with closing(connect_readonly_database(database_path(h.home))) as database:
                events = SQLiteEventStore(database).list_events_by_type(
                    event_types=("kernel.agent_tool.invocation.dispatch_started",)
                )
                self.assertEqual(len(events), 1)
                current = SQLiteToolInvocationStore(
                    database, transactions=SQLiteUnitOfWork(database)
                ).get(events[0].payload["invocation_id"])
            self.assertIsNotNone(current.dispatch)
            self.assertIsNone(current.settlement)
            return reply(
                body,
                {
                    "content": [{"type": "text", "text": "private-mcp-result"}],
                    "structuredContent": {"answer": 42},
                },
            )

        with fault_server(self.base.http, behavior) as seen:
            result = self.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual(result.observation.payload["effect_certainty"], "confirmed")
        h.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "Finished",
                "stop_reason": "complete",
            }
        )
        h.invoke()
        moves = h.store.list_moves_for_run(h.run.id)
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(item.state is MoveState.COMPLETED for item in moves))
        self.assertEqual(len(h.requests()), 2)
        exchange = h.requests()[-1]["tool_exchange"]
        self.assertEqual(exchange[-1]["text_content"], "private-mcp-result")
        self.assertEqual(exchange[-1]["canonical_json_content"], '{"answer":42}')
        durable = repr(h.events.list_events())
        for private in (
            "private-mcp-argument",
            "private-mcp-result",
            "arguments_canonical_json",
            "https://mcp.example",
        ):
            # Connection lifecycle facts contain the non-secret endpoint; tool facts do not.
            facts = repr(
                h.events.list_events_by_type(
                    event_types=(
                        "kernel.agent_tool.invocation.reserved",
                        "kernel.agent_tool.invocation.dispatch_started",
                        "kernel.agent_tool.invocation.settled",
                    )
                )
            )
            self.assertNotIn(private, facts)
        self.assertNotIn("private-mcp-result", durable)

    def revoke(self, capability="mcp.tool.invoke", authority=None):
        h = self.harness
        authority = authority or self.leaves[1]
        service = ScopedPermissionGrantService(
            grants=h.grants, events=h.events, transactions=h.transactions
        )
        return service.revoke(
            caller_plugin_id=model_fixture.AGENT_PLUGIN,
            capability_name=capability,
            risk_class=RiskClass.HIGH if capability == "model.infer" else RiskClass.CRITICAL,
            authority_scope_schema_id=authority.schema_id,
            authority_scope_digest=authority.digest,
            actor_id="local.node.operator",
        )

    def invocation(self):
        h = self.harness
        events = h.events.list_events_by_type(
            event_types=("kernel.agent_tool.invocation.reserved",)
        )
        self.assertEqual(len(events), 1)
        return SQLiteToolInvocationStore(h.connection, transactions=h.transactions).get(
            events[0].payload["invocation_id"]
        )

    def assert_unknown_prefix(self, command):
        h = self.harness
        record = self.invocation()
        self.assertIsNotNone(record.dispatch)
        self.assertIsNone(record.settlement)
        self.assertIs(h.store.list_moves_for_run(h.run.id)[-1].state, MoveState.RUNNING)
        self.assertIs(h.store.get_run(h.run.id).state, RunState.RUNNING)
        self.assertIs(h.store.get_job(h.job.id).state, JobState.RUNNING)
        with self.assertRaises(ToolCustodyError):
            h.custody.transcript_handle()
        with self.assertRaises(RemoteToolExecutionUnavailable):
            self.executor.invoke(**command)

    def test_lost_marker_ack_keeps_dispatched_prefix_even_when_no_request_was_sent(self):
        command = self.proposal()
        read = self.journal._read_record
        lost = False

        def lose_ack(identity, *, phase=None):
            nonlocal lost
            value = read(identity, phase=phase)
            if not lost and value and value.dispatch is not None and phase is None:
                lost = True
                return None
            return value

        with (
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            patch.object(self.journal, "_read_record", side_effect=lose_ack),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.executor.invoke(**command)
        self.assertTrue(lost)
        self.assertEqual(seen, [])
        self.assert_unknown_prefix(command)

    def test_correlated_remote_error_never_claims_no_effect_or_retries(self):
        command = self.proposal()
        with (
            self.assertLogs(
                "branespace.app.services.agents.runs.sequential.preparation.session.diagnostics",
                level="WARNING",
            ) as logs,
            fault_server(
                self.base.http,
                lambda body, _: reply(
                    body,
                    {
                        "isError": True,
                        "content": [{"type": "text", "text": "private-partial-error"}],
                    },
                ),
            ) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertIn("tool_response_code=tool_failed", "\n".join(logs.output))
        self.assertNotIn("private-partial-error", "\n".join(logs.output))
        self.assert_unknown_prefix(command)
        self.assertNotIn("private-partial-error", repr(self.harness.events.list_events()))

    def test_revocation_at_marker_proves_no_dispatch_and_allows_a_final_model_response(self):
        command = self.proposal()
        mark = self.journal.mark_dispatch_started

        def revoke_before_mark(seal):
            self.revoke()
            return mark(seal)

        with (
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            patch.object(self.journal, "mark_dispatch_started", side_effect=revoke_before_mark),
        ):
            result = self.executor.invoke(**command)
        self.assertEqual(seen, [])
        self.assertEqual(result.observation.payload["settlement"], "failed")
        self.assertEqual(result.observation.payload["effect_certainty"], "no_effect")
        self.assertEqual(result.observation.payload["recovery"], "tool_disabled_for_run")
        record = self.invocation()
        self.assertIsNone(record.dispatch)
        self.assertIsNotNone(record.settlement)
        h = self.harness
        h.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "Access was revoked.",
                "stop_reason": "complete",
            }
        )
        h.invoke()
        self.assertEqual(len(h.requests()), 2)
        self.assertEqual(h.requests()[-1]["tool_exchange"][-1]["effect_certainty"], "no_effect")

    def test_model_revocation_after_remote_response_prevents_admission_and_model_disclosure(self):
        command = self.proposal()
        original = self.executor._response

        def revoke_after_response(*args):
            response = original(*args)
            self.revoke("model.infer", self.harness.scope)
            return response

        with (
            fault_server(
                self.base.http,
                lambda body, _: reply(
                    body, {"content": [{"type": "text", "text": "private-revoked-result"}]}
                ),
            ) as seen,
            patch.object(self.executor, "_response", side_effect=revoke_after_response),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assert_unknown_prefix(command)
        self.assertEqual(len(self.harness.requests()), 1)
        self.assertNotIn("private-revoked-result", repr(self.harness.events.list_events()))

    def test_post_response_deadline_reports_phase_and_preserves_unknown(self):
        command = self.proposal()
        original = self.executor._response

        def expire_after_response(*args):
            result = original(*args)
            self.executor._live._cutoff = 0
            return result

        with (
            fault_server(
                self.base.http,
                lambda body, _: reply(
                    body, {"content": [{"type": "text", "text": "private-secret-result"}]}
                ),
            ) as seen,
            patch.object(self.executor, "_response", side_effect=expire_after_response),
            self.assertLogs(
                "branespace.app.services.agents.runs.sequential.preparation.session.diagnostics",
                level="WARNING",
            ) as captured,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assert_unknown_prefix(command)
        message = " ".join(captured.output)
        self.assertIn("tool_phase=settlement_currentness", message)
        self.assertIn("provider_returned=true", message)
        self.assertIn("provider_call_inclusive_seconds=", message)
        self.assertIn("app.services.governance.connections.execution.tools:", message)
        self.assertNotIn("private-secret-result", message)
        self.assertNotIn("private-mcp-argument", message)
        self.assertNotIn("mcp.example", message)

    def test_pre_provider_failure_reports_phase_and_preserves_no_dispatch(self):
        command = self.proposal()
        with (
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            patch.object(
                self.executor._network, "prepare", side_effect=ValueError("private endpoint")
            ),
            self.assertLogs(
                "branespace.app.services.agents.runs.sequential.preparation.session.diagnostics",
                level="WARNING",
            ) as captured,
        ):
            result = self.executor.invoke(**command)
        self.assertEqual(seen, [])
        self.assertEqual(result.observation.payload["effect_certainty"], "no_effect")
        self.assertIsNone(self.invocation().dispatch)
        message = " ".join(captured.output)
        self.assertIn("tool_phase=provider_admission", message)
        self.assertIn("provider_returned=false", message)
        self.assertNotIn("private endpoint", message)

    def test_diagnostic_observer_failure_preserves_unknown_without_replay(self):
        command = self.proposal()
        with (
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            patch.object(self.executor, "_response", side_effect=ValueError("private result")),
            patch(
                "branespace.app.services.governance.connections.execution.tools.report_run_failure",
                side_effect=RuntimeError("private observer failure"),
            ) as observer,
            patch(
                "branespace.app.services.governance.connections.execution.tools.diagnostic_monotonic",
                return_value=None,
            ),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertEqual(observer.call_count, 1)
        self.assert_unknown_prefix(command)

    def test_no_dispatch_settlement_failure_reports_original_database_cause(self):
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        command = self.proposal()
        with (
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            patch.object(
                self.base.http, "prepare_endpoint", side_effect=ValueError("private host")
            ),
            patch.object(
                self.journal, "settle", side_effect=TransactionAdmissionBusy("private database")
            ),
            self.assertLogs(
                "branespace.app.services.agents.runs.sequential.preparation.session.diagnostics",
                level="WARNING",
            ) as captured,
            self.assertRaises(RemoteToolSettlementUnavailable),
        ):
            self.executor.invoke(**command)
        self.assertEqual(seen, [])
        self.assertIsNone(self.invocation().dispatch)
        self.assertIsNone(self.invocation().settlement)
        message = " ".join(captured.output)
        self.assertIn("tool_phase=settlement", message)
        self.assertIn("database_errors=storage_admission_busy", message)
        self.assertNotIn("private", message)

    def test_host_destination_change_before_marker_settles_only_proven_no_effect(self):
        command = self.proposal()
        with (
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            patch.object(
                self.executor._network,
                "require_current",
                side_effect=RemoteNetworkPolicyUnavailable,
            ),
        ):
            result = self.executor.invoke(**command)
        self.assertEqual(seen, [])
        self.assertEqual(result.observation.payload["effect_certainty"], "no_effect")
        self.assertIsNone(self.invocation().dispatch)

    def test_successful_response_with_lost_settlement_ack_is_not_released_or_replayed(self):
        command = self.proposal()
        h = self.harness
        read = self.journal._read_record

        def lose_ack(identity, *, phase=None):
            value = read(identity, phase=phase)
            return None if value and value.settlement is not None and phase is None else value

        with (
            fault_server(
                self.base.http,
                lambda body, _: reply(
                    body, {"content": [{"type": "text", "text": "private-unacknowledged-result"}]}
                ),
            ) as seen,
            patch.object(self.journal, "_read_record", side_effect=lose_ack),
            self.assertRaises(RemoteToolSettlementUnavailable),
        ):
            self.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.invocation().settlement["settlement"], "succeeded")
        self.assertIs(h.store.list_moves_for_run(h.run.id)[-1].state, MoveState.COMPLETED)
        with self.assertRaises(ToolCustodyError):
            h.custody.transcript_handle()
        with self.assertRaises(RemoteToolExecutionUnavailable):
            self.executor.invoke(**command)
        self.assertEqual(len(h.requests()), 1)

    def test_actual_context_is_affine_nonserializable_and_closed_on_provider_return(self):
        command = self.proposal()
        gateway = next(
            item.handler
            for item in self.harness.evidence.runtime.provider_handlers
            if item.capability_name == "mcp.tool.invoke"
        ).__wrapped__.__globals__
        operation = gateway["_Operation"]
        contexts = []

        def capture(context, commitment):
            contexts.append(context)
            for clone in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(TypeError):
                    clone(context)
            with (
                ThreadPoolExecutor(max_workers=1) as pool,
                self.assertRaises(RemoteToolExecutionUnavailable),
            ):
                pool.submit(context.require_arguments_schema).result(timeout=2)
            return operation(context, commitment)

        with (
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            patch.dict(gateway, {"_Operation": capture}),
        ):
            self.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        (context,) = contexts
        for action in (
            lambda: context.endpoint_projection,
            context.require_arguments_schema,
            lambda: context.mark_dispatch_started(
                self.approved.payload["canonical_request_digest"]
            ),
            lambda: context.require_secret("bearer_token"),
            context.require_oauth_access_token,
            lambda: context.admit_bearer_response(b"private"),
        ):
            with self.assertRaises(RemoteToolExecutionUnavailable):
                action()

    def test_typed_selection_in_a_mixed_profile_keeps_its_existing_local_executor(self):
        command = self.proposal(index=0)
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("Typed tool used MCP networking")
        ):
            result = self.executor.invoke(**command)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual(result.observation.payload["effect_certainty"], "no_effect")
        self.assertEqual(self.invocation().settlement["settlement"], "succeeded")


class OAuthRemoteCustodyClosureTests(unittest.TestCase):
    """Actual callback cleanup releases credential use, never uncertain effects."""

    def prepare(self, *, selected_storage=False):
        from tests.integration.agents.function_tools.execution import (
            test_oauth_remote_execution as oauth,
        )

        self.fixture = oauth.OAuthRemoteToolExecutionTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.prepare(selected_storage=selected_storage)
        self.f, self.h, self.oauth = self.fixture.f, self.fixture.h, self.fixture.base
        return self.f.proposal(index=0)

    def closures(self):
        return self.h.events.list_events_by_type(
            event_types=("kernel.agent_tool.invocation.custody_closed",)
        )

    def require_held_without_closure(self):
        from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
            OAuthResourceUseUnavailable,
        )

        self.assertEqual(self.closures(), ())
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.oauth.check_use()

    def require_closed_without_settlement(self, command):
        self.f.assert_unknown_prefix(command)
        current = self.f.invocation()
        events = self.closures()
        self.assertEqual(len(events), 1)
        (event,) = events
        self.assertEqual(
            event.payload["invocation_id"], current.reservation.payload["invocation_id"]
        )
        self.assertEqual(event.payload["receipt_record"]["closure_method"], "provider_call_ended")
        self.oauth.check_use()
        self.oauth.check_use(recipient=True)
        self.f.executor.close()
        self.assertEqual(self.closures(), (event,))
        self.assertEqual(self.f.invocation(), current)
        self.assertEqual(len(self.h.requests()), 1)

    def test_actual_unknown_callback_exit_releases_only_credential_use(self):
        command = self.prepare()
        captured = []
        read = self.oauth.gateway["wire"].read_response

        def read_while_active(*args):
            context = self.f.executor._live
            self.assertTrue(context._provider_open)
            self.require_held_without_closure()
            captured.append(context)
            return read(*args)

        with (
            fault_server(
                self.oauth.http, lambda body, _: (200, "application/json", b'{"jsonrpc":', [])
            ) as seen,
            patch.object(
                self.oauth.gateway["wire"], "read_response", side_effect=read_while_active
            ),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        (context,) = captured
        self.assertFalse(context._open or context._provider_open)
        self.assertFalse(context._bearer._open)
        self.require_closed_without_settlement(command)
        self.assertEqual(len(seen), 1)

    def _active_callback_cannot_release(self, stop):
        command = self.prepare()
        read = self.oauth.gateway["wire"].read_response
        stopped = []

        def read_after_stop(*args):
            context = self.f.executor._live
            self.assertTrue(context._provider_open)
            stop(context)
            with self.assertRaises(RemoteToolExecutionUnavailable):
                context.require_arguments_schema()
            self.require_held_without_closure()
            stopped.append(True)
            return read(*args)

        with (
            fault_server(self.oauth.http, lambda body, _: reply(body, {"content": []})) as seen,
            patch.object(self.oauth.gateway["wire"], "read_response", side_effect=read_after_stop),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(stopped, [True])
        self.assertEqual(len(seen), 1)
        self.require_closed_without_settlement(command)

    def test_cancellation_does_not_release_credential_use_inside_active_callback(self):
        self._active_callback_cannot_release(lambda context: context._owner.close())

    def test_expired_deadline_does_not_release_credential_use_inside_active_callback(self):
        # Expire only this context's existing monotonic fence, not global clocks.
        self._active_callback_cannot_release(lambda context: setattr(context, "_cutoff", 0))

    def test_failed_bearer_cleanup_cannot_prove_credential_use_closed(self):
        from branespace.app.services.governance.secrets.mcp_bearer_response import (
            McpBearerResponseCustody,
        )

        command = self.prepare()
        read = self.oauth.gateway["wire"].read_response
        close = McpBearerResponseCustody.close
        captured = []

        def read_and_capture(*args):
            context = self.f.executor._live
            self.addCleanup(close, context._bearer)
            captured.append(context)
            return read(*args)

        with (
            fault_server(
                self.oauth.http, lambda body, _: (200, "application/json", b'{"jsonrpc":', [])
            ) as seen,
            patch.object(self.oauth.gateway["wire"], "read_response", side_effect=read_and_capture),
            patch.object(
                McpBearerResponseCustody,
                "close",
                side_effect=RuntimeError("fixture cleanup failed"),
            ) as attempted,
            patch(
                "branespace.app.services.governance.connections.execution.tools.logging.Logger.warning",
                side_effect=RuntimeError("fixture logging observer failed"),
            ) as logging_attempted,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertTrue(attempted.called)
        self.assertTrue(logging_attempted.called)
        self.assertEqual(len(captured), 1)
        self.assertEqual(len(seen), 1)
        self.require_held_without_closure()
        self.f.assert_unknown_prefix(command)

    def test_successful_settlement_does_not_add_redundant_custody_closure(self):
        command = self.prepare()
        with fault_server(
            self.oauth.http,
            lambda body, _: reply(body, {"content": [{"type": "text", "text": "fixture success"}]}),
        ) as seen:
            result = self.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertIsNotNone(self.f.invocation().settlement)
        self.oauth.check_use()
        self.f.executor.close()
        self.assertEqual(self.closures(), ())

    def test_reflection_without_durable_rejection_cannot_release_credential_use(self):
        from branespace.data_layer.sqlite.governance.authorizations import resource_use
        from tests.integration.agents.function_tools.execution.test_oauth_remote_execution import (
            TOKEN,
        )

        command = self.prepare()
        invalidate = resource_use.invalidate_tool_recipient
        attempted = []

        def reject_then_rollback(*args, **kwargs):
            context = self.f.executor._live
            self.assertTrue(context._reflection_blocked)
            receipt = invalidate(*args, **kwargs)
            attempted.append(receipt["invocation_id"])
            raise RuntimeError("fixture rejection write rolled back")

        with (
            fault_server(
                self.oauth.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": TOKEN}]}),
            ) as seen,
            patch.object(
                resource_use, "invalidate_tool_recipient", side_effect=reject_then_rollback
            ),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        current = self.f.invocation()
        invocation_id = current.reservation.payload["invocation_id"]
        self.assertEqual(attempted, [invocation_id])
        self.assertEqual(len(seen), 1)
        with self.assertRaises(resource_use.OAuthResourceUseUnavailable):
            resource_use.inspect_tool_recipient_rejection(
                self.h.connection, self.h.transactions, invocation_id
            )
        self.require_held_without_closure()
        self.f.assert_unknown_prefix(command)
        self.assertEqual(self.f.invocation(), current)
        self.assertNotIn(TOKEN, repr(self.h.requests()))
        self.assertNotIn(TOKEN, repr(self.h.events.list_events()))
