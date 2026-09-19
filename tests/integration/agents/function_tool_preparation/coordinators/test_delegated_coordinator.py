"""Initial finite read consent through actual staged policies, worker and durable ledger."""

import unittest
from copy import deepcopy
from dataclasses import asdict
from unittest.mock import patch

from branespace.app.services.agent_runs.function_tools.preparation.delegation import (
    materialize_function_tool_read_requests,
)
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID,
)
from branespace.kernel.domain.tools.agent.authority.delegation_records import (
    TOOL_DELEGATION_PUBLISHED_EVENT,
)
from branespace.surfaces.http.features.sequential_agent_run_composition_presets.function_tool_grant_schemas import (
    FunctionToolGrantRequirementResponse,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_typed_coordinator as typed,
)
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as initial,
)
from tests.integration.agents.function_tools.profiles import test_tool_options as options
from tests.integration.extensions.runtime_core import (
    test_function_tool_contributions as declarations,
)


class ReadRequestInputShapeTests(unittest.TestCase):
    def test_internal_empty_default_and_json_array_are_distinct_from_non_array_input(self):
        for entries in ((), []):
            self.assertEqual(materialize_function_tool_read_requests(None, entries), ())
        for entries in ({}, False, "", 0, None):
            with self.subTest(input_type=type(entries).__name__), self.assertRaises(ValueError):
                materialize_function_tool_read_requests(None, entries)


class DelegatedTypedToolCoordinatorTests(unittest.TestCase):
    def setUp(self):
        original_declaration = declarations.declaration
        prepare = initial.prepare_function_tool_cli_turn

        def delegated_declaration():
            value = deepcopy(original_declaration())
            value["policy"]["operation_approval_class"] = "run_delegated"
            return value

        def prepare_requests(**values):
            binding = values["profile"].record.document.function_tool_bindings.bindings[0]
            return prepare(
                **values,
                read_requests=[
                    {
                        "binding_id": binding.payload["binding_id"],
                        "maximum_call_count": 1,
                        "arguments": [{"document_id": "approved-document"}],
                    }
                ],
            )

        with (
            patch.object(declarations, "declaration", delegated_declaration),
            patch.object(options, "declaration", delegated_declaration),
            patch.object(initial, "prepare_function_tool_cli_turn", prepare_requests),
        ):
            typed.TypedFunctionToolCoordinatorTests.setUp(self, public_submission=True)

    execute = typed.TypedFunctionToolCoordinatorTests.execute

    def test_matching_read_uses_initial_consent_and_second_call_exhausts_exact_allowance(self):
        for item in self.f.owner.grants.inspect().requirements:
            FunctionToolGrantRequirementResponse.model_validate(asdict(item)).model_dump_json()
        self.responses.insert(1, deepcopy(self.responses[0]))
        result = self.execute()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 4)
        self.assertEqual(self.displays, [])
        self.assertEqual(len(self.f.owner.harness.requests()), 3)
        events = self.f.owner.harness.events.list_events()
        publications = [
            event for event in events if event.event_type == TOOL_DELEGATION_PUBLISHED_EVENT
        ]
        self.assertEqual(len(publications), 1)
        approvals = [
            event.payload["record"]
            for event in events
            if event.event_type == "kernel.agent_tool.operation_approval.transitioned"
        ]
        self.assertEqual([record["state"] for record in approvals], ["approved", "consumed"])
        self.assertTrue(
            all(
                record["schema_id"] == TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID
                for record in approvals
            )
        )
        reservations = [
            event.payload
            for event in events
            if event.event_type == "kernel.agent_tool.invocation.reserved"
        ]
        self.assertEqual(len(reservations), 1)
        self.assertEqual(
            reservations[0]["allowance_digest"], publications[0].payload["allowance_digest"]
        )

    def test_unlisted_request_has_no_tool_move_or_operation_prompt(self):
        self.responses[0]["proposal"]["arguments_json"] = (
            '{"document_id":"outside-the-approved-set"}'
        )
        result = self.execute()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 2)
        self.assertEqual(self.displays, [])
        events = self.f.owner.harness.events.list_events()
        self.assertFalse(
            any(event.event_type == "kernel.agent_tool.invocation.reserved" for event in events)
        )
