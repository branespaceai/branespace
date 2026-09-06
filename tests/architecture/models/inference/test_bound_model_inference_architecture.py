from __future__ import annotations

import ast
import unittest

from branespace.app.services.capabilities.invocation_preflights import (
    decide_capability_invocation_command,
)
from branespace.app.services.local_access.http_capability_invocations.commands import (
    invoke_capability_from_local_http,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from tools.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

BOUND_MODULE = PROJECT_ROOT / "branespace/app/services/models/inference/bound_invocations.py"
MODEL_INFERENCE_INIT = BOUND_MODULE.parent / "__init__.py"
CAPABILITY_INVOCATIONS = (
    PROJECT_ROOT / "branespace/app/services/capabilities/invocations/queries.py"
)


class BoundModelInferenceArchitectureTests(unittest.TestCase):
    def test_bound_executor_is_private_model_native_and_memory_blind(self) -> None:
        source = BOUND_MODULE.read_text(encoding="utf-8")
        tree = ast.parse(source)
        all_assignment = next(
            node
            for node in tree.body
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "__all__"
        )
        self.assertEqual(ast.literal_eval(all_assignment.value), ())
        self.assertFalse(
            any(
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
                and not node.name.startswith("_")
                for node in tree.body
            )
        )

        imported_modules = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_modules.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported_modules.append(node.module)
        forbidden_prefixes = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.agent_runs",
            "branespace.app.services.memory",
            "branespace.surfaces",
            "plugins",
        )
        self.assertEqual(
            tuple(module for module in imported_modules if module.startswith(forbidden_prefixes)),
            (),
        )

        init_source = MODEL_INFERENCE_INIT.read_text(encoding="utf-8")
        self.assertNotIn("bound_invocations", init_source)
        self.assertNotIn("PresealedModelInferenceChild", init_source)
        self.assertNotIn("invoke_presealed_model_inference", init_source)

    def test_executor_accepts_only_exact_host_authored_inputs(self) -> None:
        tree = ast.parse(BOUND_MODULE.read_text(encoding="utf-8"))
        function = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_invoke_presealed_model_inference"
        )
        self.assertEqual(function.args.posonlyargs, [])
        self.assertEqual(function.args.args, [])
        self.assertIsNone(function.args.vararg)
        self.assertIsNone(function.args.kwarg)
        self.assertEqual(
            tuple(
                (argument.arg, ast.unparse(argument.annotation))
                for argument in function.args.kwonlyargs
            ),
            (
                ("app_home", "Path"),
                ("plugin_source_roots", "tuple[Path, ...]"),
                ("child", "_PresealedModelInferenceChild"),
                ("text_inputs", "tuple[str, ...]"),
                ("artifact_inputs", "tuple[object, ...]"),
                ("max_output_tokens", "int | None"),
                ("command_origin", "str"),
                ("vault", "SecretVault | None"),
                ("pre_provider_revalidation", "Callable[[], str | None]"),
            ),
        )
        self.assertEqual(
            [
                ast.unparse(value) if value is not None else None
                for value in function.args.kw_defaults
            ],
            [None, None, None, None, "()", None, None, None, None],
        )
        self.assertEqual(
            ast.unparse(function.returns),
            "_BoundModelInferenceInvocationResult",
        )
        parameter_names = {argument.arg for argument in function.args.kwonlyargs}
        self.assertTrue(
            parameter_names.isdisjoint(
                {
                    "binding",
                    "downstream_provider_id",
                    "model_id",
                    "payload",
                    "provider_id",
                    "route",
                }
            )
        )

        classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
        expected_fields = {
            "_PresealedModelInferenceChild": (
                ("caller_activation", "ActivatedPluginManifestDigest"),
                ("provider", "ActiveCapabilityProviderDescriptor"),
                ("provider_activation", "ActivatedPluginManifestDigest"),
                ("provider_contract", "ProviderContractSidecarResult"),
                ("authority_scope", "ModelInferenceAuthorityScope"),
                ("binding_context", "ModelInferenceProviderBindingContext"),
            ),
            "_BoundModelInferenceInvocationResult": (
                ("invocation_state", "str"),
                ("invocation_reason", "str"),
                ("response", "ModelInferenceResponse | None"),
            ),
        }
        for class_name, expected in expected_fields.items():
            with self.subTest(class_name=class_name):
                fields = tuple(
                    (statement.target.id, ast.unparse(statement.annotation))
                    for statement in classes[class_name].body
                    if isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                )
                self.assertEqual(fields, expected)

        result_fields = {
            field_name for field_name, _ in expected_fields["_BoundModelInferenceInvocationResult"]
        }
        self.assertTrue(
            result_fields.isdisjoint(
                {
                    "app_home",
                    "binding",
                    "handler",
                    "path",
                    "prepared",
                    "request_envelope",
                    "runtime",
                    "vault",
                }
            )
        )

    def test_executor_has_one_exact_typed_sink_and_no_routing_invoker(self) -> None:
        source = BOUND_MODULE.read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_symbols = (
            "invoke_model_inference(",
            "invoke_prepared_model_inference_provider(",
            "prepare_model_inference_provider_invocation(",
        )
        for symbol in forbidden_symbols:
            self.assertNotIn(symbol, source)

        sink_calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_invoke_typed_model_inference_provider"
        ]
        self.assertEqual(len(sink_calls), 1)
        self.assertEqual(
            tuple(keyword.arg for keyword in sink_calls[0].keywords),
            ("expected_command_origin", "expected_authority_scope"),
        )

        query_tree = ast.parse(CAPABILITY_INVOCATIONS.read_text(encoding="utf-8"))
        sink = next(
            node
            for node in query_tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_invoke_typed_model_inference_provider"
        )
        self.assertEqual(
            tuple(argument.arg for argument in sink.args.kwonlyargs),
            ("expected_command_origin", "expected_authority_scope"),
        )
        self.assertEqual(sink.args.kw_defaults, [None, None])

    def test_public_generic_command_remains_cli_only(self) -> None:
        cli = decide_capability_invocation_command(command_origin=LOCAL_CLI_COMMAND_ORIGIN)
        http = invoke_capability_from_local_http(
            home=None,
            authority_scope="architecture-test",
            idempotency_key="architecture-test",
            caller_plugin_id="ai.branespace.architecture.caller",
            capability_name="model.infer",
            payload={},
        )

        self.assertTrue(cli.allowed)
        self.assertEqual(http.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(http.result_state, "command_denied")


if __name__ == "__main__":
    unittest.main()
