from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support.architecture.http_routes import registered_http_route_path_methods
from tests.support.architecture.import_references import (
    imported_module_names,
    imports_forbidden_prefix,
    normalized_dependency_name,
)
from tests.support.architecture.paths import (
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    PROJECT_ROOT,
    python_source_files,
)
from tests.support.architecture.provider_snapshot_references import (
    provider_private_reference_offenders,
)
from tests.support.architecture.web_shell import (
    shell_web_source_map,
    source_without_governed_model_projection_symbols,
)


class ModelInferenceArchitectureTests(unittest.TestCase):
    def test_core_model_inference_uses_no_provider_sdk_or_network_client(self) -> None:
        forbidden_import_prefixes = (
            "openai",
            "anthropic",
            "google.genai",
            "google.generativeai",
            "google.cloud.aiplatform",
            "requests",
            "httpx",
            "aiohttp",
            "vertexai",
        )
        forbidden_dependency_names = frozenset(
            {
                "openai",
                "anthropic",
                "google-genai",
                "google-generativeai",
                "google-cloud-aiplatform",
                "requests",
                "httpx",
                "aiohttp",
            }
        )
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_import_prefixes):
                    offenders.append(f"{relative_path} imports {imported_name}")

        pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        dependencies = list(pyproject["project"].get("dependencies", ()))
        for group_name, group_dependencies in (
            pyproject["project"].get("optional-dependencies", {}).items()
        ):
            if group_name != "dev":
                dependencies.extend(group_dependencies)

        for dependency in dependencies:
            dependency_name = normalized_dependency_name(dependency)
            if dependency_name in forbidden_dependency_names:
                offenders.append(f"pyproject.toml declares dependency {dependency_name}")

        self.assertEqual(offenders, [])

    def test_model_inference_does_not_add_a_direct_http_or_web_shell_surface(self) -> None:
        route_terms = (
            "model-infer",
            "model_infer",
            "model/infer",
            "model-inference",
            "model_inference",
            "model/inference",
        )
        web_shell_terms = (
            *route_terms,
            "invokeModelInference",
            "invokeModelInfer",
            "ModelInference",
            "ModelInfer",
            "modelInference",
            "modelInfer",
        )
        offenders = []
        if HTTP_SURFACE_ROOT.exists():
            for path in sorted(HTTP_SURFACE_ROOT.rglob("*.py")):
                if "__pycache__" in path.parts:
                    continue
                for route_path, method in sorted(registered_http_route_path_methods(path)):
                    normalized_route_path = route_path.casefold()
                    if any(term in normalized_route_path for term in route_terms):
                        offenders.append(
                            f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                        )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            source = source_without_governed_model_projection_symbols(relative_path, source)
            normalized_source = source.casefold()
            if any(term.casefold() in normalized_source for term in web_shell_terms):
                offenders.append(str(Path("shell") / "web" / "src" / relative_path))

        self.assertEqual(offenders, [])

    def test_model_inference_projection_allowances_keep_forbidden_surfaces_visible(self) -> None:
        projection = "bridge/agents/agentRunProjections.ts"
        grants = "bridge/functionTools/authority/functionToolGrantResponses.ts"
        admitted = {
            projection: 'const MODEL_INFER_CAPABILITY = "model.infer";',
            grants: 'if (item.effectClass !== "model_inference") invalid();',
        }
        forbidden = (
            (projection, 'fetch("/api/v1/model-infer");'),
            (projection, 'fetch("/api/v1/MODEL_INFER_CAPABILITY");'),
            (projection, "invokeModelInference();"),
            (projection, "const MODEL_INFER_CAPABILITY_ROUTE = 1;"),
            (grants, 'fetch("/api/v1/model_inference");'),
            (grants, 'const route = "model_inference";'),
            (projection, "const $MODEL_INFER_CAPABILITY = 1;"),
            (projection, "const MODEL_INFER_CAPABILITY$ = 1;"),
            (grants, 'if (other.item.effectClass !== "model_inference") invalid();'),
            ("bridge/unadmitted.ts", admitted[projection]),
            ("bridge/unadmitted.ts", admitted[grants]),
        )
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch(f"{__name__}.HTTP_SURFACE_ROOT", Path(tmpdir)),
        ):
            with patch(f"{__name__}.shell_web_source_map", return_value=admitted):
                self.test_model_inference_does_not_add_a_direct_http_or_web_shell_surface()
            for relative_path, source in forbidden:
                with (
                    self.subTest(path=relative_path, source=source),
                    patch(
                        f"{__name__}.shell_web_source_map",
                        return_value={relative_path: source},
                    ),
                    self.assertRaises(AssertionError),
                ):
                    self.test_model_inference_does_not_add_a_direct_http_or_web_shell_surface()


