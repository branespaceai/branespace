"""Actual typed read through Profile grants, initial consent and the worker host."""

import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_grant_schemas import (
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
from tests.integration.agents.function_tools.profiles import test_tool_options as options_fixture
from tests.integration.extensions.runtime_agents import (
    test_function_tool_contributions as declarations,
)
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)
from tests.support.substrate.home import sqlite_storage_provider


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
    def setUp(self, *, public_submission=True, context_limit=4000):
        with (
            patch.object(
                authority_fixture.RemoteFunctionToolAuthorityTests, "setUp", local_authority_setup
            ),
            patch.object(
                options_fixture,
                "_install",
                with_context_install(
                    options_fixture._install, expand_tool_result=False, context_limit=context_limit
                ),
            ),
            patch.object(
                profile_fixture.FunctionToolProfilePreparationTests,
                "harness",
                with_context_profile(profile_fixture.FunctionToolProfilePreparationTests.harness),
            ),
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
            def present_and_select_exact(self, **values):
                displays.append(values["display_bytes"])
                prefix = b"APPROVE TOOL " if decision else b"DENY TOOL "
                return next(
                    index
                    for index, phrase in enumerate(values["accepted_phrases"])
                    if phrase.startswith(prefix)
                )

            def present_and_confirm_prepared(self, **values):
                displays.append(values["display_bytes"])
                return decision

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
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=result.job_id,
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


_BASE_DECLARATION = declarations.declaration
_BASE_SETUP = options_fixture.FunctionToolOptionsTests.setUp


def local_write_declaration():
    value = _BASE_DECLARATION()
    value["policy"]["effect_floor"] = "idempotent_write"
    value["execution_context"] = {
        "schema_id": "agent.tool.execution_context.v1",
        "schema_version": 1,
        "host_services": [],
    }
    return value


def local_write_setup(owner):
    owner.tool_effect = owner.control.with_suffix(".tool-effect")
    owner.tool_handler_source = f"""
from pathlib import Path
def handle(request, context):
    Path({str(owner.tool_effect)!r}).write_text(request.payload["document_id"])
    context.complete({{
        "settlement": "succeeded", "effect_certainty": "confirmed",
        "failure_kind": None, "recovery": "engine_may_replan", "diagnostic_code": None,
    }})
    return {{"schema_version": 1, "text": "plugin-defined result", "private_trace": "private"}}
"""
    _BASE_SETUP(owner)


class ExecutionContextCoordinatorTests(unittest.TestCase):
    """Generic zero-service plugin writes through catalog, saved Profile and actual Run."""

    execute = TypedFunctionToolCoordinatorTests.execute

    def setUp(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(declarations, "declaration", local_write_declaration))
            stack.enter_context(
                patch.object(options_fixture, "declaration", local_write_declaration)
            )
            stack.enter_context(
                patch.object(options_fixture.FunctionToolOptionsTests, "setUp", local_write_setup)
            )
            TypedFunctionToolCoordinatorTests.setUp(self)

    def test_context_only_tool_is_saved_prepared_and_executed_without_record_dependencies(self):
        profile = self.f.owner.profile
        binding = profile.record.document.function_tool_bindings.bindings[0]
        self.assertEqual(binding.payload["schema_id"], "agent.tool.binding.v2")
        self.assertEqual(binding.payload["host_service_bindings"], ())
        self.assertEqual(binding.payload["effective_policy"]["effect_floor"], "idempotent_write")
        result = self.execute()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 3)
        self.assertEqual(self.f.owner.harness.tool_effect.read_text(), "approved-document")
        display = self.displays[0].decode()
        self.assertIn("Approve one typed tool call", display)
        self.assertIn("may change data or cause other effects", display)
        self.assertNotIn("This typed tool is read-only", display)
        calls = self.f.owner.harness.requests()
        self.assertIn("plugin-defined result", canonical_json_bytes(calls[1]).decode())
        self.assertNotIn('"private_trace"', canonical_json_bytes(calls).decode())
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(profile.home),
            home=profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspected["classification"], "completed")
        self.assertEqual(inspected["record"]["known_attempt_count"], 1)

    def test_denied_operation_does_not_dispatch_context_only_write(self):
        result = self.execute(decision=False)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 2)
        self.assertFalse(self.f.owner.harness.tool_effect.exists())
        self.assertNotIn(
            "plugin-defined result", canonical_json_bytes(self.f.owner.harness.requests()).decode()
        )
