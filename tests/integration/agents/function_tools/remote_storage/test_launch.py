"""Conversation intake -> real worker/model/MCP/model -> committed Run.

Only human confirmation, synthetic model replies and the gateway's localhost
socket destination are fixture seams. The selected host composition is real.
"""

import json
import os
import subprocess
import sys
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.tools.execution.operations import FunctionToolInvocationJournal
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.governance.connections.execution.tools import (
    RemoteFunctionToolExecutor,
    _InvokeContext,
)
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.storage import test_live_owner as initial
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.execution import test_model_moves as model
from tests.integration.agents.function_tools.remote_storage import fixture
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)
from tests.support.agents.performance.timer import StageTimer
from tests.support.extensions.mcp_gateway import fault_server, reply

_CONFIRM = "branespace.app.services.agents.runs.function_tools.execution.cli_presenter._confirm_exact_cli_review"


class SelectedRemoteLaunchContract(fixture.RemoteExecutionFixture):
    authority = initial.LiveOwnerContract.authority
    command = initial.LiveOwnerContract.command
    arrange_intake = initial.LiveOwnerContract.arrange_intake
    prepare_context = initial.LiveOwnerContract.prepare_context
    prepare_owner = initial.LiveOwnerContract.prepare_owner

    def setup_launch(self, setup):
        case = fixture.test_preparation.FunctionToolProfilePreparationTests
        options = fixture.test_preparation.options_fixture
        with (
            patch.object(model, "WORKER_SOURCE", worker.WORKER_SOURCE),
            patch.object(
                options,
                "_install",
                with_context_install(options._install, expand_tool_result=False),
            ),
            patch.object(case, "harness", with_context_profile(case.harness)),
        ):
            setup(self)

    def prepare(self):
        return prepare_function_tool_profile(**self.arguments(), remote_catalog=self.discovery)

    def consume(self):
        owner = self.prepare_owner()
        with patch(initial._PRESENTER, return_value=True):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "initialized")
        self.launch_custody = result.custody
        self.addCleanup(result.custody.close)
        return result.custody

    def launch_remote(
        self,
        *,
        static=False,
        approve=True,
        response=None,
        on_review=None,
        catalog_tools=None,
        expected_reviews=1,
    ):
        self.arrange_profile(static=static, catalog_tools=catalog_tools)
        binding = self.profile.record.document.function_tool_bindings.bindings[0]
        self.source.set_response(
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": binding.definition.payload["tool_alias"],
                    "arguments_json": '{"message":"synthetic request"}',
                },
            }
        )
        reviews = []

        def confirm(review, **kwargs):
            reviews.append(review)
            self.assertEqual(review.approval.payload["source_class"], "remote_mcp")
            self.assertNotIn(fixture.TOKEN, review.rendering)
            if not approve:
                self.source.set_response(worker.FINAL)
            if on_review is not None:
                on_review(review)
            return approve

        def behavior(body, headers):
            self.assertEqual(body["method"], "tools/call")
            if static:
                self.assertEqual(headers["Authorization"], "Bearer " + fixture.TOKEN)
            self.source.set_response(worker.FINAL)
            if response is not None:
                return response(body, headers)
            return reply(body, {"content": [{"type": "text", "text": "private tool result"}]})

        custody = self.consume()
        with patch(_CONFIRM, confirm), fault_server(self.http, behavior) as seen:
            result = execute_function_tool_cli_launch(custody)
        self.assertTrue(custody._closed)
        self.assertEqual(len(reviews), expected_reviews)
        return result, seen

    def run_remote(self, *, static=False):
        result, seen = self.launch_remote(static=static)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.source.requests()), 2)
        self.assertEqual(
            self.source.requests()[-1]["tool_exchange"][-1]["text_content"], "private tool result"
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)
            moves = reader.runtime.list_moves_for_run(result.run_id)
            self.assertEqual([m.state for m in moves], [MoveState.COMPLETED] * 3)
            (record,) = reader.tool_invocations.list_for_run(result.run_id)
            self.assertEqual(record.settlement["settlement"], "succeeded")
            facts = repr(reader.events.list_events())
            self.assertNotIn("private tool result", facts)
            self.assertNotIn(fixture.TOKEN, facts)

    def test_real_public_remote_run_reaches_selected_terminal_publication(self):
        self.run_remote()

    def test_review_construction_owns_one_current_binding_observation(self):
        from branespace.app.services.agents.tools.authority.operation_approval import (
            FunctionToolOperationApprovals,
        )
        from branespace.app.services.governance.connections.catalog.bindings import (
            PreparedRemoteFunctionTool,
        )

        prepare = FunctionToolOperationApprovals.prepare
        render = FunctionToolOperationApprovals._render
        observe = PreparedRemoteFunctionTool._binding_observation
        observations, renderings = [], []
        preparing_review = False

        def observed(remote, **values):
            result = observe(remote, **values)
            observations.append(result)
            return result

        def rendered(owner, *args, **kwargs):
            before = len(observations)
            result = render(owner, *args, **kwargs)
            if preparing_review:
                renderings.append((before, len(observations)))
            return result

        def preparing(owner, **values):
            nonlocal preparing_review
            preparing_review = True
            try:
                with patch.object(PreparedRemoteFunctionTool, "_binding_observation", observed):
                    return prepare(owner, **values)
            finally:
                preparing_review = False

        with (
            patch.object(FunctionToolOperationApprovals, "prepare", preparing),
            patch.object(FunctionToolOperationApprovals, "_render", rendered),
        ):
            self.run_remote()
        # Construction owns one observation; the prepared review is checked
        # afresh before release. Neither check borrows an earlier observation.
        self.assertEqual(renderings[0], (0, 1))
        self.assertEqual(len(renderings), 2)
        self.assertTrue(all(after == before + 1 for before, after in renderings))

    def test_review_revalidation_uses_its_approval_transaction(self):
        from branespace.app.services.agents.tools.authority.operation_approval import (
            FunctionToolOperationApprovals,
        )
        from branespace.data_layer.common.transactions.connections import ConnectionOwner

        render, lease = FunctionToolOperationApprovals._render, ConnectionOwner.lease
        observations, acquisitions = [], []

        @contextmanager
        def acquired(owner, *args, **kwargs):
            acquisitions.append(owner)
            with lease(owner, *args, **kwargs) as connection:
                yield connection

        def rendered(owner, *args, **kwargs):
            phase = owner._journal._storage._phase
            if phase is None:
                return render(owner, *args, **kwargs)
            before = len(acquisitions)
            with patch.object(ConnectionOwner, "lease", acquired):
                result = render(owner, *args, **kwargs)
            observations.append((phase, len(acquisitions) - before))
            return result

        with patch.object(FunctionToolOperationApprovals, "_render", rendered):
            self.run_remote()
        self.assertTrue(observations)
        self.assertTrue(all(count == 0 for _, count in observations), observations)
        self.assertEqual(len({id(phase) for phase, _ in observations}), len(observations))

    def test_initialization_owns_the_saved_leaf_observation(self):
        from branespace.app.services.agents.runs.function_tools.execution import coordinator
        from branespace.data_layer.common.transactions.connections import ConnectionOwner

        initialize, lease = coordinator._callbacks, ConnectionOwner.lease
        acquisitions = []

        @contextmanager
        def observed(owner, *args, **kwargs):
            acquisitions.append(owner)
            with lease(owner, *args, **kwargs) as connection:
                yield connection

        def callbacks(*args, **kwargs):
            with patch.object(ConnectionOwner, "lease", observed):
                return initialize(*args, **kwargs)

        with patch.object(coordinator, "_callbacks", callbacks):
            self.run_remote()
        self.assertEqual(len(acquisitions), 1)

    def test_decision_observes_revocation_after_human_reentry_without_dispatch(self):
        def revoke(review):
            self.source.set_response(worker.FINAL)
            authority = self.profile.remote_tools[0].authority_scope
            with self.reopen().session() as writer:
                ScopedPermissionGrantService(
                    grants=writer.scoped_permissions, events=writer.events, transactions=writer
                ).revoke(
                    caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                    capability_name="mcp.tool.invoke",
                    risk_class=RiskClass.CRITICAL,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope_digest=authority.digest,
                    actor_id="fixture.operator",
                )

        result, seen = self.launch_remote(on_review=revoke)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(seen, [])
        self.assertEqual(len(self.source.requests()), 2)
        observation = self.source.requests()[-1]["tool_exchange"][-1]
        self.assertEqual(observation["diagnostic_code"], "binding_drifted")
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)
            moves = reader.runtime.list_moves_for_run(result.run_id)
            self.assertEqual([m.move_type for m in moves], ["agent.run.model_inference.v1"] * 2)
            self.assertEqual(reader.tool_invocations.list_for_run(result.run_id), ())
            (approval,) = reader.tool_approvals.list_for_run(result.run_id)
            self.assertEqual(approval.payload["state"], "invalidated")

    def _reject_initial_tool(self, change):
        from branespace.app.services.agents.runs.function_tools.execution import coordinator

        self.arrange_profile()
        custody = self.consume()
        initialize, changed = coordinator._callbacks, []

        def callbacks(resources, prepared, *args, **kwargs):
            change(prepared.profile.remote_tools[0])
            changed.append(True)
            return initialize(resources, prepared, *args, **kwargs)

        with patch.object(coordinator, "_callbacks", callbacks), patch(_CONFIRM) as confirm:
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(changed, [True])
        self.assertNotEqual(result.state, "succeeded")
        self.assertIsNone(result.response)
        self.assertEqual(self.source.requests(), [])
        confirm.assert_not_called()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(result.run_id), ())
            self.assertEqual(reader.tool_invocations.list_for_run(result.run_id), ())

    def test_initialization_rejects_expired_tool_before_model_disclosure(self):
        def expire(remote):
            cutoff = remote._cutoff_ns
            self.addCleanup(object.__setattr__, remote, "_cutoff_ns", cutoff)
            object.__setattr__(remote, "_cutoff_ns", 0)

        self._reject_initial_tool(expire)

    def test_initialization_rejects_revoked_tool_before_model_disclosure(self):
        def revoke(remote):
            authority = remote.authority_scope
            with self.reopen().session() as writer:
                ScopedPermissionGrantService(
                    grants=writer.scoped_permissions, events=writer.events, transactions=writer
                ).revoke(
                    caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                    capability_name="mcp.tool.invoke",
                    risk_class=RiskClass.CRITICAL,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope_digest=authority.digest,
                    actor_id="fixture.operator",
                )

        self._reject_initial_tool(revoke)

    def test_reporting_failure_preserves_unknown_execution_and_withholds_healthy_status(self):
        from branespace.app.server.features.operational_status import AppOperationalEndpoint

        with patch(
            "branespace.app.services.operational_failures.commands.service_for_session",
            side_effect=RuntimeError("synthetic private reporting failure"),
        ):
            result, seen = self.launch_remote(
                response=lambda body, _: reply(body, {"isError": True, "content": []})
            )
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertIsNone(result.response)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            (record,) = reader.tool_invocations.list_for_run(result.run_id)
            self.assertIsNotNone(record.dispatch)
            self.assertIsNone(record.settlement)
            self.assertEqual(reader.operational_failures.active_count(), 0)
            self.assertNotIn(
                "synthetic private reporting failure", repr(reader.events.list_events())
            )
        self.assertTrue((self.home / "operational-status-unavailable").is_file())
        endpoint = AppOperationalEndpoint(
            app_home=self.home,
            mounted_runtime=self.mounted,
            plugin_source_roots=(self.root,),
            storage_provider=self.reopen(),
        )
        with patch.object(self.http, "_open_connection") as opened:
            status = endpoint.status()
        self.assertEqual(status["mode"], "incomplete")
        self.assertFalse(status["reporting_coverage"]["acknowledged"])
        self.assertIsNone(status["reporting_coverage"]["acknowledgement_event_id"])
        # Startup reconstructs the missing report from the retained dispatch;
        # it does not resolve the operation or acknowledge the historical gap.
        self.assertEqual(status["unresolved_count"], 1)
        self.assertEqual([failure["status"] for failure in status["failures"]], ["outcome_unknown"])
        self.assertTrue((self.home / "operational-status-unavailable").is_file())
        opened.assert_not_called()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.tool_invocations.list_for_run(result.run_id), (record,))
            (failure,) = reader.operational_failures.list_active()
            self.assertEqual(failure.scope_id, record.reservation.payload["invocation_id"])
            self.assertEqual(failure.outcome, "outcome_unknown")

    def test_real_static_remote_run_keeps_credentials_out_of_worker_and_events(self):
        self.run_remote(static=True)
        self.assertNotIn(fixture.TOKEN, repr(self.source.requests()))

    def test_denial_finishes_without_remote_dispatch_or_invocation(self):
        result, seen = self.launch_remote(approve=False)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(seen, [])
        self.assertEqual(len(self.source.requests()), 2)
        observation = self.source.requests()[-1]["tool_exchange"][-1]
        self.assertEqual(observation["diagnostic_code"], "approval_denied")
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)
            moves = reader.runtime.list_moves_for_run(result.run_id)
            self.assertEqual([m.move_type for m in moves], ["agent.run.model_inference.v1"] * 2)
            self.assertEqual(reader.tool_invocations.list_for_run(result.run_id), ())

    def test_remote_error_keeps_unresolved_run_and_never_replays(self):
        result, seen = self.launch_remote(
            response=lambda body, _: reply(
                body,
                {"isError": True, "content": [{"type": "text", "text": "private partial error"}]},
            )
        )
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertIsNone(result.response)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.RUNNING)
            moves = reader.runtime.list_moves_for_run(result.run_id)
            self.assertEqual([m.state for m in moves], [MoveState.COMPLETED, MoveState.RUNNING])
            (record,) = reader.tool_invocations.list_for_run(result.run_id)
            self.assertIsNotNone(record.dispatch)
            self.assertIsNone(record.settlement)
            failure = reader.operational_failures.get_active(
                "mcp:" + record.reservation.payload["invocation_id"]
            )
            self.assertIsNotNone(failure)
            self.assertEqual(failure.observation.outcome, "outcome_unknown")
            self.assertNotIn("private partial error", repr(reader.events.list_events()))
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_launch(self.launch_custody)
        # Restart/status/recovery consumes the real worker's retained fact;
        # none of these operations can resume the model or remote invocation.
        from branespace.app.server.features.operational_status import AppOperationalEndpoint
        from tests.integration.substrate.operational.test_http_operational import (
            AUTHORIZATION,
            STATUS,
            _client,
        )

        endpoint = AppOperationalEndpoint(
            app_home=self.home,
            mounted_runtime=self.mounted,
            plugin_source_roots=(self.root,),
            storage_provider=self.reopen(),
        )
        with (
            patch.object(self.http, "_open_connection") as opened,
            _client(endpoint) as client,
        ):
            status = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(status.json()["unresolved_count"], 1)
            response = client.post(
                f"/api/v1/operational-failures/{failure.failure_id}/actions",
                headers=AUTHORIZATION,
                json=dict(
                    action_id="check_request_outcome",
                    expected_revision=failure.revision,
                    request_id=str(uuid4()),
                ),
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertFalse(response.json()["resolved"])
            opened.assert_not_called()
        self.assertEqual(len(self.source.requests()), 1)

    def test_revocation_after_settlement_blocks_next_model_disclosure(self):
        invoke = RemoteFunctionToolExecutor.invoke
        revoked = []

        def revoke_after(executor, **values):
            result = invoke(executor, **values)
            remote = self.profile.remote_tools[0]
            authority = remote.authority_scope
            with self.reopen().session() as writer:
                ScopedPermissionGrantService(
                    grants=writer.scoped_permissions, events=writer.events, transactions=writer
                ).revoke(
                    caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                    capability_name="mcp.tool.invoke",
                    risk_class=RiskClass.CRITICAL,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope_digest=authority.digest,
                    actor_id="fixture.operator",
                )
            revoked.append(True)
            return result

        with patch.object(RemoteFunctionToolExecutor, "invoke", revoke_after):
            result, seen = self.launch_remote()
        self.assertEqual(revoked, [True])
        self.assertNotEqual(result.state, "succeeded")
        self.assertIsNone(result.response)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            (record,) = reader.tool_invocations.list_for_run(result.run_id)
            self.assertEqual(record.settlement["settlement"], "succeeded")
            self.assertIs(record.move.state, MoveState.COMPLETED)
            self.assertEqual(len(reader.runtime.list_moves_for_run(result.run_id)), 2)


class SQLiteRemoteLaunchTests(SelectedRemoteLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_launch(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen

    def _static_revocation_during_vault_read(self, *, foreign=False):
        revoked = []

        def arm(_review):
            read = self.vault.read_secret
            selected = self.profile.agent.generation._publication_metadata.storage_provider
            authority = self.profile.remote_tools[0].authority_scope
            fields = dict(
                caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                capability_name="mcp.tool.invoke",
                risk_class=RiskClass.CRITICAL.value,
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id="fixture.operator",
            )

            def revoke(reference):
                self.assertEqual(selected.connection_owner.state().active, 0)
                self.assertEqual(self.provider.connection_owner.state().active, 0)
                value = read(reference)
                if foreign:
                    script = """import json,sys
from pathlib import Path
from tests.support.substrate.home import sqlite_storage_provider
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
home,fields=json.loads(sys.stdin.read())
with sqlite_storage_provider(Path(home)).session() as writer:
 result=ScopedPermissionGrantService(grants=writer.scoped_permissions,
  events=writer.events,transactions=writer).revoke(**fields)
 assert result.grant_found and not result.already_revoked
"""
                    generation = selected.local_changes.prompt_generation
                    subprocess.run(
                        [sys.executable, "-c", script],
                        input=json.dumps([str(self.home), fields]),
                        text=True,
                        check=True,
                        capture_output=True,
                        timeout=10,
                    )
                    self.assertEqual(selected.local_changes.prompt_generation, generation)
                else:
                    generation = selected.local_changes.prompt_generation
                    with selected.session() as writer:
                        result = ScopedPermissionGrantService(
                            grants=writer.scoped_permissions,
                            events=writer.events,
                            transactions=writer,
                        ).revoke(**fields)
                    self.assertTrue(result.grant_found)
                    self.assertFalse(result.already_revoked)
                    self.assertGreater(selected.local_changes.prompt_generation, generation)
                revoked.append(True)
                return value

            self.enterContext(patch.object(self.vault, "read_secret", revoke))

        timer = StageTimer()
        timer.watch(_InvokeContext.require_secret, kind="stage", label="static_credential_request")
        timer.watch(
            FunctionToolInvocationJournal._acquire_bearer_inputs,
            kind="count",
            label="composed_bearer",
        )
        with timer:
            result, seen = self.launch_remote(static=True, on_review=arm)
        self.assertEqual(
            sum(
                row["calls"]
                for row in timer.snapshot()["calls"]
                if row["stage"] == "static_credential_request"
                and row["boundary"] == "composed_bearer"
            ),
            1,
        )
        self.assertEqual(revoked, [True])
        self.assertEqual(self.vault.read_refs, [fixture.REFERENCE] * 2)
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertIsNone(result.response)
        self.assertEqual(seen, [])
        self.assertEqual(len(self.source.requests()), 1)
        self.assertNotIn(fixture.TOKEN, repr(self.source.requests()))

        def durable():
            with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                run = reader.runtime.get_run(result.run_id)
                records = reader.tool_invocations.list_for_run(result.run_id)
                moves = reader.runtime.list_moves_for_run(result.run_id)
                events = reader.events.list_events()
            return run, records, moves, events

        before = durable()
        run, (record,), moves, events = before
        self.assertIs(run.state, RunState.RUNNING)
        self.assertEqual([move.state for move in moves], [MoveState.COMPLETED, MoveState.RUNNING])
        self.assertIsNotNone(record.dispatch)
        self.assertIsNone(record.settlement)
        self.assertNotIn(fixture.TOKEN, repr(events))
        with (
            patch.object(
                self.http,
                "_open_connection",
                side_effect=AssertionError("retry transport forbidden"),
            ) as transport,
            self.assertRaises(RuntimeError),
        ):
            execute_function_tool_cli_launch(self.launch_custody)
        transport.assert_not_called()
        self.assertEqual(durable(), before)
        self.assertEqual(self.vault.read_refs, [fixture.REFERENCE] * 2)
        self.assertEqual(seen, [])
        self.assertEqual(len(self.source.requests()), 1)

    def test_static_vault_callback_revocation_blocks_composed_bearer_release(self):
        self._static_revocation_during_vault_read()

    def test_foreign_static_vault_callback_revocation_blocks_composed_bearer_release(self):
        self._static_revocation_during_vault_read(foreign=True)

    def test_pending_review_owns_complete_raw_inputs_and_keeps_both_writer_probes(self):
        import sqlite3
        import sys

        from branespace.app.services.agents.tools.authority.operation_approval import (
            FunctionToolOperationApprovals,
        )
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            _PendingReviewInputs,
        )
        from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
            SQLiteConversationSession,
        )

        owner_code = FunctionToolOperationApprovals._require_pending.__code__
        program_code = _PendingReviewInputs.__init__.__code__
        witness_code = SQLiteConversationSession.observe_core_writer_reads.__code__
        read_code = SQLiteConversationSession.observe_prompt_reads.__code__
        active, observed = [], []

        def trace(frame, event, function):
            if event == "call" and frame.f_code is owner_code:
                active.append(
                    {
                        "executes": 0,
                        "programs": 0,
                        "writer_probes": 0,
                        "read_probes": 0,
                        "sites": [],
                    }
                )
            elif active and event == "call":
                active[-1]["programs"] += frame.f_code is program_code
                active[-1]["writer_probes"] += frame.f_code is witness_code
                active[-1]["read_probes"] += frame.f_code is read_code
            elif (
                active
                and event == "c_call"
                and getattr(function, "__name__", None) == "execute"
                and type(getattr(function, "__self__", None)) is sqlite3.Connection
            ):
                active[-1]["executes"] += 1
                sites, current = [], frame
                while current is not None and current.f_code is not owner_code:
                    filename = current.f_code.co_filename
                    if "/branespace/data_layer/" in filename:
                        sites.append(
                            (
                                filename.split("/branespace/data_layer/", 1)[1],
                                current.f_code.co_name,
                                current.f_lineno,
                            )
                        )
                    current = current.f_back
                active[-1]["sites"].append(sites)
            elif active and event == "return" and frame.f_code is owner_code:
                observed.append(active.pop())

        self.assertIsNone(sys.getprofile())
        sys.setprofile(trace)
        try:
            self.run_remote()
        finally:
            sys.setprofile(None)
        self.pending_review_fact_counts = observed
        self.assertEqual(len(observed), 3, observed)
        self.assertTrue(all(value["programs"] == 1 for value in observed), observed)
        self.assertEqual([value["writer_probes"] for value in observed], [2, 0, 2], observed)
        self.assertEqual([value["read_probes"] for value in observed], [0, 2, 0], observed)
        # Refresh is read-only; publication/decision retain both writer probes.
        # Driver submissions include the two fresh probes in either phase. This is
        # one fresh finite program per publication/refresh/decision, not reuse
        # over a human callback or a claim about complete-workflow savings.
        self.assertTrue(all(2 < value["executes"] <= 10 for value in observed), observed)

    def test_pending_review_preserves_self_restoring_native_reader_refusal(self):
        from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
            SQLiteScopedPermissionGrantStore,
        )
        from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError

        kind = SQLiteScopedPermissionGrantStore
        original = kind.get_current_set_with_event_revisions
        calls = []

        def refuse(store):
            calls.append(store)
            kind.get_current_set_with_event_revisions = original
            raise ScopedPermissionGrantReadError("fixture selected reader refused")

        def changed(_review):
            self.source.set_response(worker.FINAL)
            patcher = patch.object(kind, "get_current_set_with_event_revisions", property(refuse))
            patcher.start()
            self.addCleanup(patcher.stop)

        result, dispatched = self.launch_remote(on_review=changed)
        self.assertEqual(len(calls), 1)
        self.assertEqual(dispatched, [])
        self.assertEqual(result.state, "succeeded", result.reason_code)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.tool_invocations.list_for_run(result.run_id), ())
            (approval,) = reader.tool_approvals.list_for_run(result.run_id)
            self.assertEqual(approval.payload["state"], "invalidated")


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRemoteLaunchTests(SelectedRemoteLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_launch(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen
