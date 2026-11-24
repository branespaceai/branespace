from __future__ import annotations

import ast
import unittest

from branespace.app.services.governance.capabilities.invocation_preflights import (
    decide_capability_invocation_command,
)
from branespace.app.services.governance.local_access.http_capability_invocations.commands import (
    invoke_capability_from_local_http,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_inference import (
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
)
from tests.support.architecture.adr_corpus import ADR_DIRECTORY, adr_status
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

BOUND_MODULE = PROJECT_ROOT / "branespace/app/services/models/inference/bound_invocations.py"
MODEL_INFERENCE_INIT = BOUND_MODULE.parent / "__init__.py"
CAPABILITY_INVOCATIONS = (
    PROJECT_ROOT / "branespace/app/services/governance/capabilities/invocations/queries.py"
)


class BoundModelInferenceArchitectureTests(unittest.TestCase):
    def test_accepted_structured_memory_contract_keeps_bindings_independent(self) -> None:
        documents = {}
        for number in (71, 79, 81, 121):
            text = next(ADR_DIRECTORY.rglob(f"ADR-{number:03}-*.md")).read_text()
            self.assertEqual(adr_status(text), "Accepted")
            documents[number] = " ".join(text.split())
            self.assertIn("2026-09-15", text)
            self.assertIn("model.infer.structured.v1", text)
            self.assertNotIn("model.infer.structured.authority_scope.v1", text)
        contract = documents[71]
        for identity in (
            "model.infer.request.structured.v1",
            "model.infer.response.structured.v1",
            "model.infer.semantics.structured.v1",
            "model.result_schema.v1",
        ):
            self.assertIn(identity, contract)
        for bound in ("16,384", "524,288", "256 schema-node", "64 properties", "2 through 8"):
            self.assertIn(bound, contract)
        memory = documents[121]
        for clause in (
            "memory.operation.retention_inference_dependency.structured.v1",
            "without a new parent schema version",
            "_MemoryObserveStructuredProviderContext",
            "infer_retention_structured",
            "No grant is migrated, rewritten, revoked or automatically created",
            "Fresh Memory/outer binding admission is required, not a structured native-tools",
            "No new provider identity, handler facet or context discriminator",
        ):
            self.assertIn(clause, memory)
        for reason in (
            "model_result_max_output_tokens",
            "model_result_provider_stopped",
            "model_result_refused",
        ):
            self.assertIn(reason, documents[79])
        self.assertIn("new fixed reasons apply only to the exact structured package", documents[79])
        self.assertIn("At the host boundary, invalid returned structured envelopes", contract)
        self.assertIn("typed `provider_failed` classification", contract)
        self.assertIn("reaching the host remain `response_invalid`", documents[79])
        self.assertIn("including generated JSON or schema violations", documents[81])
        self.assertIn("fabricates an invalid envelope to signal failure", documents[81])
        self.assertIn("rather than omitted, weakened", contract)
        register = " ".join((ADR_DIRECTORY / "README.md").read_text().split())
        self.assertIn("structured-retention amendment", register)
        self.assertIn("native MCP profiles retain their main model/tool contracts", register)

    def test_structured_generation_is_portable_without_weakening_result_validation(self):
        documents = {
            number: " ".join(
                next(ADR_DIRECTORY.rglob(f"ADR-{number:03d}-*.md")).read_text().split()
            )
            for number in (71, 81, 121)
        }
        self.assertIn("native schema enforcement is optional", documents[71])
        self.assertIn("one implementation of the structured contract", documents[71])
        self.assertIn("not a new routing decision", documents[71])
        self.assertIn("must not enumerate model names", documents[81])
        self.assertIn("No prose search, best-effort JSON repair", documents[81])
        self.assertIn("still receives only canonical validated JSON", documents[121])
        self.assertNotIn("must request native schema constraints", documents[81])

    def test_ordinary_inference_cannot_acquire_structured_fields(self) -> None:
        original = {
            "schema_version": 1,
            "input": [{"type": "text", "text": "bounded fixture"}],
            "model": {"requested_model_id": "fixture-model"},
        }
        self.assertEqual(
            ModelInferenceRequest.from_payload(original).text_inputs, ("bounded fixture",)
        )
        for field in ("result_schema", "response_format"):
            with self.assertRaises(ModelInferenceContractValidationError):
                ModelInferenceRequest.from_payload(original | {field: {}})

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
            "branespace.app.services.agents.runs",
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

        contracts = ast.parse((BOUND_MODULE.parent / "_bound_contracts.py").read_text())
        classes = {
            node.name: node
            for module in (tree, contracts)
            for node in module.body
            if isinstance(node, ast.ClassDef)
        }
        expected_fields = {
            "_PresealedModelInferenceChild": (
                ("caller_activation", "ActivatedPluginManifestDigest"),
                ("provider", "ActiveCapabilityProviderDescriptor"),
                ("provider_activation", "ActivatedPluginManifestDigest"),
                ("provider_contract", "ProviderContractSidecarResult"),
                ("authority_scope", "ModelInferenceAuthorityScope"),
                ("binding_context", "ModelInferenceProviderBindingContext"),
                ("_runtime_snapshot", "PluginRuntimeLoadingResult | None"),
                ("_publication", "_PublishedRuntimeParticipant | None"),
                ("_storage_provider", "PluginRuntimeStorageProvider | None"),
            ),
            "_BoundModelInferenceInvocationResult": (
                ("invocation_state", "str"),
                ("invocation_reason", "str"),
                ("response", "ModelInferenceResponse | ModelInferenceStructuredResponse | None"),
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

        # Publication and storage are private process custody, never a new effect
        # input or a serialized part of the child's exact authority identity.
        child = classes["_PresealedModelInferenceChild"]
        for statement in child.body:
            if isinstance(statement, ast.AnnAssign) and statement.target.id in {
                "_runtime_snapshot",
                "_publication",
                "_storage_provider",
            }:
                self.assertIsInstance(statement.value, ast.Call)
                self.assertEqual(ast.unparse(statement.value.func), "field")
                self.assertEqual(
                    {
                        value.arg: ast.literal_eval(value.value)
                        for value in statement.value.keywords
                    },
                    {"default": None, "repr": False, "compare": False},
                )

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
            (
                "expected_command_origin",
                "expected_authority_scope",
                "native_model_request",
                "model_reasoning_effort",
                "operation_authority_guard",
                "connection_record_validator",
            ),
        )
        # ADR-071/081 prepared requests retain the same typed dispatch, with
        # exact native bytes and current operation/connection authority checks.
        self.assertEqual(
            {keyword.arg: ast.unparse(keyword.value) for keyword in sink_calls[0].keywords[2:]},
            {
                "native_model_request": "None if native is None else native.native_request",
                "model_reasoning_effort": "None if native is None else native.reasoning_effort",
                "operation_authority_guard": "native_current if native is not None else None",
                "connection_record_validator": (
                    "validate_connection if native is None else "
                    "native.connection_validator(native_current, fallback=validate_connection)"
                ),
            },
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
            (
                "expected_command_origin",
                "expected_authority_scope",
                "before_provider_dispatch",
                "native_model_request",
                "model_reasoning_effort",
                "operation_authority_guard",
                "connection_record_validator",
            ),
        )
        self.assertEqual(sink.args.kw_defaults[:2], [None, None])
        self.assertIsNone(ast.literal_eval(sink.args.kw_defaults[2]))
        self.assertEqual(
            ast.unparse(sink.args.kwonlyargs[2].annotation), "Callable[[], None] | None"
        )

    def test_public_generic_command_remains_cli_only(self) -> None:
        cli = decide_capability_invocation_command(command_origin=LOCAL_CLI_COMMAND_ORIGIN)
        for origin in ("remote.channel", "internal.fixture.bound_parent", "plugin.runtime"):
            self.assertFalse(decide_capability_invocation_command(command_origin=origin).allowed)
        http = invoke_capability_from_local_http(
            home=None,
            authority_scope="architecture-test",
            idempotency_key="architecture-test",
            caller_plugin_id="ai.branespace.architecture.caller",
            capability_name="model.infer",
            payload={},
            storage_provider=None,
        )

        self.assertTrue(cli.allowed)
        self.assertEqual(http.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(http.result_state, "command_denied")

    def test_internal_model_origin_clarification_preserves_outer_admission(self):
        documents = {}
        for number in (23, 170):
            text = next(ADR_DIRECTORY.rglob(f"ADR-{number:03d}-*.md")).read_text()
            self.assertEqual(adr_status(text), "Accepted")
            documents[number] = " ".join(text.split())
            self.assertIn("2026-09-27", text)
        self.assertIn("with ADR-170", documents[23])
        self.assertIn("with ADR-023", documents[170])
        self.assertIn("they do not maintain another list of admitted surfaces", documents[23])
        self.assertIn("Origin is provenance here, never a grant", documents[23])
        self.assertIn("remote origin label alone cannot authorize a call", documents[170])
        register = " ".join((ADR_DIRECTORY / "README.md").read_text().split())
        self.assertIn("coordinated ADR-023/170 origin clarification", register)
        self.assertIn("this admits no new public command origin or invocation route", register)


if __name__ == "__main__":
    unittest.main()
