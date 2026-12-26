"""Real per-operation CLI approval CAS and MCP effects with a synthetic terminal."""

from __future__ import annotations

import copy
import json
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from threading import Event
from unittest.mock import patch

from branespace.app.runtime.computer.execution_terminal import (
    ComputerExecutionControllingTerminalInterruptedError,
    ComputerExecutionControllingTerminalUnavailableError,
)
from branespace.app.services.agents.runs.function_tools.execution.cli_presenter import (
    FunctionToolCliOperationPresenter,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovalOutcomeUnknown,
    FunctionToolOperationApprovals,
    FunctionToolOperationApprovalUnavailable,
)
from branespace.app.services.agents.tools.authority.pending_facts import _capture
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolOperationPresenter,
    FunctionToolPresenterUnavailable,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tools.execution import test_remote as fixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class FunctionToolCliReviewTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.RemoteFunctionToolExecutionTests()
        self.f.addCleanup = self.enterContext(ExitStack()).callback
        self.f.setUp(remote_only=True)
        self.h = self.f.harness
        self.arguments = {"message": 'private CLI argument <script>\n\x1b[31m\u202e "value"'}
        self.command = self.f.proposal(index=0, prepare_approval=False, arguments=self.arguments)
        self.owner = FunctionToolOperationApprovals.for_controlling_terminal(
            admission=self.h.admission, journal=self.f.journal, custody=self.h.custody
        )
        self.addCleanup(self.owner.close)
        self.presenter = FunctionToolCliOperationPresenter(approvals=self.owner)
        self.addCleanup(self.presenter.close)
        self.displays = []

    @contextmanager
    def terminal(self, decision):
        fixture = self

        class Terminal:
            def present_and_confirm_prepared(self, **values):
                fixture.displays.append(values)
                return decision() if callable(decision) else decision

        @contextmanager
        def open_terminal():
            yield Terminal()

        with patch(
            "branespace.app.services.agents.runs.function_tools.execution.cli_presenter."
            "open_local_computer_execution_controlling_terminal",
            side_effect=open_terminal,
        ):
            yield

    def test_exact_terminal_consent_drives_one_tool_call_and_model_continuation(self):
        with self.terminal(True):
            approved = self.presenter.present(**self.command)
        self.assertEqual(approved.payload["state"], "approved")
        self.assertEqual(approved.payload["presenter_origin"], "local.cli")
        self.assertIsNone(approved.payload["presenter_decision_proof_digest"])
        display = self.displays[0]["display_bytes"].decode("ascii")
        self.assertIn("private CLI argument", display)
        self.assertIn("unclassified external effects", display)
        self.assertNotIn("\x1b", display)
        self.assertNotIn("\u202e", display)
        self.assertNotIn("<script>", display)
        self.assertIn(self.displays[0]["expected_phrase"].decode("ascii"), display)

        def behavior(body, _request):
            self.assertEqual(body["params"]["arguments"], self.arguments)
            return reply(body, {"content": [{"type": "text", "text": "private CLI result"}]})

        with fault_server(self.f.base.http, behavior) as seen:
            result = self.f.executor.invoke(**self.command, approval=approved)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.h.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "Finished",
                "stop_reason": "complete",
            }
        )
        self.h.invoke()
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 3)
        facts = json.dumps(
            [to_json_compatible(event.payload) for event in self.h.events.list_events()]
        )
        self.assertNotIn("private CLI argument", facts)
        self.assertNotIn("private CLI result", facts)

    def assert_no_tool_call(self):
        moves = self.h.store.list_moves_for_run(self.h.run.id)
        self.assertEqual(len(moves), 1)
        self.assertNotEqual(moves[0].move_type, "agent.run.tool_invocation.v1")
        self.assertEqual(self.f.journal._records, {})

    def test_supplied_callable_is_not_inspected_before_ordinary_history(self):
        calls = []

        class SuppliedBoundary:
            @property
            def __self__(self):
                calls.append("descriptor_entered")
                raise RuntimeError("supplied boundary descriptor entered before history")

            def __call__(self, *args, **kwargs):
                calls.append("ordinary_callback")
                raise RuntimeError("ordinary supplied refusal")

        self.owner._admission._read_current_boundary = SuppliedBoundary()
        self.assertIsNone(_capture(self.owner, None))
        self.assertEqual(calls, [])

    def test_denial_is_recorded_before_a_known_no_move_observation(self):
        with self.terminal(False):
            result = self.presenter.present(**self.command)
        self.assertEqual(result.observation.payload["diagnostic_code"], "approval_denied")
        self.assertIsNone(result.result)
        approval = self.owner._last_acknowledged
        self.assertEqual(approval.payload["state"], "denied")
        self.assertEqual(self.owner._read_approval(approval.payload["approval_id"]), approval)
        self.assert_no_tool_call()
        self.h.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "The tool was not used.",
                "stop_reason": "complete",
            }
        )
        self.h.invoke()
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 2)

    def test_terminal_entry_discards_facts_repopulated_by_refresh_on_shared_owners(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        storage = self.h.run_storage
        owners = tuple(
            self.enterContext(
                PreparationObservations(
                    provider=storage.provider,
                    history=storage.history,
                    require_local=lambda: None,
                )
            )
            for _ in range(2)
        )
        self.enterContext(storage.observe_prompt(owners[0]))
        self.enterContext(patch.object(self.h.admission, "_prompt_observations", owners[0]))
        self.enterContext(patch.object(self.h.admission, "_history_observations", owners[1]))
        refresh, entered = self.owner._refresh, []

        def warmed_refresh():
            result = refresh()
            with (
                storage.provider.phase_session(
                    readonly=True, expected_history=storage.history
                ) as native,
                native.admitted_read() as (session, _),
            ):
                for owner, domain in zip(owners, ("catalog", "history"), strict=True):
                    owner.read_in_session(
                        session, domain, session.connections.list_records, dependency=domain
                    )
                    self.assertTrue(owner._prompt_answers)
            return result

        def terminal(*_args, **_kwargs):
            self.assertIs(storage._prompt_observations, owners[0])
            for owner in owners:
                owner.require_open()
                self.assertEqual(owner._prompt_answers, {})
            entered.append(True)
            return False

        with (
            patch.object(self.owner, "_refresh", warmed_refresh),
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.cli_presenter."
                "_confirm_exact_cli_review",
                terminal,
            ),
        ):
            result = self.presenter.present(**self.command)
        self.assertEqual(entered, [True])
        self.assertEqual(result.observation.payload["diagnostic_code"], "approval_denied")
        for owner in owners:
            owner.require_open()
        self.assert_no_tool_call()

    def test_noninteractive_use_invalidates_the_proposal_without_a_tool_move(self):
        with patch(
            "branespace.app.services.agents.runs.function_tools.execution.cli_presenter."
            "open_local_computer_execution_controlling_terminal",
            side_effect=ComputerExecutionControllingTerminalUnavailableError(),
        ):
            result = self.presenter.present(**self.command)
        self.assertEqual(result.observation.payload["diagnostic_code"], "presenter_unavailable")
        self.assertEqual(self.owner._last_acknowledged.payload["state"], "invalidated")
        self.assert_no_tool_call()

    def test_expiry_during_terminal_input_cannot_approve(self):
        def too_late():
            self.h.now += timedelta(minutes=3)
            return True

        with self.terminal(too_late):
            result = self.presenter.present(**self.command)
        self.assertEqual(result.observation.payload["diagnostic_code"], "approval_expired")
        self.assertEqual(self.owner._last_acknowledged.payload["state"], "expired")
        self.assert_no_tool_call()

    def test_leaf_revoked_during_terminal_input_cannot_approve(self):
        def revoke():
            leaf = self.f.leaves[0]
            ScopedPermissionGrantService(
                grants=self.h.grants,
                events=self.h.events,
                transactions=self.h.transactions,
            ).revoke(
                caller_plugin_id=self.h.identity.agent_provider_plugin_id,
                capability_name="mcp.tool.invoke",
                risk_class=RiskClass.CRITICAL,
                authority_scope_schema_id=leaf.schema_id,
                authority_scope_digest=leaf.digest,
                actor_id="local.node.operator",
            )
            return True

        with self.terminal(revoke):
            result = self.presenter.present(**self.command)
        self.assertEqual(result.observation.payload["diagnostic_code"], "binding_drifted")
        self.assertEqual(self.owner._last_acknowledged.payload["state"], "invalidated")
        self.assert_no_tool_call()

    def test_lost_approved_readback_is_unknown_and_not_reusable(self):
        original = self.owner._read_approval

        def lost_ack(identity, *, phase=None):
            value = original(identity, phase=phase)
            if phase is None and value.payload["state"] == "approved":
                raise OSError("synthetic private readback failure")
            return value

        with (
            self.terminal(True),
            patch.object(self.owner, "_read_approval", side_effect=lost_ack),
            self.assertRaisesRegex(
                FunctionToolOperationApprovalOutcomeUnknown,
                "^tool_operation_approval_outcome_unknown$",
            ),
        ):
            self.presenter.present(**self.command)
        with self.owner._snapshot() as phase:
            rows = phase.session.tool_approvals.list_for_run(self.h.run.id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].payload["state"], "approved")
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.presenter.present(**self.command)
        self.assert_no_tool_call()

    def test_foreign_thread_copy_web_presenter_and_raw_boolean_cannot_approve(self):
        for copier in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                copier(self.presenter)
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            self.assertRaises(FunctionToolOperationApprovalUnavailable),
        ):
            pool.submit(self.presenter.present, **self.command).result(timeout=5)
        with self.assertRaisesRegex(
            FunctionToolPresenterUnavailable, "^tool_presenter_owner_invalid$"
        ):
            FunctionToolOperationPresenter(approvals=self.owner)
        self.owner.prepare(**self.command)
        with self.assertRaises(TypeError):
            self.owner.decide_from_controlling_terminal(True)
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.owner.decide(True)
        self.assertEqual(self.owner._pending.review.approval.payload["state"], "prepared")
        self.assertEqual(self.displays, [])
        self.assert_no_tool_call()

    def test_local_close_wakes_pending_terminal_and_does_not_dispatch(self):
        entered = Event()

        def blocked_terminal():
            entered.set()
            self.assertTrue(self.displays[-1]["interruption_event"].wait(5))
            raise ComputerExecutionControllingTerminalInterruptedError()

        def close():
            self.assertTrue(entered.wait(5))
            self.presenter.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            closer = pool.submit(close)
            with (
                self.terminal(blocked_terminal),
                self.assertRaises(FunctionToolOperationApprovalUnavailable),
            ):
                self.presenter.present(**self.command)
            closer.result(timeout=5)
        self.assertIsNone(self.owner._pending)
        self.assert_no_tool_call()
