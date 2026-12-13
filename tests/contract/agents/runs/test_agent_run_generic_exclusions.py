from __future__ import annotations

import ast
import fnmatch
import importlib.util
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import RuntimeRegistrationContext
from branespace.app.services.governance.capabilities.invocation_envelopes import (
    prepare_capability_invocation_envelope,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    GENERIC_AGENT_RUN_UNSUPPORTED_REASON,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    invoke_capability_provider_with_trace,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
    invoke_capability_provider,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.capabilities.invocations import (
    membrane as invocation_membrane,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from branespace.app.services.governance.local_access.http_capability_invocations import (
    invoke_capability_from_local_http,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EXECUTION_PROFILE,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PROOF_SURFACE_MARKERS = (
    "dynamic_agent_callback",
    "agent.run.dynamic",
    "agent.run.multi_move",
    "agent.run.multimove",
)


def _agent_handler(_request: object, _context: object) -> dict[str, object]:
    return {}


def _agent_registration_context() -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id="ai.example.agent")
    context.provide_capability(
        provider_id="ai.example.agent.default",
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        risk_class="high",
        handler=_agent_handler,
    )
    return context


class AgentRunGenericExclusionTests(unittest.TestCase):
    def test_normal_runtime_registration_accepts_only_existing_v1_requirement(self) -> None:
        accepted = _agent_registration_context()
        accepted.declare_agent_run_model_requirement(
            provider_id="ai.example.agent.default",
            execution_profile=AGENT_RUN_EXECUTION_PROFILE,
        )

        self.assertEqual(len(accepted.agent_run_model_requirements), 1)
        self.assertEqual(
            accepted.agent_run_model_requirements[0].execution_profile,
            AGENT_RUN_EXECUTION_PROFILE,
        )

        for unsupported_profile in (
            "agent.run.dynamic.proof",
            "agent.run.multi_move.model_only.v1",
        ):
            rejected = _agent_registration_context()
            with (
                self.subTest(execution_profile=unsupported_profile),
                self.assertRaisesRegex(
                    CapabilityRegistrationError,
                    "agent run execution profile is not supported",
                ),
            ):
                rejected.declare_agent_run_model_requirement(
                    provider_id="ai.example.agent.default",
                    execution_profile=unsupported_profile,
                )
            self.assertEqual(rejected.agent_run_model_requirements, ())

    def test_production_sources_do_not_import_or_expose_the_test_only_proof(self) -> None:
        production_roots = (PROJECT_ROOT / "branespace", PROJECT_ROOT / "plugins")
        test_only_roots = ("tests", "test_support")
        marker_offenders: list[str] = []
        test_import_offenders: list[str] = []

        for root in production_roots:
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.suffix not in {".json", ".py"}:
                    continue
                relative_path = path.relative_to(PROJECT_ROOT).as_posix()
                source = path.read_text(encoding="utf-8")
                normalized_source = source.lower()
                for marker in PROOF_SURFACE_MARKERS:
                    if marker in normalized_source:
                        marker_offenders.append(f"{relative_path}: {marker}")
                if path.suffix != ".py":
                    continue
                tree = ast.parse(source, filename=str(path))
                for node in ast.walk(tree):
                    imported_names: tuple[str, ...] = ()
                    if isinstance(node, ast.Import):
                        imported_names = tuple(alias.name for alias in node.names)
                    elif isinstance(node, ast.ImportFrom) and node.module is not None:
                        imported_names = (node.module,)
                    if any(
                        name == root or name.startswith(f"{root}.")
                        for name in imported_names
                        for root in test_only_roots
                    ):
                        test_import_offenders.append(relative_path)

        self.assertEqual(marker_offenders, [])
        self.assertEqual(test_import_offenders, [])
        for module_name in (
            "branespace.dynamic_agent_callback_proof",
            "branespace.app.services.dynamic_agent_callback_proof",
            "branespace.app.services.agents.runs.core.dynamic_agent_callback_proof",
            "branespace.kernel.services.dynamic_agent_callback_proof",
        ):
            with self.subTest(module=module_name):
                self.assertIsNone(importlib.util.find_spec(module_name))

    def test_wheel_package_configuration_excludes_tests_and_proof_module(self) -> None:
        pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        setuptools_config = pyproject["tool"]["setuptools"]
        package_patterns = tuple(setuptools_config["packages"]["find"]["include"])

        self.assertEqual(package_patterns, ("branespace*",))
        self.assertFalse(any(fnmatch.fnmatchcase("tests", pattern) for pattern in package_patterns))
        self.assertFalse(
            any(
                fnmatch.fnmatchcase("tests.system.agents.runs.dynamic_callbacks.proof", pattern)
                for pattern in package_patterns
            )
        )
        self.assertNotIn("py-modules", setuptools_config)
        expected_data = {
            "branespace.app.services.onboarding": ["provider_policy.json"],
            "branespace.data_layer.sqlite.migrations": ["**/*.sql"],
        }
        for backend in ("postgresql", "mysql", "sqlserver", "oracle"):
            expected_data[f"branespace.data_layer.{backend}.migrations"] = ["**/*.sql"]
            expected_data[f"branespace.data_layer.{backend}.database"] = ["*.json"]
        self.assertEqual(setuptools_config["package-data"], expected_data)

    def test_preflight_denies_before_admission_or_home_work(self) -> None:
        home = Path("/must/not/be/resolved")
        with patch(
            "branespace.app.services.governance.capabilities.invocation_preflights.queries."
            "inspect_capability_admission"
        ) as admission:
            result = inspect_capability_invocation_preflight(
                home=home,
                caller_plugin_id="ai.example.caller",
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id="ai.example.agent",
            )

        self.assertEqual(result.preflight_state, "command_denied")
        self.assertFalse(result.command_allowed)
        self.assertEqual(result.preflight_reason, GENERIC_AGENT_RUN_UNSUPPORTED_REASON)
        self.assertIsNone(result.app_home)
        admission.assert_not_called()

    def test_envelope_denies_before_payload_processing_or_preflight(self) -> None:
        with (
            patch(
                "branespace.app.services.governance.capabilities.invocation_envelopes.queries."
                "freeze_invocation_json_object"
            ) as freeze_payload,
            patch(
                "branespace.app.services.governance.capabilities.invocation_envelopes.queries."
                "inspect_capability_invocation_preflight"
            ) as preflight,
        ):
            result = prepare_capability_invocation_envelope(
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller remains unvalidated ",
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=" padded provider remains unvalidated ",
            )

        self.assertEqual(result.preparation_state, "command_denied")
        self.assertEqual(result.preparation_reason, GENERIC_AGENT_RUN_UNSUPPORTED_REASON)
        self.assertIsNone(result.payload_error)
        freeze_payload.assert_not_called()
        preflight.assert_not_called()

    def test_direct_invocation_denies_without_preparation(self) -> None:
        with patch(
            "branespace.app.services.governance.capabilities.invocations.queries."
            "prepare_capability_provider_invocation"
        ) as prepare:
            result = invoke_capability_provider(
                storage_provider=object(),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id="ai.example.caller",
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id="ai.example.agent",
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertEqual(result.invocation_reason, GENERIC_AGENT_RUN_UNSUPPORTED_REASON)
        self.assertIsNone(result.app_home)
        prepare.assert_not_called()

    def test_preparation_denies_without_runtime_loading(self) -> None:
        with patch(
            "branespace.app.services.governance.capabilities.admissions.queries.load_plugin_runtime_providers"
        ) as load_runtime:
            prepared = prepare_capability_provider_invocation(
                storage_provider=object(),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id="ai.example.caller",
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id="ai.example.agent",
            )

        self.assertEqual(prepared.preparation.preparation_state, "command_denied")
        self.assertIsNone(prepared.request_envelope)
        load_runtime.assert_not_called()

    def test_forged_prepared_invocation_is_denied_without_runtime_loading(self) -> None:
        preparation = SimpleNamespace(
            app_home=Path("/must/not/be/used"),
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id="ai.example.caller",
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            requested_provider_id="ai.example.agent",
            preparation_state="ready",
            preparation_reason="ready",
            request_envelope=None,
        )
        prepared = PreparedCapabilityProviderInvocation(
            preparation=preparation,
            request_envelope=None,
            response_envelope=None,
            plugin_source_roots=(),
        )

        with patch(
            "branespace.app.services.governance.capabilities.invocations.queries.load_plugin_runtime_providers"
        ) as load_runtime:
            result = invoke_prepared_capability_provider(prepared)

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertIsNone(result.app_home)
        self.assertIsNone(result.request_envelope)
        load_runtime.assert_not_called()

    def test_raw_untyped_executor_rejects_forged_ready_agent_preparation(self) -> None:
        preparation = SimpleNamespace(
            app_home=Path("/must/not/be/used"),
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id="ai.example.caller",
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            requested_provider_id="ai.example.agent",
            preparation_state="ready",
            preparation_reason="ready",
            request_envelope=None,
        )
        prepared = PreparedCapabilityProviderInvocation(
            preparation=preparation,
            request_envelope=None,
            response_envelope=None,
            plugin_source_roots=(),
        )

        with patch.object(invocation_queries, "load_plugin_runtime_providers") as load_runtime:
            result = invocation_queries._invoke_untyped_prepared_capability_provider(
                prepared,
                revalidate=False,
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertEqual(result.invocation_reason, GENERIC_AGENT_RUN_UNSUPPORTED_REASON)
        load_runtime.assert_not_called()

    def test_raw_provider_handler_sink_rejects_agent_before_context_or_handler(self) -> None:
        calls: list[object] = []
        preparation = SimpleNamespace(
            app_home=Path("/must/not/be/used"),
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id="ai.example.caller",
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            requested_provider_id="ai.example.agent",
        )
        request = CapabilityInvocationRequestEnvelope(
            invocation_id="forged-agent-invocation",
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id="ai.example.caller",
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            requested_provider_id="ai.example.agent",
            selected_provider_id="ai.example.agent",
            selected_provider_plugin_id="ai.example.agent_plugin",
            selected_capability_name=AGENT_RUN_CAPABILITY_NAME,
            selected_risk_class="high",
            payload={},
        )
        handler = SimpleNamespace(
            accepts_context=True,
            handler=lambda *_args: calls.append(object()),
        )

        with patch.object(
            invocation_membrane,
            "default_secret_vault_registry",
        ) as vault_registry:
            result = invocation_queries.invoke_provider_handler(
                preparation=preparation,
                request_envelope=request,
                handler_ref=handler,
                plugin_source_roots=(),
                vault=None,
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertEqual(calls, [])
        vault_registry.assert_not_called()

    def test_raw_provider_sink_rejects_agent_handler_with_forged_non_agent_envelope(self) -> None:
        calls: list[object] = []
        preparation = SimpleNamespace(
            app_home=Path("/must/not/be/used"),
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id="ai.example.caller",
            capability_name="example.echo",
            requested_provider_id="ai.example.agent",
        )
        request = CapabilityInvocationRequestEnvelope(
            invocation_id="forged-non-agent-invocation",
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id="ai.example.caller",
            capability_name="example.echo",
            requested_provider_id="ai.example.agent",
            selected_provider_id="ai.example.agent",
            selected_provider_plugin_id="ai.example.agent_plugin",
            selected_capability_name="example.echo",
            selected_risk_class="high",
            payload={},
        )
        handler = SimpleNamespace(
            accepts_context=True,
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            handler=lambda *_args: calls.append(object()),
        )

        result = invocation_queries.invoke_provider_handler(
            preparation=preparation,
            request_envelope=request,
            handler_ref=handler,
            plugin_source_roots=(),
            vault=None,
        )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertEqual(calls, [])

    def test_traced_invocation_denies_without_invocation_or_trace_work(self) -> None:
        with patch(
            "branespace.app.services.governance.capabilities.invocation_traces.commands."
            "invoke_capability_provider"
        ) as invoke:
            result = invoke_capability_provider_with_trace(
                storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id="ai.example.caller",
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id="ai.example.agent",
            )

        self.assertEqual(result.invocation_result.invocation_state, "command_denied")
        self.assertEqual(result.trace_state, "skipped")
        self.assertIsNone(result.trace_event_id)
        invoke.assert_not_called()

    def test_trace_wrapper_rejects_forged_agent_result_before_database_inspection(self) -> None:
        forged = CapabilityProviderInvocationResult(
            app_home=Path("/must/not/be/inspected"),
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id="ai.example.caller",
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            requested_provider_id="ai.example.agent",
            invocation_state="succeeded",
            invocation_reason="forged",
            preparation=None,
            request_envelope=None,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
        with patch(
            "branespace.app.services.governance.capabilities.invocation_traces.commands.connection_storage"
        ) as connection_storage:
            result = trace_capability_provider_invocation_result(forged)

        self.assertEqual(result.invocation_result.invocation_state, "command_denied")
        self.assertEqual(result.trace_state, "skipped")
        connection_storage.assert_not_called()

    def test_local_http_denies_before_preparation_or_idempotency(self) -> None:
        with (
            patch(
                "branespace.app.services.governance.local_access.http_capability_invocations.commands."
                "prepare_local_http_capability_provider_invocation"
            ) as prepare,
            patch(
                "branespace.app.services.governance.local_access.http_capability_invocations.commands."
                "reserve_command_idempotency"
            ) as reserve,
        ):
            result = invoke_capability_from_local_http(
                home=Path("/must/not/be/resolved"),
                authority_scope="must-not-be-processed",
                idempotency_key="must-not-be-reserved",
                caller_plugin_id="ai.example.caller",
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                payload=object(),
                provider_id="ai.example.agent",
                storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
            )

        self.assertEqual(result.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(result.result_state, "command_denied")
        self.assertEqual(result.result_reason, GENERIC_AGENT_RUN_UNSUPPORTED_REASON)
        self.assertIsNone(result.idempotency_state)
        prepare.assert_not_called()
        reserve.assert_not_called()

    def test_invalid_origin_still_wins_before_generic_agent_rejection(self) -> None:
        result = invoke_capability_provider(
            storage_provider=object(),
            home=Path("/must/not/be/resolved"),
            caller_plugin_id=" padded caller ",
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            command_origin="plugin.runtime",
            payload=object(),
            provider_id=" padded provider ",
        )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertIn("not allowed from origin plugin.runtime", result.invocation_reason)
        self.assertNotEqual(result.invocation_reason, GENERIC_AGENT_RUN_UNSUPPORTED_REASON)


if __name__ == "__main__":
    unittest.main()
