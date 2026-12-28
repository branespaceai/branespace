"""Real worker/native/MCP composition; provider replies and the operator are synthetic."""

import asyncio
import time
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
)
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_SCHEMA_ID,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalPacket,
)
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as submission,
)
from tests.integration.agents.runs.sequential.computer import (
    web_operation_fixtures as computer_proof,
)
from tests.support.substrate.home import sqlite_storage_provider

HANDLER = """
import base64
import hashlib
def handler(request, context):
    provider = request.selected_provider_id
    trace = {"provider_id": provider, "provider_plugin_id": "ai.fixture.native"}
    if request.capability_name == "web.search":
        return {"schema_version": 1, "answer": "Synthetic native answer",
            "sources": [{"url": "https://example.com/", "title": "Synthetic source"}],
            "provider_trace": trace | {"request_schema": "web.search.request.v1",
                                       "response_schema": "web.search.response.v1"}}
    content = b"\\x89PNG\\r\\n\\x1a\\n" + hashlib.sha256(request.payload["prompt"].encode()).digest()
    return {"schema_version": 2, "image": {
        "display_name": request.payload["display_name"], "media_type": "image/png",
        "encoding": "base64_chunks", "data_base64_chunks": [base64.b64encode(content).decode()],
        "size_bytes": len(content), "sha256": "sha256:" + hashlib.sha256(content).hexdigest()},
        "provider_trace": trace | {"request_schema": "image.generate.request.v2",
                                   "response_schema": "image.generate.response.v2"}}
"""


def computer_gates(test):
    gates = ComputerExecutionProcessGates()
    test.addCleanup(gates.finish_shutdown, timeout_seconds=1)
    test.addCleanup(gates.begin_shutdown)
    return gates


@contextmanager
def native_worker(source):
    case = profile.FunctionToolProfilePreparationTests
    harness, install = case.harness, case.install_native
    with (
        patch.object(case, "harness", lambda obj, **kw: harness(obj, **(kw | {"native": True}))),
        patch.object(
            case, "install_native", lambda obj, h: install(obj, h, handler_source=HANDLER)
        ),
        patch.object(worker, "WORKER_SOURCE", source),
    ):
        yield


class FunctionToolNativeCoordinatorTests(unittest.TestCase):
    def test_hosted_computer_uses_the_existing_web_command_approval_routes(self):
        self._exercise_hosted_computer(cancel=False)

    def test_hosted_cancellation_invalidates_pending_computer_approval_before_effect(self):
        self._exercise_hosted_computer(cancel=True)

    def _exercise_hosted_computer(self, *, cancel):
        source = worker.WORKER_SOURCE.replace(
            "        transcript = result.transcript",
            """        transcript = result.transcript
        computer = context.execute_bound_computer(request={
            "schema_version": 1, "executable": "/usr/bin/env", "arguments": ["true"],
            "cwd": context.computer_plan["approved_cwd"]})
        if computer["response"]["outcome"] != "cancelled":
            raise RuntimeError("unexpected synthetic computer result")""",
        )
        fixture = coordinator.own_case(self, submission.FunctionToolHostedWebEndpointTests())
        with patch.object(worker, "WORKER_SOURCE", source):
            fixture.setUp()
        lanes = SequentialHttpServerExecutionLanes()
        self.addCleanup(lanes.close_after_custody_settlement)
        endpoint = AppSequentialAgentRunsHttpEndpoint(
            app_home=fixture.h.home,
            storage_provider=sqlite_storage_provider(fixture.h.home),
            plugin_source_roots=fixture.f.roles.profile.source_roots,
            mounted_runtime=fixture.f.roles.profile.mounted_runtime,
            authority_scope=fixture.surface["authority_scope"],
            shell_origin=fixture.surface["shell_origin"],
            # This Run belongs to the hosted function-tool owner; no legacy
            # custody or command implementation is used by these real routes.
            challenge_custody=None,
            command_coordinator=None,
            execution_lanes=lanes,
            function_tool_control=fixture.endpoint,
        )

        def approve_computer(turn, challenge_id):
            session_endpoint = AppAgentSessionEndpoint(
                service=fixture.f.f.sessions, worker=None, function_tool_control=fixture.endpoint
            )
            observed = session_endpoint.get_sequential_challenge(
                session_id=turn.session_id, turn_id=turn.turn_id
            )
            self.assertEqual(observed.challenge_id, challenge_id)
            query_args = dict(**fixture.surface, challenge_id=challenge_id)
            deadline = time.monotonic() + 30
            while True:
                pending = asyncio.run(endpoint.pending_computer_operation_approval(**query_args))
                if pending.state.value == "pending":
                    break
                self.assertLess(time.monotonic(), deadline, pending.state.value)
                self.assertEqual(pending.state.value, "none")
                time.sleep(0.02)
            self.assertFalse(fixture.h.computer_calls.exists())
            packet = SequentialComputerOperationApprovalPacket.from_payload(
                pending.packet_payload, contract_id=pending.computer_contract_id
            )
            if cancel:
                session_endpoint.cancel_turn(
                    session_id=turn.session_id,
                    turn_id=turn.turn_id,
                    authority_scope=fixture.surface["authority_scope"],
                    idempotency_key=str(uuid4()),
                )
                inspected = inspect_function_tool_run(
                    storage_provider=sqlite_storage_provider(fixture.h.home),
                    home=fixture.h.home,
                    job_id=packet.plan.payload["job_id"],
                )
                self.assertIn(
                    inspected["record"]["delegation_state"], ("revoked", "closed"), inspected
                )
                self.assertFalse(fixture.h.computer_calls.exists())
                return
            substituted = asyncio.run(
                endpoint.pending_computer_operation_approval(
                    **(query_args | {"presenter_session_id": str(uuid4())})
                )
            )
            self.assertEqual(substituted.state.value, "unavailable")
            proof = computer_proof._proof(
                packet,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                session_id=fixture.f.session.presenter_session_id,
                session_key=fixture.f.session.presenter_session_key,
                commitment=packet.approval_plan_commitment,
                changes={
                    name: fixture.surface[name] for name in ("authority_scope", "shell_origin")
                },
            )
            decision = asyncio.run(
                endpoint.decide_computer_operation_approval(
                    authority_scope=fixture.surface["authority_scope"],
                    shell_origin=fixture.surface["shell_origin"],
                    challenge_id=challenge_id,
                    approval_id=pending.approval_id,
                    decision_payload={
                        "schema_id": SEQUENTIAL_HTTP_OPERATION_APPROVAL_DECISION_SCHEMA_ID,
                        "schema_version": 1,
                        "approval_id": pending.approval_id,
                        "approval_plan_commitment": packet.approval_plan_commitment,
                        "decision": "approve",
                        "presenter_proof": proof.to_payload(),
                    },
                )
            )
            self.assertEqual(decision.state.value, "approved")

        fixture.exercise_hosted_tool_worker(
            retire=False,
            after_tool=approve_computer,
            expected_state="cancelled" if cancel else "completed",
            expected_model_calls=1 if cancel else 2,
        )
        if cancel:
            self.assertFalse(fixture.h.computer_calls.exists())
        else:
            self.assertEqual(fixture.h.computer_calls.read_text(), "computer.execute called\n")


if __name__ == "__main__":
    unittest.main()
