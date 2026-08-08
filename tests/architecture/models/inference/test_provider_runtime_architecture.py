from __future__ import annotations

import json
import tomllib
import unittest
from pathlib import Path

from tests.support.architecture.http_routes import (
    registered_http_route_path_methods,
)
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
from tests.support.architecture.web_shell import (
    shell_web_source_map,
)


class ModelInferenceArchitectureTests(unittest.TestCase):
    def test_model_inference_first_slice_uses_no_provider_sdk_or_network_clients(
        self,
    ) -> None:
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


class OfficialModelProviderRuntimeArchitectureTests(unittest.TestCase):
    def test_openai_runtime_does_not_import_provider_sdks_or_third_party_http_clients(
        self,
    ) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "provider.openai"
        runtime_paths = (
            plugin_dir / "openai_provider.py",
            plugin_dir / "branespace_openai_http_transport.py",
        )
        forbidden_prefixes = (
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
        offenders = [
            (str(runtime_path.relative_to(PROJECT_ROOT)), imported_name)
            for runtime_path in runtime_paths
            for imported_name in imported_module_names(runtime_path)
            if imports_forbidden_prefix(imported_name, forbidden_prefixes)
        ]

        self.assertEqual(offenders, [])
        transport_source = runtime_paths[1].read_text(encoding="utf-8")
        self.assertIn("subprocess.Popen", transport_source)
        self.assertIn("sys.executable", transport_source)
        self.assertIn('"-I"', transport_source)
        self.assertIn('"-c"', transport_source)
        self.assertIn("shell=False", transport_source)
        self.assertNotIn('("openai",', transport_source)

    def test_openai_protocol_code_stays_in_openai_plugin_runtime(self) -> None:
        allowed = {
            Path("plugins/provider.openai/openai_provider.py"),
            Path("plugins/provider.openai/branespace_openai_http_transport.py"),
        }
        endpoint_literal = "api." + "openai.com/v1/responses"
        constant_literal = "OPENAI_" + "RESPONSES_URL"
        skipped_path_parts = frozenset(
            {
                "__pycache__",
                ".venv",
                "build",
                "dist",
                "generated",
                "node_modules",
                "tests",
                "venv",
            }
        )
        offenders = []
        for root in (PACKAGE_ROOT, PROJECT_ROOT / "plugins"):
            if not root.exists():
                continue
            for path in sorted(root.rglob("*.py")):
                relative = path.relative_to(PROJECT_ROOT)
                if relative in allowed:
                    continue
                if any(
                    part in skipped_path_parts or part.startswith(".") for part in relative.parts
                ):
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                if endpoint_literal in text or constant_literal in text:
                    offenders.append(str(relative))

        self.assertEqual(offenders, [])

    def test_openai_runtime_does_not_use_custom_base_url_setting(self) -> None:
        runtime_path = PROJECT_ROOT / "plugins" / "provider.openai" / "openai_provider.py"
        text = runtime_path.read_text(encoding="utf-8")

        self.assertNotIn("base_url", text)

    def test_openai_runtime_does_not_add_http_or_web_shell_model_surface(self) -> None:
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
        http_root = HTTP_SURFACE_ROOT
        if http_root.exists():
            for path in sorted(http_root.rglob("*.py")):
                if "__pycache__" in path.parts:
                    continue
                for route_path, method in sorted(registered_http_route_path_methods(path)):
                    normalized_route_path = route_path.casefold()
                    has_forbidden_route_term = any(
                        term in normalized_route_path for term in route_terms
                    )
                    has_openai_model_infer_route = (
                        "openai" in normalized_route_path
                        and "model" in normalized_route_path
                        and "infer" in normalized_route_path
                    )
                    if has_forbidden_route_term or has_openai_model_infer_route:
                        offenders.append(
                            f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                        )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            normalized_source = source.casefold()
            if any(term.casefold() in normalized_source for term in web_shell_terms):
                offenders.append(str(Path("shell") / "web" / "src" / relative_path))

        self.assertEqual(offenders, [])


class OllamaProviderArchitectureTests(unittest.TestCase):
    def test_ollama_provider_runtime_stays_provider_local_and_local_only(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "provider.ollama"
        manifest_path = plugin_dir / "plugin.json"
        runtime_path = plugin_dir / "ollama_provider.py"
        transport_path = plugin_dir / "branespace_ollama_http_transport.py"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        runtime_source = runtime_path.read_text(encoding="utf-8")
        transport_source = transport_path.read_text(encoding="utf-8")
        all_plugin_files = sorted(path for path in plugin_dir.rglob("*") if path.is_file())
        source_plugin_files = sorted(
            str(path.relative_to(plugin_dir))
            for path in all_plugin_files
            if "__pycache__" not in path.parts
        )
        cache_plugin_files = tuple(
            path.relative_to(plugin_dir) for path in all_plugin_files if "__pycache__" in path.parts
        )
        invalid_cache_files = [
            str(path)
            for path in cache_plugin_files
            if path.parts[0] != "__pycache__" or path.suffix != ".pyc"
        ]

        self.assertEqual(
            source_plugin_files,
            ["branespace_ollama_http_transport.py", "ollama_provider.py", "plugin.json"],
        )
        self.assertEqual(invalid_cache_files, [])
        self.assertEqual(manifest["id"], "ai.branespace.provider.ollama")
        self.assertEqual(manifest["entrypoints"], {"python": "ollama_provider:register"})
        self.assertEqual(
            manifest["capabilities"],
            {
                "provides": [
                    {
                        "name": "model.infer",
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": "ai.branespace.core.models",
                                "contract_id": "model.infer.v1",
                                "contract_digest": (
                                    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6"
                                    "715c4a36d4fbb58cf9118391"
                                ),
                            }
                        ],
                    },
                    {
                        "name": "model.embed",
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": "ai.branespace.core.models",
                                "contract_id": "model.embed.v1",
                                "contract_digest": (
                                    "sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfc"
                                    "cf9ec02b948c89a9776a1cc33"
                                ),
                            }
                        ],
                    },
                ],
                "requires": [],
            },
        )
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(len(manifest["connection_types"]), 1)

        connection_type = manifest["connection_types"][0]
        self.assertEqual(
            connection_type["id"],
            "ai.branespace.provider.ollama.connection.runtime",
        )
        self.assertEqual(connection_type["secret_requirements"], {})
        self.assertEqual(connection_type["advertised_roles"], ["model.infer"])
        self.assertEqual(
            connection_type["settings_schema"],
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "base_url": {"type": "string"},
                    "temperature": {"type": "number"},
                    "top_p": {"type": "number"},
                },
                "required": [],
            },
        )

        forbidden_terms = (
            "import requests",
            "import httpx",
            "import ollama",
            "from requests",
            "from httpx",
            "from ollama",
            "ollama.Client",
            "ollama.AsyncClient",
            "subprocess",
            "OLLAMA_HOST",
            "OLLAMA_API_KEY",
            "os.environ",
            "os.getenv",
            "getenv(",
            "https://ollama.com",
            "0.0.0.0",
            "192.168.",
            "http://10.",
        )
        for term in forbidden_terms:
            with self.subTest(term=term):
                self.assertNotIn(term, runtime_source)

        self.assertIn("subprocess.Popen", transport_source)
        self.assertIn("sys.executable", transport_source)
        self.assertIn('"-I"', transport_source)
        self.assertIn('"-c"', transport_source)
        self.assertIn("shell=False", transport_source)
        self.assertNotIn('("ollama",', transport_source)

        self.assertIn("http://localhost:11434/api", runtime_source)
        self.assertIn("local_process", runtime_source)
        self.assertIn("local_runtime", runtime_source)

    def test_ollama_runtime_identity_stays_out_of_kernel_data_http_and_shell(self) -> None:
        forbidden_terms = (
            "ai.branespace.provider.ollama.local",
            "ai.branespace.provider.ollama.embedding",
            "ai.branespace.provider.ollama.connection.runtime",
        )
        scanned_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            HTTP_SURFACE_ROOT,
        )
        scanned_suffixes = {".py", ".json", ".md", ".ts", ".tsx", ".js"}
        offenders = []

        for root in scanned_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix not in scanned_suffixes:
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

    def test_ollama_smoke_path_uses_real_local_model_caller_and_connection_onboarding(
        self,
    ) -> None:
        source = (
            PROJECT_ROOT / "tests/integration/models/providers/test_ollama_provider_invocation.py"
        ).read_text(encoding="utf-8")

        required_terms = (
            "LOCAL_MODEL_CALLER_PLUGIN_ID",
            "onboard_connection",
            "grant_model_inference_authority",
            "invoke_local_model_inference",
        )
        for term in required_terms:
            with self.subTest(term=term):
                self.assertIn(term, source)

        forbidden_terms = (
            "write_ollama_caller_fixture",
            "OLLAMA_CALLER_PLUGIN_ID",
            "invoke_model_inference_with_trace",
        )
        for term in forbidden_terms:
            with self.subTest(term=term):
                self.assertNotIn(term, source)
