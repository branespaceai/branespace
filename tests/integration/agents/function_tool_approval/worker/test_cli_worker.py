"""Actual v2 worker and live host use the controlling-terminal tool presenter.

Initial Run consent remains this older fixture's explicit session seam. Only
terminal input and model/MCP responses are synthetic inside the live callback
path; this is not yet the managed initial-owner/coordinator composition.
"""

from __future__ import annotations

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.cli_presenter import (
    FunctionToolCliOperationPresenter,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from tests.integration.agents.function_tool_approval.worker import test_host_session as host_fixture
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.support.extensions.mcp_gateway import fault_server, reply


class FunctionToolCliWorkerTests(unittest.TestCase):
    def test_live_host_delivers_one_terminal_consented_tool_round_trip(self):
        host = host_fixture.FunctionToolWorkerHostSessionTests()
        self.addCleanup(host.doCleanups)

        def cli_approvals(**values):
            return FunctionToolOperationApprovals.for_controlling_terminal(
                admission=values["admission"], journal=values["journal"], custody=values["custody"]
            )

        # Replace the test harness's presentation factory, never a production
        # authority guard or the actual host/worker/callback implementation.
        with (
            patch.object(
                worker_fixture, "FunctionToolOperationApprovals", side_effect=cli_approvals
            ),
            patch.object(
                worker_fixture, "FunctionToolOperationPresenter", FunctionToolCliOperationPresenter
            ),
        ):
            host.setUp()
        self.assertIsNone(host.f.owner._presenters)
        displays = []

        class Terminal:
            def present_and_confirm_prepared(self, **values):
                displays.append(values["display_bytes"])
                return True

        @contextmanager
        def terminal():
            yield Terminal()

        def remote(body, _request):
            return reply(body, {"content": [{"type": "text", "text": "private CLI worker result"}]})

        with (
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.cli_presenter."
                "open_local_computer_execution_controlling_terminal",
                side_effect=terminal,
            ),
            fault_server(host.f.base.base.http, remote) as seen,
        ):
            host.host.mark_worker_execution_started()
            try:
                result = host.f.worker.execute(
                    semantic_input=host.f.semantic, host_callbacks=host.host
                )
            finally:
                host.host.mark_worker_execution_returned()
        self.assertEqual(result.text_outputs, (worker_fixture.FINAL["assistant_text"],))
        self.assertEqual(len(displays), 1)
        self.assertEqual(len(seen), 1)
        moves = host.f.h.store.list_moves_for_run(host.f.h.run.id)
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
        self.assertNotIn("private CLI worker result", repr(host.frames))
        approvals = host.f.h.storage.tool_approvals.list_for_run(host.f.h.run.id)
        self.assertEqual(len(approvals), 1)
        self.assertEqual(approvals[0].payload["state"], "consumed")
        self.assertEqual(approvals[0].payload["presenter_origin"], "local.cli")
        self.assertIsNone(approvals[0].payload["presenter_decision_proof_digest"])
        host.f.worker.close()
        self.assertIsNotNone(host.f.worker.clean_termination_evidence)
