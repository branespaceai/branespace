"""One public conversation combines finite reads and remembered MCP consent."""

import unittest
from copy import deepcopy
from dataclasses import asdict
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_grant_schemas import (
    FunctionToolGrantRequirementResponse,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as initial,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as remote,
)
from tests.integration.agents.function_tools.profiles import test_tool_options as options
from tests.integration.extensions.runtime_agents import (
    test_function_tool_contributions as declarations,
)
from tests.support.substrate.home import sqlite_storage_provider


class MixedFunctionToolConversationTests(unittest.TestCase):
    def test_finite_read_then_two_mcp_calls_publish_one_turn_with_one_operation_prompt(self):
        original_declaration = declarations.declaration
        original_setup = remote.RemoteFunctionToolPreparationTests.setUp
        prepare = initial.prepare_function_tool_cli_turn

        def declaration():
            value = deepcopy(original_declaration())
            value["policy"]["operation_approval_class"] = "run_delegated"
            return value

        def prepare_reads(**values):
            binding = values["profile"].record.document.function_tool_bindings.bindings[0]
            return prepare(
                **values,
                read_requests=[
                    {
                        "binding_id": binding.payload["binding_id"],
                        "maximum_call_count": 1,
                        "arguments": [{"document_id": "mixed-document"}],
                    }
                ],
            )

        scenario = coordinator.FunctionToolCoordinatorTests()
        self.addCleanup(scenario.doCleanups)
        with (
            patch.object(declarations, "declaration", declaration),
            patch.object(options, "declaration", declaration),
            patch.object(
                remote.RemoteFunctionToolPreparationTests,
                "setUp",
                lambda owner, **_: original_setup(owner, remote_only=False),
            ),
            patch.object(initial, "prepare_function_tool_cli_turn", prepare_reads),
        ):
            scenario.setUp(public_submission=True)
        bindings = scenario.f.prepared.profile.record.document.function_tool_bindings.bindings
        scenario.responses[0]["proposal"]["arguments_json"] = '{"document_id":"mixed-document"}'
        for text in reversed(("first MCP request", "second MCP request")):
            scenario.responses.insert(
                1,
                {
                    "schema_version": 1,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": bindings[1].definition.payload["tool_alias"],
                        "arguments_json": '{"message":"' + text + '"}',
                    },
                },
            )
        for item in scenario.f.owner.grants.inspect().requirements:
            FunctionToolGrantRequirementResponse.model_validate(asdict(item)).model_dump_json()
        terminal, seen = scenario.execute(
            decision="conversation", runner=execute_function_tool_cli_turn
        )
        self.assertEqual(terminal.state.value, "completed", terminal.reason_code)
        self.assertIsNotNone(terminal.output_message_id)
        self.assertEqual(len(seen), 2)
        self.assertEqual(len(scenario.displays), 1)
        self.assertEqual(len(scenario.f.owner.harness.requests()), 4)
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(scenario.f.owner.harness.home),
            home=scenario.f.owner.harness.home,
            job_id=terminal.job_id,
        )
        self.assertEqual(inspected["classification"], "completed")
        self.assertEqual(inspected["record"]["move_count"], 7)
        self.assertEqual(inspected["record"]["known_attempt_count"], 3)
