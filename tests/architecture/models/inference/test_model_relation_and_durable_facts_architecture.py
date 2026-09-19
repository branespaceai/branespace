from __future__ import annotations

import ast
import unittest
from pathlib import Path

from tests.support.architecture.http_routes import (
    registered_http_route_path_methods,
)
from tests.support.architecture.paths import (
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    PROJECT_ROOT,
    http_route_source_paths,
    python_source_and_plugin_manifest_files_under,
)
from tests.support.architecture.web_shell import (
    SHELL_WEB_ROOT,
    shell_web_source_map,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_delegated_model_inference_relation_literal_stays_contract_scoped(
        self,
    ) -> None:
        relation_type = "core.model_invocation.delegated_model_inference"
        allowed_manifest_path = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"
        allowed_contract_path = (
            PROJECT_ROOT / "branespace/app/services/models/inference/contracts.py"
        )
        allowed_non_runtime_roots = (
            PROJECT_ROOT / "docs",
            PROJECT_ROOT / "tests",
        )

        offenders: list[str] = []
        for path in python_source_and_plugin_manifest_files_under(PROJECT_ROOT):
            if any(path.is_relative_to(root) for root in allowed_non_runtime_roots):
                continue
            if path in {allowed_manifest_path, allowed_contract_path}:
                continue
            if relation_type in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])

    def test_delegated_model_inference_inspection_has_no_cli_http_or_shell_surface(
        self,
    ) -> None:
        forbidden_terms = (
            "inspect_model_invocation_delegated_model_inference_links",
            "inspect_delegated_model_inference_trace_parent_links",
            "delegated-model-inference",
            "delegated_model_inference",
            "core.model_invocation.delegated_model_inference",
        )
        checked_roots = (
            PACKAGE_ROOT / "app" / "cli",
            PACKAGE_ROOT / "app" / "server",
            HTTP_SURFACE_ROOT,
            SHELL_WEB_ROOT,
        )
        offenders: list[str] = []

        for root in checked_roots:
            for path in python_source_and_plugin_manifest_files_under(root):
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{relative} contains {term}")
            if root == SHELL_WEB_ROOT and root.exists():
                for path in sorted(root.rglob("*")):
                    if not path.is_file() or path.suffix not in {".ts", ".tsx", ".js", ".jsx"}:
                        continue
                    relative = path.relative_to(PROJECT_ROOT)
                    source = path.read_text(encoding="utf-8", errors="ignore")
                    for term in forbidden_terms:
                        if term in source:
                            offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_model_capability_request_causality_relation_literal_stays_runtime_scoped(
        self,
    ) -> None:
        relation_type = "core.model_invocation.requested_capability_invocation"
        allowed_manifest_path = PROJECT_ROOT / "plugins" / "core.conversations" / "plugin.json"
        allowed_contract_path = (
            PROJECT_ROOT
            / "branespace"
            / "app"
            / "services"
            / "conversations"
            / "contracts/identities.py"
        )
        allowed_non_runtime_roots = (
            PROJECT_ROOT / "docs",
            PROJECT_ROOT / "tests",
        )

        offenders: list[str] = []
        for path in python_source_and_plugin_manifest_files_under(PROJECT_ROOT):
            if any(path.is_relative_to(root) for root in allowed_non_runtime_roots):
                continue
            if path in {allowed_manifest_path, allowed_contract_path}:
                continue
            if relation_type in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])

    def test_model_capability_request_causality_has_no_http_shell_or_tool_runtime(
        self,
    ) -> None:
        forbidden_terms = (
            "record-model-capability-request",
            "record_model_capability_request_causality",
            "conversations causality",
            "conversations turn-step",
            "inspect_turn_step_chain",
            "inspect_model_invocation_capability_request_links",
            "inspect_capability_invocation_model_request_links",
            "CONVERSATION_RECORD_MODEL_CAPABILITY_REQUEST_COMMAND",
            "kernel.conversations.record_model_capability_request",
            "core.model_invocation.requested_capability_invocation",
        )
        checked_roots = (
            HTTP_SURFACE_ROOT,
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "app" / "services" / "models" / "inference",
            PACKAGE_ROOT / "app/services/capabilities/invocations",
            PACKAGE_ROOT / "app" / "services" / "plugin_runtime",
        )
        offenders: list[str] = []

        for root in checked_roots:
            for path in python_source_and_plugin_manifest_files_under(root):
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{relative} contains {term}")
                if HTTP_SURFACE_ROOT in path.parents:
                    for route_path, method in sorted(registered_http_route_path_methods(path)):
                        normalized_route_path = route_path.casefold()
                        if "conversation" in normalized_route_path and (
                            "capability" in normalized_route_path
                            or "model" in normalized_route_path
                            or "causality" in normalized_route_path
                            or "turn-step" in normalized_route_path
                            or "turn_step" in normalized_route_path
                        ):
                            offenders.append(f"{relative} registers {method} {route_path}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").rglob("*.sql")
        )
        for term in (
            "model_capability_request",
            "requested_capability_invocation",
            "turn_step_chain",
            "tool_calls",
            "tool_results",
        ):
            if term in migration_text:
                offenders.append(f"sqlite migration contains {term}")

        self.assertEqual(offenders, [])


