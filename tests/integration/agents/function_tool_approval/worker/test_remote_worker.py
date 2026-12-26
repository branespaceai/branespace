"""Actual isolated worker, mounted model, live review and MCP invocation.

The outer Run consent/currentness and retained-role envelope are explicit test
fixtures. The model responses and browser actions are synthetic; all capability
admission, canonical grants, Moves, approval proof and remote I/O are real.
"""

from __future__ import annotations

import copy
import json
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.app.services.agents.runs.function_tools.execution.callbacks import (
    FunctionToolWorkerCallbacks,
    FunctionToolWorkerCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_values import (
    _resolved_model_layout,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
)
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
)
from branespace.app.services.governance.connections.execution.tools import (
    RemoteFunctionToolExecutor,
)
from branespace.app.services.governance.connections.network.policy import (
    RemoteNetworkPolicyUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolOperationPresenter,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.declarations.definitions import tool_definition_set_digest
from branespace.kernel.domain.tools.agent.execution.operations import RunToolLimits
from tests.integration.agents.function_tool_approval.review import (
    test_remote_review as review_fixture,
)
from tests.integration.agents.function_tools.execution import test_model_moves as model_fixture
from tests.integration.agents.function_tools.execution import (
    test_remote as remote_fixture,
)
from tests.integration.agents.function_tools.execution.test_session_authority import (
    initialize_session,
)
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import (
    RecordingHostCallbacks,
    _semantic_input,
)
from tests.support.extensions.mcp_gateway import fault_server, reply

WORKER_SOURCE = """
from branespace.plugin_api.contracts.model_infer_tools_v1 import ModelAssistantOutput
from branespace.plugin_api.runtime.agent_run_provider_context_v2 import (
    ToolObservation, ValidatedToolProposal,
)

def handle(request, context):
    base = context.seal_base_blocks(tuple(request['goal']))
    transcript = None
    for _ in range(5):
        model = context.invoke_bound_tool_model_inference(
            layout=(*context.conversation_history_handles, *base), generation={}, transcript=transcript)
        transcript = model.transcript
        response = model.result
        if type(response) is ModelAssistantOutput:
            return {'schema_version': 1, 'output': [{'type': 'text', 'text': response.text}]}
        if type(response) is ToolObservation:
            continue
        if type(response) is not ValidatedToolProposal:
            raise RuntimeError('unexpected worker value')
        result = context.invoke_bound_tool(
            proposal=response.handle, tool=response.tool, arguments=response.arguments)
        if result.result is not None and hasattr(result.result, 'payload'):
            raise RuntimeError('private material escaped the host')
        transcript = result.transcript
    raise RuntimeError('fixture model did not finish')
"""

FINAL = {
    "schema_version": 1,
    "response_kind": "assistant",
    "assistant_text": "Completed the requested check.",
    "stop_reason": "complete",
}


class _FixtureEnvelope(RecordingHostCallbacks):
    """Only legacy sealing/delivery and synthetic response selection are fixtures."""

    def __init__(self, fixture):
        super().__init__()
        self.f = fixture
        self.frames = []

    def invoke_bound_tool_model_inference(self, *, operation_ordinal, payload):
        self._record("tool_model_inference", operation_ordinal, payload)
        self.f.h.set_response(self.f.responses.pop(0))
        layout = _resolved_model_layout(
            to_json_compatible(payload["layout"]),
            base_text=(model_fixture.PRIVATE_INPUT,),
            memory_text=(),
            transient_text=(),
            memory_move=None,
        )
        try:
            frame = self.f.callbacks.invoke_model(
                operation_ordinal=operation_ordinal, payload=payload, resolved_layout=layout
            )
        except Exception as exc:
            self.f.callback_failure = _failure_locations(exc)
            raise
        self.frames.append(frame)
        return frame

    def invoke_bound_tool(self, *, operation_ordinal, payload):
        self._record("tool_use", operation_ordinal, payload)
        frame = self.f.callbacks.invoke_tool(operation_ordinal=operation_ordinal, payload=payload)
        self.frames.append(frame)
        return frame


class RemoteFunctionToolWorkerTests(unittest.TestCase):
    def setUp(
        self,
        *,
        session_initializer=None,
        currentness_initializer=None,
        maximum_calls=32,
        resource_base=None,
    ):
        if session_initializer is None:

            def session_initializer(**values):
                return initialize_session(**values, now=datetime.now(UTC).replace(microsecond=0))

        self.callback_failure = None
        self.currentness_initializer = currentness_initializer
        self.session_id = str(uuid4())
        self.base = remote_fixture.RemoteFunctionToolExecutionTests()
        self.base.addCleanup = self.enterContext(ExitStack()).callback
        with patch.object(model_fixture, "WORKER_SOURCE", WORKER_SOURCE):
            self.base.setUp(
                remote_only=True,
                worker_initializer=self.launch,
                session_initializer=session_initializer,
                base=resource_base,
            )
        h = self.h = self.base.harness
        limits = RunToolLimits.from_bindings(
            h.bindings, issued_at=h.now.strftime("%Y-%m-%dT%H:%M:%SZ"), deadline=h.deadline
        ).payload
        limits = RunToolLimits(
            dict(limits)
            | {
                "maximum_calls": maximum_calls,
                "per_tool": [
                    dict(item) | {"maximum_calls": maximum_calls} for item in limits["per_tool"]
                ],
            }
        )
        self.journal = FunctionToolInvocationJournal(
            bindings=h.bindings,
            limits=limits,
            run_id=h.run.id,
            worker_generation=h.worker,
            requirements=h.requirements,
            agent_use_scopes=h.admission.agent_use_scopes,
            leaf_scopes=tuple((item.schema_id, item.digest) for item in self.base.leaves),
            model_scope=h.scope,
            require_current=h.admission.require_current,
            utc_now=lambda: h.now,
            storage=h.run_storage,
            expected_history=h.history,
        )
        self.addCleanup(self.journal.close)
        self.executor = RemoteFunctionToolExecutor(
            admission=h.admission, journal=self.journal, custody=h.custody
        )
        self.addCleanup(self.executor.close)
        coordinates = dict(
            host_generation_id=h.binding.payload["host_generation_id"],
            shell_origin="http://127.0.0.1:8766",
            actor_id="local.node.operator",
            authority_scope="app_home:" + str(h.home),
        )
        self.registry = InMemoryWebShellPresenterRegistry(**coordinates, utc_now=lambda: h.now)
        self.addCleanup(self.registry.close)
        bootstrap = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.registry.handoff_code),
            **coordinates,
        )
        parent = self.registry.resolve_session(
            presenter_session_id=bootstrap.presenter_session_id, **coordinates
        )
        self.session = self.registry.issue_tool_operation_session(
            parent=parent, job_id=h.job.id, expires_at=h.deadline
        )
        self.owner = FunctionToolOperationApprovals(
            admission=h.admission,
            journal=self.journal,
            custody=h.custody,
            presenters=self.registry,
            presenter_session_id=self.session.presenter_session_id,
        )
        self.addCleanup(self.owner.close)
        self.presenter = FunctionToolOperationPresenter(approvals=self.owner)
        self.addCleanup(self.presenter.close)
        self.callbacks = FunctionToolWorkerCallbacks(
            model_moves=h.moves, remote_executor=self.executor, presenter=self.presenter
        )
        self.addCleanup(self.callbacks.close)
        self.envelope = _FixtureEnvelope(self)
        self.responses = [self.proposal(), FINAL]
        old = _semantic_input()
        definitions = [item.definition.payload for item in h.custody.worker_definitions()]
        context = to_json_compatible(old.provider_context) | {
            "schema_id": "agent.run.sequential.provider_context.v2",
            "schema_version": 2,
            "execution_profile": h.profile,
            "binding_digest": h.binding.digest,
            "plugin_settings": self.prepared.worker_settings.payload,
            "image_generation_available": False,
            "web_search_available": False,
            "tool_definitions": definitions,
            "tool_binding_set_digest": h.bindings.digest,
            "tool_definition_set_digest": tool_definition_set_digest(
                h.bindings.digest, definitions
            ),
        }
        self.semantic = AgentRunSequentialWorkerSemanticInput(
            request={
                "schema_version": 1,
                "goal": [{"type": "text", "text": model_fixture.PRIVATE_INPUT}],
            },
            provider_context=to_json_compatible(context),
            run_id=h.run.id,
            session_id=self.session_id,
        )

    def launch(self, h, prepared, computer):
        self.prepared = prepared
        self.worker = launch_agent_run_sequential_worker(
            app_home=h.home, recipe=prepared.agent.worker_recipe
        )
        self.addCleanup(self.worker.terminate)
        if self.currentness_initializer is not None:
            h.outer = self.currentness_initializer(
                h, prepared, computer, self.worker, self.session_id
            )
            h.current_boundary = h.outer.read_current_boundary
        return self.worker.worker_generation_id

    def proposal(self, *, arguments='{"message":"private worker argument"}', alias=None):
        return {
            "schema_version": 1,
            "response_kind": "tool_proposal",
            "proposal": {
                "tool_alias": alias or self.h.bindings.bindings[0].definition.payload["tool_alias"],
                "arguments_json": arguments,
            },
        }

    def browser(self, decision):
        selectors = dict(
            command_origin="local.http",
            job_id=self.h.job.id,
            presenter_session_id=self.session.presenter_session_id,
            shell_origin=self.session.shell_origin,
        )
        try:
            snapshot = self.presenter.wait_for_approval(
                **selectors, after_revision=0, wait_ms=30_000
            )
            self.assertEqual(snapshot.state, "pending")
            proof = review_fixture.RemoteToolOperationReviewTests.proof(
                self, snapshot.review, decision=decision
            )
            return self.presenter.submit_decision(
                **selectors,
                run_id=self.h.run.id,
                worker_generation=self.h.worker,
                approval_id=snapshot.approval_id,
                approval_revision=snapshot.approval_revision,
                proof=proof,
                idempotency_key=str(uuid4()),
            )
        except Exception:
            self.presenter.close()
            raise

    def execute(self, *, decision="approve", behavior=None):
        behavior = behavior or (
            lambda body, _: reply(
                body, {"content": [{"type": "text", "text": "private worker result"}]}
            )
        )
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            fault_server(self.base.base.http, behavior) as seen,
        ):
            browser = pool.submit(self.browser, decision)
            try:
                result = self.worker.execute(
                    semantic_input=self.semantic, host_callbacks=self.envelope
                )
            except BaseException:
                self.presenter.close()
                with suppress(Exception):
                    browser.result(timeout=10)
                if self.callback_failure is not None:
                    self.fail(repr(self.callback_failure))
                raise
            receipt = browser.result(timeout=10)
        return result, receipt, seen

    def test_immediate_model_adapter_rechecks_destination_after_internal_handoff(self):
        self.responses = [FINAL]
        accept = self.h.outer.accept_callback_settlement
        handed_off = []

        def close_destination(**values):
            accepted = accept(**values)
            self.assertTrue(accepted)
            handed_off.append(values["move"])
            self.h.outer.delivery = False
            return accepted

        with (
            patch.object(self.h.outer, "accept_callback_settlement", close_destination),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.worker.execute(semantic_input=self.semantic, host_callbacks=self.envelope)
        self.assertEqual(len(handed_off), 1)
        self.assertIs(handed_off[0].state, MoveState.COMPLETED)
        self.assertEqual(len(self.h.requests()), 1)
        self.assertEqual(self.envelope.frames, [])
        self.assertEqual(self.callbacks.failure_kind, "model_callback_failed")

    def test_real_worker_approves_executes_and_continues_without_raw_result(self):
        with self.assertRaises(FunctionToolWorkerCallbackUnavailable):
            FunctionToolWorkerCallbacks(
                model_moves=self.h.moves, remote_executor=self.executor, presenter=self.presenter
            )
        for operation in (copy.copy, pickle.dumps):
            with self.assertRaises(TypeError):
                operation(self.callbacks)
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            self.assertRaises(FunctionToolWorkerCallbackUnavailable),
        ):
            pool.submit(lambda: self.callbacks.failure_kind).result(timeout=5)
        result, receipt, seen = self.execute()
        self.assertEqual(result.text_outputs, (FINAL["assistant_text"],))
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(len(seen), 1)
        moves = self.h.store.list_moves_for_run(self.h.run.id)
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
        self.assertEqual(
            self.h.requests()[-1]["tool_exchange"][-1]["text_content"], "private worker result"
        )
        self.assertNotIn("private worker result", repr(self.envelope.frames))
        facts = self.h.events.list_events_by_type(
            event_types=(
                "kernel.agent_tool.invocation.reserved",
                "kernel.agent_tool.invocation.dispatch_started",
                "kernel.agent_tool.invocation.settled",
            )
        )
        rendered = json.dumps(to_json_compatible([item.payload for item in facts]))
        self.assertNotIn("private worker argument", rendered)
        self.assertNotIn("private worker result", rendered)
        self.worker.close()
        self.assertIsNotNone(self.worker.clean_termination_evidence)

    def test_denial_disables_exact_tool_and_worker_finishes_without_tool_moves(self):
        self.responses = [self.proposal(), self.proposal(), FINAL]
        result, receipt, seen = self.execute(decision="deny")
        self.assertEqual(result.text_outputs, (FINAL["assistant_text"],))
        self.assertEqual(receipt.state, "denied")
        self.assertEqual(seen, [])
        moves = self.h.store.list_moves_for_run(self.h.run.id)
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(move.move_type == "agent.run.model_inference.v1" for move in moves))
        refusal, rejected = self.envelope.frames[1:3]
        self.assertIsNone(refusal["result_ordinal"])
        self.assertEqual(refusal["observation"]["diagnostic_code"], "approval_denied")
        self.assertEqual(rejected["response_kind"], "rejected")
        self.assertEqual(rejected["observation"]["diagnostic_code"], "tool_unavailable")
        self.assertEqual(len(self.h.requests()), 3)
        self.assertEqual(self.h.requests()[-1]["tool_exchange"][-1]["kind"], "failure")
        self.worker.close()

    def test_malformed_and_invalid_argument_proposals_are_repaired_before_one_dispatch(self):
        self.responses = [
            {
                "schema_version": 1,
                "response_kind": "malformed_proposal",
                "malformed_reason": "proposal_batch_unsupported",
            },
            self.proposal(arguments='{"message":42}'),
            self.proposal(),
            FINAL,
        ]
        result, receipt, seen = self.execute()
        self.assertEqual(result.text_outputs, (FINAL["assistant_text"],))
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(len(seen), 1)
        self.assertEqual(
            [frame["response_kind"] for frame in self.envelope.frames[:3]],
            ["rejected", "rejected", "tool_proposal"],
        )
        self.assertEqual(self.envelope.frames[2]["proposal_ordinal"], 3)
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 5)
        self.assertEqual(len(self.h.requests()), 4)
        self.worker.close()

    def test_proven_failure_before_dispatch_returns_observation_and_worker_continues(self):
        with patch.object(
            self.executor._network, "require_current", side_effect=RemoteNetworkPolicyUnavailable
        ):
            result, receipt, seen = self.execute()
        self.assertEqual(result.text_outputs, (FINAL["assistant_text"],))
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(seen, [])
        moves = self.h.store.list_moves_for_run(self.h.run.id)
        self.assertEqual(len(moves), 3)
        record = self.journal._read_record(moves[1].payload["invocation_id"])
        self.assertIsNone(record.dispatch)
        self.assertIsNotNone(record.settlement)
        self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
        self.assertEqual(self.envelope.frames[1]["observation"]["effect_certainty"], "no_effect")
        self.worker.close()

    def test_uncertain_remote_effect_stops_worker_and_preserves_running_move(self):
        def behavior(body, _):
            return reply(
                body,
                {"isError": True, "content": [{"type": "text", "text": "private partial failure"}]},
            )

        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute(behavior=behavior)
        self.assertEqual(self.callbacks.failure_kind, "tool_outcome_unknown")
        self.assertIsNotNone(self.worker.termination_evidence)
        moves = self.h.store.list_moves_for_run(self.h.run.id)
        self.assertEqual(len(moves), 2)
        self.assertIs(moves[0].state, MoveState.COMPLETED)
        self.assertIs(moves[1].state, MoveState.RUNNING)
        self.assertIs(self.h.store.get_run(self.h.run.id).state, RunState.RUNNING)
        self.assertIs(self.h.store.get_job(self.h.job.id).state, JobState.RUNNING)
        record = self.journal._read_record(moves[1].payload["invocation_id"])
        self.assertIsNotNone(record.dispatch)
        self.assertIsNone(record.settlement)
        self.assertEqual(len(self.h.requests()), 1)
        self.assertEqual(len(self.envelope.frames), 1)
        self.assertFalse(self.h.custody._pending or self.h.custody._results)
        self.assertNotIn("private partial failure", repr(self.h.events.list_events()))

    def test_changed_worker_arguments_are_rejected_before_approval_or_invocation(self):
        original = self.envelope.invoke_bound_tool

        def substituted(*, operation_ordinal, payload):
            return original(
                operation_ordinal=operation_ordinal,
                payload=dict(payload) | {"arguments_canonical_json": '{"message":"substituted"}'},
            )

        with (
            patch.object(self.envelope, "invoke_bound_tool", side_effect=substituted),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(self.callbacks.failure_kind, "tool_callback_failed")
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 1)
        self.assertFalse(
            self.h.events.list_events_by_type(
                event_types=(
                    "kernel.agent_tool.operation_approval.transitioned",
                    "kernel.agent_tool.invocation.reserved",
                )
            )
        )
        self.assertIsNotNone(self.worker.termination_evidence)


def _failure_locations(error):
    """Keep synthetic fixture failure locations without copying exception values."""
    result = []
    while error is not None:
        trace, frames = error.__traceback__, []
        while trace is not None:
            frames.append((trace.tb_frame.f_code.co_name, trace.tb_lineno))
            trace = trace.tb_next
        result.append((type(error).__name__, frames))
        error = error.__context__
    return result
