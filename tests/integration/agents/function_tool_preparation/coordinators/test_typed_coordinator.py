"""Actual typed read through Profile grants, initial consent and the worker host."""

import unittest
from contextlib import contextmanager
from dataclasses import asdict
from unittest.mock import patch

from branespace.app.services.agent_runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agent_runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agent_runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agent_tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.app.services.sequential_agent_run_composition_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.surfaces.http.features.sequential_agent_run_composition_presets.function_tool_grant_schemas import (
    FunctionToolGrantRequirementResponse,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as authority_fixture,
)
from tests.integration.agents.function_tools.execution import test_model_moves as model_fixture


def local_authority_setup(owner):
    owner.harness = harness = profile_fixture.FunctionToolProfilePreparationTests.harness(owner)
    owner.profile = prepare_function_tool_profile(
        **profile_fixture.FunctionToolProfilePreparationTests.arguments(owner, harness)
    )
    owner.computer = profile_fixture.FunctionToolProfilePreparationTests.computer(owner, harness)
    owner.clock = 100.0
    owner.grants = FunctionToolProfileAuthority(
        profile=owner.profile,
        computer=owner.computer,
        monotonic=lambda: owner.clock,
    )
    owner.addCleanup(owner.grants.close)


class TypedFunctionToolCoordinatorTests(unittest.TestCase):
    def setUp(self, *, public_submission=False):
        with patch.object(
            authority_fixture.RemoteFunctionToolAuthorityTests, "setUp", local_authority_setup
        ):
            coordinator.FunctionToolCoordinatorTests.setUp(
                self, public_submission=public_submission
            )
        self.responses[0]["proposal"]["arguments_json"] = '{"document_id":"approved-document"}'

    def execute(self, *, decision=True):
        original = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference
        harness = self.f.owner.harness
        displays = self.displays

        def model(host, **values):
            if host not in self.hosts:
                self.hosts.append(host)
            harness.set_response(self.responses.pop(0))
            return original(host, **values)

        class Terminal:
            def present_and_confirm_prepared(self, **values):
                displays.append(values["display_bytes"])
                return decision

        @contextmanager
        def terminal():
            yield Terminal()

        with (
            patch.object(FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", model),
            patch(
                "branespace.app.services.agent_runs.function_tools.execution.cli_presenter.open_local_computer_execution_controlling_terminal",
                side_effect=terminal,
            ),
        ):
            return execute_function_tool_cli_launch(self.initialized.custody)

    def test_actual_typed_read_uses_separate_grants_and_releases_only_projected_fields(self):
        for item in self.f.owner.grants.inspect().requirements:
            FunctionToolGrantRequirementResponse.model_validate(asdict(item)).model_dump_json()
        result = self.execute()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 3)
        self.assertEqual(len(self.displays), 1)
        display = self.displays[0].decode()
        self.assertIn("Approve one typed read", display)
        self.assertIn("approved-document", display)
        self.assertIn("schema_version", display)
        requests = self.f.owner.harness.requests()
        self.assertEqual(len(requests), 2)
        self.assertIn(model_fixture.PRIVATE_TOOL_RESULT, canonical_json_bytes(requests[1]).decode())
        self.assertNotIn("discarded private tool trace", canonical_json_bytes(requests).decode())
        inspected = inspect_function_tool_run(
            home=self.f.prepared.profile.home, job_id=result.job_id
        )
        self.assertEqual(inspected["classification"], "completed")
        self.assertEqual(inspected["record"]["known_attempt_count"], 1)

    def test_denied_typed_read_returns_to_model_without_a_tool_move(self):
        result = self.execute(decision=False)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 2)
        self.assertNotIn(
            model_fixture.PRIVATE_TOOL_RESULT,
            canonical_json_bytes(self.f.owner.harness.requests()).decode(),
        )