class DurableModelInvocationFactsArchitectureTests(unittest.TestCase):
    def _string_literal_values(self, path: Path) -> tuple[str, ...]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        return tuple(
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )

    def test_adr_080_adds_no_model_invocation_projection_or_migration(self) -> None:
        sequential_read_adapter = (
            Path("data_layer") / "sqlite" / "agent_run_delegations" / "inspection.py"
        )
        offenders = []
        for path in sorted((PACKAGE_ROOT / "data_layer" / "sqlite").rglob("*")):
            if "__pycache__" in path.parts or not path.is_file():
                continue
            relative_path = path.relative_to(PACKAGE_ROOT)
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
            if "model_invocation" in text or "model invocation" in text:
                if relative_path == sequential_read_adapter:
                    self.assertIn("connect_readonly_database", text)
                    mutation_prefixes = (
                        "alter ",
                        "create ",
                        "delete ",
                        "drop ",
                        "insert ",
                        "replace ",
                        "update ",
                    )
                    sql_literals = self._string_literal_values(path)
                    self.assertEqual(
                        [
                            literal
                            for literal in sql_literals
                            if literal.lstrip().casefold().startswith(mutation_prefixes)
                        ],
                        [],
                    )
                    continue
                offenders.append(str(relative_path))

        self.assertEqual(offenders, [])

    def test_adr_080_adds_no_http_model_invocation_routes(self) -> None:
        route_terms = ("model-invocation", "model_invocation", "model/invocation")
        offenders = []
        for path in http_route_source_paths():
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if any(term in route_path for term in route_terms):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} registers {method} {route_path}"
                    )

        self.assertEqual(offenders, [])

    def test_adr_080_model_invocation_event_code_has_no_content_persistence_terms(
        self,
    ) -> None:
        checked_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "models" / "model_invocations.py",
            PACKAGE_ROOT / "app" / "services" / "models" / "inference" / "invocation_events.py",
        )
        forbidden_terms = (
            "prompt",
            "output",
            "output_text",
            "model_output",
            "completion",
            "input_blocks",
            "output_blocks",
            "secret_ref",
            "api_key",
            "raw_secret",
            "provider_request",
            "provider_response",
            "response_body",
            "request_body",
            "headers",
            "credential_path",
            "file_path",
            "object_payload",
            "object_path",
            "object_location",
        )
        offenders = []
        for path in checked_paths:
            # Scan string literals only so defensive validator identifiers stay allowed.
            literal_values = self._string_literal_values(path)
            for term in forbidden_terms:
                if any(term in literal_value for literal_value in literal_values):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} contains {term}")

        self.assertEqual(offenders, [])