class FirstPartyProviderBoundaryArchitectureTests(unittest.TestCase):
    def test_concrete_provider_identities_stay_out_of_kernel_data_http_and_shell(self) -> None:
        forbidden_terms = (
            "ai.branespace.provider.openai.default",
            "ai.branespace.provider.openai.embedding",
            "ai.branespace.provider.openai.connection.account",
            "ai.branespace.provider.ollama.local",
            "ai.branespace.provider.ollama.embedding",
            "ai.branespace.provider.ollama.connection.runtime",
        )
        offenders = []
        for root in (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            HTTP_SURFACE_ROOT,
        ):
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if (
                    not path.is_file()
                    or "__pycache__" in path.parts
                    or path.suffix not in {".py", ".json", ".md", ".ts", ".tsx", ".js"}
                ):
                    continue
                source = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            for term in forbidden_terms:
                if term in source:
                    offenders.append(
                        f"{Path('shell') / 'web' / 'src' / relative_path} contains {term}"
                    )

        self.assertEqual(offenders, [])

    def test_core_uses_only_public_boundaries_for_first_party_provider_snapshots(self) -> None:
        self.assertEqual(provider_private_reference_offenders(), ())

    def test_private_provider_reference_guard_rejects_import_load_and_patch_bypasses(
        self,
    ) -> None:
        source = "\n".join(
            (
                "from tests.support.models.openai_runtime import load_openai_provider_module",
                "module = load_openai_provider_module()",
                "RuntimeArtifactModuleLoader.exec_module = fixture_exec_module",
                'implementation_path = "ollama_provider.py"',
            )
        )
        allowed_source = "\n".join(
            (
                "from branespace.app.services.extensions.runtime import load_plugin_runtime_providers",
                'plugin_id = "ai.branespace.provider.openai"',
                "runtime = load_plugin_runtime_providers(",
                "    home=app_home, plugin_source_roots=source_roots",
                ")",
            )
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            forbidden_path = root / "forbidden.py"
            allowed_path = root / "allowed.py"
            forbidden_path.write_text(source, encoding="utf-8")
            allowed_path.write_text(allowed_source, encoding="utf-8")
            offenders = provider_private_reference_offenders((forbidden_path,))
            allowed_offenders = provider_private_reference_offenders((allowed_path,))
            from tests.support.architecture import provider_snapshot_references

            layout = Path("tools/repository/layout_conventions.py")
            layout_source = (provider_snapshot_references.PROJECT_ROOT / layout).read_text()
            candidate = root / layout
            candidate.parent.mkdir(parents=True)
            with patch.object(provider_snapshot_references, "PROJECT_ROOT", root):
                candidate.write_text(layout_source)
                self.assertEqual(provider_private_reference_offenders((candidate,)), ())
                candidate.write_text(
                    layout_source + '\npath = "branespace_openai_http_transport.py"\n'
                )
                self.assertTrue(provider_private_reference_offenders((candidate,)))

        self.assertGreaterEqual(len(offenders), 4)
        self.assertEqual(allowed_offenders, ())

    def test_onboarding_catalog_expansion_and_shell_selection_hold_no_hardcoded_vendor_lists(
        self,
    ) -> None:
        forbidden_vendor_literals = (
            "ai.branespace.provider.openai",
            "ai.branespace.provider.anthropic",
            "ai.branespace.provider.gemini",
            "ai.branespace.provider.ollama",
            '"openai"',
            '"anthropic"',
            '"ollama"',
        )
        decoupled_paths = (
            PACKAGE_ROOT / "app" / "services" / "onboarding" / "provider_catalog.py",
            PACKAGE_ROOT / "app" / "services" / "onboarding" / "commands.py",
            PACKAGE_ROOT / "app" / "services" / "onboarding" / "command_values.py",
            PACKAGE_ROOT / "app" / "services" / "onboarding" / "plugin_readiness.py",
            PACKAGE_ROOT
            / "app"
            / "services"
            / "extensions"
            / "runtime"
            / "mounted"
            / "onboarding_expansion.py",
            PROJECT_ROOT
            / "shell"
            / "web"
            / "src"
            / "host"
            / "onboarding"
            / "providers"
            / "providerSelection.ts",
        )
        offenders = [
            f"{path.relative_to(PROJECT_ROOT)} contains {literal}"
            for path in decoupled_paths
            for source in (path.read_text(encoding="utf-8"),)
            for literal in forbidden_vendor_literals
            if literal in source
        ]
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
