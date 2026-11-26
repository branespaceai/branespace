from __future__ import annotations

import ast
import unittest

from branespace.app.services.models.embedding.commands import (
    MODEL_EMBEDDING_COMMAND_POLICY,
    MODEL_EMBEDDING_INVOKE_COMMAND,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandRequest,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

BOUND_MODULE = PROJECT_ROOT / "branespace/app/services/models/embedding/bound_invocations.py"
BOUND_TYPES = BOUND_MODULE.with_name("bound_types.py")
MODEL_EMBEDDING_INIT = BOUND_MODULE.parent / "__init__.py"
CAPABILITY_INVOCATIONS = (
    PROJECT_ROOT / "branespace/app/services/governance/capabilities/invocations/queries.py"
)


class BoundModelEmbeddingArchitectureTests(unittest.TestCase):
    def test_embedding_persistence_requires_runtime_and_has_no_concrete_adapter_imports(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.services.models.embedding import (
            bound_storage,
            commands,
            invocation_events,
            provider_artifact_compatibility,
        )

        for operation in (
            bound_storage._exact_grant_state,
            bound_storage.read_exact_embedding_grant,
            commands._exact_embedding_grant_state,
            invocation_events.record_model_embedding_started_event,
            invocation_events.record_model_embedding_terminal_event,
            provider_artifact_compatibility.resolve_compatible_model_embedding_vector_space,
        ):
            self.assertIs(
                signature(operation).parameters["runtime_snapshot"].default, Parameter.empty
            )
        for module in (bound_storage, commands, invocation_events, provider_artifact_compatibility):
            tree = ast.parse(Path(module.__file__).read_text())
            imports = [
                node.module
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module
            ] + [
                item.name
                for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for item in node.names
            ]
            self.assertFalse(any(name.startswith("branespace.data_layer") for name in imports))

    def test_long_input_amendment_preserves_provider_and_authority_boundaries(self) -> None:
        decision = (
            PROJECT_ROOT
            / "docs/adr/decisions/models/ADR-081-official-model-provider-runtime-boundary.md"
        ).read_text(encoding="utf-8")
        normalized = " ".join(decision.split())
        for invariant in (
            "selected model's advertised context metadata",
            "No chunk text may be omitted",
            "server-side truncation stays disabled",
            "commit the chunk recipe and capacity to its preprocessing identity",
            "Each native batch rechecks operation-scoped authority and connection identity",
            "never retries a dispatched batch",
            "one-vector-per-input cardinality are unchanged",
        ):
            self.assertIn(invariant, normalized)
        register = (PROJECT_ROOT / "docs/adr/README.md").read_text(encoding="utf-8")
        self.assertIn("model-metadata-sized chunk preprocessing in embedding providers", register)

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
        )
        self.assertEqual(
            tuple(module for module in imported_modules if module.startswith(forbidden_prefixes)),
            (),
        )

        init_source = MODEL_EMBEDDING_INIT.read_text(encoding="utf-8")
        self.assertNotIn("bound_invocations", init_source)
        self.assertNotIn("PresealedModelEmbeddingChild", init_source)
        self.assertNotIn("invoke_presealed_model_embedding", init_source)

    def test_executor_accepts_only_exact_host_authored_inputs(self) -> None:
        tree = ast.parse(BOUND_MODULE.read_text(encoding="utf-8"))
        function = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_invoke_presealed_model_embedding"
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
                ("child", "_PresealedModelEmbeddingChild"),
                ("text_inputs", "tuple[str, ...]"),
                ("material_inputs", "tuple | None"),
                ("command_origin", "str"),
                ("vault", "SecretVault | None"),
                ("pre_provider_revalidation", "Callable[[], str | None]"),
                ("before_provider_dispatch", "Callable[[], str | None] | None"),
                ("_mounted_runtime", "MountedPluginRuntime | None"),
                ("_operation_inputs", "_EmbeddingOperationInputs | None"),
            ),
        )
        self.assertEqual(
            tuple(
                None if value is None else ast.unparse(value) for value in function.args.kw_defaults
            ),
            (None, None, None, "()", "None", None, None, None, "None", "None", "None"),
        )
        self.assertIsNotNone(function.returns)
        assert function.returns is not None
        self.assertEqual(ast.unparse(function.returns), "_BoundModelEmbeddingInvocationResult")

        types_tree = ast.parse(BOUND_TYPES.read_text(encoding="utf-8"))
        classes = {node.name: node for node in types_tree.body if isinstance(node, ast.ClassDef)}
        expected_fields = {
            "_PresealedModelEmbeddingChild": (
                (
                    "binding",
                    "ModelEmbeddingOperationBindingContext | MultimodalEmbeddingTargetBinding",
                ),
                (
                    "authority_scope",
                    "ModelEmbeddingAuthorityScope | ModelMultimodalProjectionAuthorityScope",
                ),
                ("purpose", "str"),
            ),
            "_BoundModelEmbeddingInvocationResult": (
                ("invocation_state", "str"),
                ("invocation_reason", "str"),
                ("response", "ModelEmbeddingResponse | ModelMultimodalEmbeddingResponse | None"),
                ("no_entry", "_EmbeddingNoEntryProof | None"),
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
            field_name for field_name, _ in expected_fields["_BoundModelEmbeddingInvocationResult"]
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
                    "vector",
                }
            )
        )

    def test_public_embedding_policy_remains_cli_only(self) -> None:
        cli = MODEL_EMBEDDING_COMMAND_POLICY.decide(
            CommandRequest(
                command_name=MODEL_EMBEDDING_INVOKE_COMMAND,
                origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        )
        http = MODEL_EMBEDDING_COMMAND_POLICY.decide(
            CommandRequest(
                command_name=MODEL_EMBEDDING_INVOKE_COMMAND,
                origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        )
        self.assertTrue(cli.allowed)
        self.assertFalse(http.allowed)
        for origin in ("remote.channel", "internal.fixture.bound_parent", "plugin.runtime"):
            denied = MODEL_EMBEDDING_COMMAND_POLICY.decide(
                CommandRequest(command_name=MODEL_EMBEDDING_INVOKE_COMMAND, origin=origin)
            )
            self.assertFalse(denied.allowed, origin)

        tree = ast.parse(CAPABILITY_INVOCATIONS.read_text(encoding="utf-8"))
        function = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_invoke_typed_model_embedding_provider"
        )
        self.assertEqual(
            tuple(argument.arg for argument in function.args.kwonlyargs),
            (
                "expected_command_origin",
                "operation_authority_guard",
                "before_provider_dispatch",
                "claim_dispatch",
                "_after_dispatch_child_check",
                "_entry_observation",
            ),
        )
        self.assertEqual(
            tuple(
                None if value is None else ast.unparse(value) for value in function.args.kw_defaults
            ),
            (None, "None", "None", "None", "None", "None"),
        )


if __name__ == "__main__":
    unittest.main()
