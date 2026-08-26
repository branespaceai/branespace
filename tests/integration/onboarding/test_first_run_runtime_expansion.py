from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from tests.support.secrets.local_http import RecordingSecretVault

AUTHORIZATION = {"Authorization": "Bearer local-secret"}
OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_INFERENCE_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_INFERENCE_PROVIDER_ID = "ai.branespace.provider.openai.default"
LOCAL_SPATIAL_SEMANTICS_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
MODEL_ID = "granite3.2:latest"
MODEL_DIGEST = "d" * 64
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CORE_PLUGIN_SOURCE_ROOT = REPOSITORY_ROOT / "plugins"
EXTERNAL_PLUGIN_SOURCE_ROOT = REPOSITORY_ROOT.parent / "branespace_plugins"


class FirstRunRuntimeExpansionTests(unittest.TestCase):
    def test_blank_http_node_prepares_openai_and_lists_models_without_restart(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / ".branespace")
            initialize_database(home)
            source_roots = (
                Path("plugins").resolve(),
                Path("../branespace_plugins").resolve(),
            )
            with patch(
                "branespace.app.server.application.main."
                "generate_local_http_command_authority_token",
                return_value="local-secret",
            ):
                app = create_server_app(
                    app_home=home,
                    plugin_source_roots=source_roots,
                )

            vault = RecordingSecretVault()
            with (
                patch(
                    "branespace.app.services.connections.onboarding.default_secret_vault_registry",
                    return_value=vault,
                ),
                TestClient(app) as client,
            ):
                prepared = client.post(
                    "/api/v1/onboarding/prepare-provider",
                    headers=AUTHORIZATION,
                    json={
                        "provider_key": "openai",
                        "settings": {},
                        "secret_values": {"api_key": "test-only-secret"},
                    },
                )
                self.assertEqual(prepared.status_code, 200, prepared.text)
                self.assertFalse(prepared.json()["restart_required"])
                self.assertIn(
                    f"runtime:{OPENAI_PLUGIN_ID}:loaded",
                    prepared.json()["completed_steps"],
                )
                self.assertNotIn("test-only-secret", prepared.text)

                onboarding = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(onboarding.status_code, 200, onboarding.text)
                openai = provider(onboarding.json(), "openai")
                self.assertTrue(openai["runtime_loaded"])
                self.assertEqual(openai["suggested_model_ids"][0], "gpt-5.6")

                models = client.get(
                    f"/api/v1/model-provider-options/{OPENAI_INFERENCE_PROVIDER_ID}",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(models.status_code, 200, models.text)
                self.assertEqual(
                    [option["model_id"] for option in models.json()["options"]],
                    ["gpt-5.5", "gpt-5.6"],
                )
                self.assertNotIn("test-only-secret", models.text)

    def test_blank_http_node_prepares_ollama_and_discovers_models_without_restart(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory, ollama_fixture() as ollama_url:
            root = Path(directory)
            home = ensure_home(root / ".branespace")
            initialize_database(home)
            bundle_root = root / "verified-release-bundle"
            source_roots = stage_first_run_bundle_catalogs(bundle_root)
            self.assertTrue(all(bundle_root in source_root.parents for source_root in source_roots))
            with patch(
                "branespace.app.server.application.main."
                "generate_local_http_command_authority_token",
                return_value="local-secret",
            ):
                app = create_server_app(
                    app_home=home,
                    plugin_source_roots=source_roots,
                )

            with TestClient(app) as client:
                before = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(before.status_code, 200, before.text)
                self.assertFalse(provider(before.json(), "ollama")["runtime_loaded"])

                prepared = client.post(
                    "/api/v1/onboarding/prepare-provider",
                    headers=AUTHORIZATION,
                    json={
                        "provider_key": "ollama",
                        "settings": {"base_url": ollama_url},
                        "secret_values": {},
                    },
                )
                self.assertEqual(prepared.status_code, 200, prepared.text)
                self.assertFalse(prepared.json()["restart_required"])
                self.assertIn(
                    f"runtime:{OLLAMA_PLUGIN_ID}:loaded",
                    prepared.json()["completed_steps"],
                )

                after = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(after.status_code, 200, after.text)
                self.assertTrue(provider(after.json(), "ollama")["runtime_loaded"])

                inference = client.get(
                    f"/api/v1/model-provider-options/{OLLAMA_INFERENCE_PROVIDER_ID}",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(inference.status_code, 200, inference.text)
                self.assertEqual(
                    inference.json()["options"],
                    [
                        {
                            "model_id": MODEL_ID,
                            "availability": "available",
                            "vector_space_digest": None,
                            "vector_space": None,
                        }
                    ],
                )

                embedding = client.get(
                    f"/api/v1/model-provider-options/{OLLAMA_EMBEDDING_PROVIDER_ID}",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(embedding.status_code, 200, embedding.text)
                self.assertEqual(embedding.json()["options"][0]["model_id"], MODEL_ID)
                self.assertEqual(
                    embedding.json()["options"][0]["vector_space"]["dimensions"],
                    768,
                )

                applied = client.post(
                    "/api/v1/onboarding/apply",
                    headers=AUTHORIZATION,
                    json={
                        "inference": {
                            "provider_key": "ollama",
                            "model_id": MODEL_ID,
                            "settings": {},
                            "secret_values": {},
                        },
                        "embedding": {
                            "provider_key": "ollama",
                            "model_id": MODEL_ID,
                            "settings": {},
                            "secret_values": {},
                        },
                    },
                )
                self.assertEqual(applied.status_code, 200, applied.text)
                self.assertFalse(applied.json()["restart_required"])
                self.assertIn(
                    "runtime:ai.branespace.core.agentic_engine:loaded",
                    applied.json()["completed_steps"],
                )
                self.assertIn(
                    f"runtime:{LOCAL_SPATIAL_SEMANTICS_PLUGIN_ID}:loaded",
                    applied.json()["completed_steps"],
                )

                presets = client.get(
                    "/api/v1/agent-run-composition-presets?limit=100",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(presets.status_code, 200, presets.text)
                self.assertEqual(presets.json()["presets"][0]["model_id"], MODEL_ID)
                self.assertEqual(presets.json()["presets"][0]["availability"], "available")

                runtime = client.get("/api/v1/plugins/runtime", headers=AUTHORIZATION)
                self.assertEqual(runtime.status_code, 200, runtime.text)
                loaded = {
                    item["plugin_id"]
                    for item in runtime.json()["plugin_results"]
                    if item["state"] == "loaded"
                }
                self.assertEqual(
                    loaded,
                    {
                        OLLAMA_PLUGIN_ID,
                        "ai.branespace.core.agentic_engine",
                        LOCAL_SPATIAL_SEMANTICS_PLUGIN_ID,
                    },
                )

                catalog = client.get("/api/v1/plugins", headers=AUTHORIZATION)
                self.assertEqual(catalog.status_code, 200, catalog.text)
                spatial = next(
                    entry
                    for entry in catalog.json()["entries"]
                    if entry["plugin_id"] == LOCAL_SPATIAL_SEMANTICS_PLUGIN_ID
                )
                self.assertTrue(spatial["installed"])
                self.assertTrue(spatial["enabled"])
                self.assertTrue(spatial["activated"])
                self.assertTrue(spatial["runtime_loaded"])
                self.assertEqual(
                    Path(spatial["manifest_path"]).resolve(),
                    (
                        bundle_root
                        / "catalogs/spatial_local_lexical/spatial.local_lexical/plugin.json"
                    ).resolve(),
                )


def stage_first_run_bundle_catalogs(bundle_root: Path) -> tuple[Path, ...]:
    """Stage the exact catalog topology consumed from a verified operator bundle."""

    catalogs = bundle_root / "catalogs"
    core = catalogs / "core"
    for directory in (
        "core.models",
        "core.agent_runtime",
        "core.memory",
        "core.computer_resources",
        "core.spatial_semantics",
    ):
        stage_manifest_plugin(CORE_PLUGIN_SOURCE_ROOT / directory, core / directory)
    external = (
        (
            EXTERNAL_PLUGIN_SOURCE_ROOT / "provider.ollama",
            catalogs / "ollama_provider/provider.ollama",
        ),
        (
            EXTERNAL_PLUGIN_SOURCE_ROOT / "agentic_engine",
            catalogs / "agentic_engine/agentic_engine",
        ),
        (
            EXTERNAL_PLUGIN_SOURCE_ROOT / "spatial.local_lexical",
            catalogs / "spatial_local_lexical/spatial.local_lexical",
        ),
    )
    for source, destination in external:
        stage_manifest_plugin(source, destination)
    return (
        core,
        catalogs / "ollama_provider",
        catalogs / "agentic_engine",
        catalogs / "spatial_local_lexical",
    )


def stage_manifest_plugin(source: Path, destination: Path) -> None:
    manifest = json.loads((source / "plugin.json").read_text(encoding="utf-8"))
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    for relative in (
        "plugin.json",
        *manifest.get("runtime_artifacts", []),
        *manifest.get("migrations", []),
    ):
        source_path = source / relative
        destination_path = destination / relative
        destination_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(source_path, destination_path)


def provider(document: dict[str, object], provider_key: str) -> dict[str, object]:
    providers = document["providers"]
    if type(providers) is not list:
        raise TypeError
    matches = [
        item
        for item in providers
        if type(item) is dict and item.get("provider_key") == provider_key
    ]
    if len(matches) != 1:
        raise AssertionError
    return matches[0]


class _OllamaHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/api/tags":
            self.send_error(404)
            return
        self._send_json(
            {
                "models": [
                    {
                        "name": MODEL_ID,
                        "model": MODEL_ID,
                        "digest": MODEL_DIGEST,
                    }
                ]
            }
        )

    def do_POST(self) -> None:
        if self.path != "/api/show":
            self.send_error(404)
            return
        content_length = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(content_length))
        if request != {"model": MODEL_ID}:
            self.send_error(400)
            return
        self._send_json(
            {
                "capabilities": ["completion", "embedding"],
                "model_info": {
                    "general.architecture": "granite",
                    "granite.embedding_length": 768,
                },
            }
        )

    def _send_json(self, document: object) -> None:
        body = json.dumps(document, separators=(",", ":")).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


class ollama_fixture:
    def __enter__(self) -> str:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _OllamaHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def __exit__(self, *_exc_info: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
