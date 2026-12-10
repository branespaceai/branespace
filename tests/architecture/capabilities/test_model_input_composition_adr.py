"""Accepted optional model-input composition preserves existing package boundaries."""

from __future__ import annotations

import ast
import inspect
import json
import unittest

from tools.repository.repository_paths import REPOSITORY_ROOT


class InstructionModelInputAdrTests(unittest.TestCase):
    def test_new_model_shape_keeps_legacy_context_and_response(self) -> None:
        models_manifest = json.loads(
            (REPOSITORY_ROOT / "plugins/core.models/plugin.json").read_text(encoding="utf-8")
        )
        runtime_manifest = json.loads(
            (REPOSITORY_ROOT / "plugins/core.agent_runtime/plugin.json").read_text(encoding="utf-8")
        )
        packages = {
            item["contract_id"]: item
            for manifest in (models_manifest, runtime_manifest)
            for item in manifest["capabilities"]["contracts"]
        }
        old = packages["model.infer.contextual_tools.v2"]
        new = packages["model.infer.contextual_tools.v3"]
        self.assertEqual(new["response_schema"], old["response_schema"])
        schema = new["request_schema"]["schema"]
        previous = old["request_schema"]["schema"]
        self.assertEqual(set(schema["properties"]), set(previous["properties"]) | {"instructions"})
        self.assertEqual(set(schema["required"]), set(previous["required"]) | {"instructions"})
        self.assertEqual(schema["properties"]["schema_version"], {"type": "integer", "const": 3})
        self.assertEqual(
            schema["properties"]["instructions"],
            {"type": "string", "minLength": 1},
        )
        for field in set(previous["properties"]) - {"schema_version"}:
            self.assertEqual(schema["properties"][field], previous["properties"][field])
        profile = "agent.run.sequential.conversation_contextual_function_tools_trusted_host."
        for role in ("request_schema", "response_schema"):
            self.assertEqual(packages[profile + "v3"][role], packages[profile + "v2"][role])


class ModelArgumentNormalizationAdrTests(unittest.TestCase):
    def test_sdk_has_only_the_exact_pure_public_surface(self) -> None:
        from branespace.plugin_api.runtime.agent_tool_contributions_v1 import model_arguments

        self.assertEqual(
            model_arguments.__all__,
            ("ToolArgumentsJSONError", "normalize_tool_arguments_json"),
        )
        self.assertTrue(issubclass(model_arguments.ToolArgumentsJSONError, ValueError))
        self.assertEqual(
            tuple(inspect.signature(model_arguments.normalize_tool_arguments_json).parameters),
            ("raw", "max_bytes"),
        )
        tree = ast.parse(inspect.getsource(model_arguments))
        imports = {
            name
            for node in ast.walk(tree)
            for name in (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module]
                if isinstance(node, ast.ImportFrom) and node.module
                else []
            )
        }
        self.assertLessEqual(imports, {"__future__", "json", "re"})

    def test_optional_normalization_does_not_relax_core_json_admission(self) -> None:
        from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
        from branespace.kernel.domain.tools.agent.values.primitives import (
            AgentToolContractValidationError,
        )
        from branespace.plugin_api.runtime.agent_tool_contributions_v1.model_arguments import (
            normalize_tool_arguments_json,
        )

        source = "{x:123,}"
        with self.assertRaises(AgentToolContractValidationError):
            parse_bounded_json(source)
        normalized = normalize_tool_arguments_json(source, max_bytes=64)
        self.assertEqual(normalized, '{"x":123}')
        self.assertEqual(parse_bounded_json(normalized), {"x": 123})


if __name__ == "__main__":
    unittest.main()
