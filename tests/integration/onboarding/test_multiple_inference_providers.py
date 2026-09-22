from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from tests.integration.onboarding.test_first_run_runtime_expansion import (
    AUTHORIZATION,
    EXTERNAL_PLUGIN_SOURCE_ROOT,
    MODEL_ID,
    OPENAI_INFERENCE_PROVIDER_ID,
    ollama_fixture,
    provider,
    stage_first_run_bundle_catalogs,
    stage_manifest_plugin,
)
from tests.support.secrets.local_http import RecordingSecretVault


class MultipleModelProvidersTests(unittest.TestCase):
    def test_prepare_additional_provider_apply_defaults_then_save_exact_profiles(self) -> None:
        """Rehearse the Shell's multi-provider sequence through real Core HTTP and storage."""
        with tempfile.TemporaryDirectory() as directory, ollama_fixture() as ollama_url:
            root = Path(directory)
            home = ensure_home(root / ".branespace")
            initialize_database(home)
            roots = stage_first_run_bundle_catalogs(root / "catalog-fixture")
            openai_root = root / "openai-catalog"
            stage_manifest_plugin(
                EXTERNAL_PLUGIN_SOURCE_ROOT / "provider.openai",
                openai_root / "provider.openai",
            )
            roots = (*roots, openai_root)
            with patch(
                "branespace.app.server.application.main.generate_local_http_command_authority_token",
                return_value="local-secret",
            ):
                app = create_server_app(app_home=home, plugin_source_roots=roots)
            with (
                patch(
                    "branespace.app.services.governance.connections.lifecycle.onboarding.default_secret_vault_registry",
                    return_value=RecordingSecretVault(),
                ),
                TestClient(app) as client,
            ):
                extra = client.post(
                    "/api/v1/onboarding/prepare-provider",
                    headers=AUTHORIZATION,
                    json={
                        "provider_key": "openai",
                        "settings": {},
                        "secret_values": {"api_key": "test-only-secret"},
                    },
                )
                self.assertEqual(extra.status_code, 200, extra.text)
                self.assertFalse(extra.json()["restart_required"])
                role = {
                    "provider_key": "ollama",
                    "model_id": MODEL_ID,
                    "settings": {"base_url": ollama_url},
                    "secret_values": {},
                }
                applied = client.post(
                    "/api/v1/onboarding/apply",
                    headers=AUTHORIZATION,
                    json={"inference": role, "embedding": {**role, "settings": {}}},
                )
                self.assertEqual(applied.status_code, 200, applied.text)
                self.assertFalse(applied.json()["restart_required"])
                status = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                profile = client.post(
                    "/api/v1/agent-run-composition-presets",
                    headers=AUTHORIZATION,
                    json={
                        "display_name": "OpenAI — gpt-5.6",
                        "agent_provider_id": status["agent_provider_id"],
                        "agent_provider_plugin_id": status["agent_plugin_id"],
                        "model_provider_id": OPENAI_INFERENCE_PROVIDER_ID,
                        "model_provider_plugin_id": "ai.branespace.provider.openai",
                        "model_id": "gpt-5.6",
                    },
                )
                self.assertEqual(profile.status_code, 200, profile.text)
                listing = client.get(
                    "/api/v1/agent-run-composition-presets?limit=100", headers=AUTHORIZATION,
                ).json()
                self.assertEqual(
                    {item["model_id"] for item in listing["presets"]},
                    {MODEL_ID, "gpt-5.6"},
                )
                self.assertTrue(
                    all(item["availability"] == "available" for item in listing["presets"]),
                    listing,
                )
                self.assertEqual(listing["default"]["preset_id"], applied.json()["inference_preset_id"])
                embedding = client.post(
                    "/api/v1/model-embedding-target-presets",
                    headers=AUTHORIZATION,
                    json={
                        "display_name": "OpenAI — text-embedding-3-small",
                        "embedding_provider_id": provider(status, "openai")["embedding_provider_id"],
                        "embedding_provider_plugin_id": "ai.branespace.provider.openai",
                        "embedding_model_id": "text-embedding-3-small",
                    },
                )
                self.assertEqual(embedding.status_code, 200, embedding.text)
                embedding_listing = client.get(
                    "/api/v1/model-embedding-target-presets", headers=AUTHORIZATION,
                ).json()
                self.assertEqual(
                    {item["embedding_model_id"] for item in embedding_listing["presets"]},
                    {MODEL_ID, "text-embedding-3-small"},
                )
                self.assertTrue(
                    all(item["availability"] == "available" for item in embedding_listing["presets"]),
                    embedding_listing,
                )
                self.assertEqual(
                    embedding_listing["default"]["preset_id"], applied.json()["embedding_preset_id"],
                )
                current = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                self.assertEqual(current["default_inference"]["provider_key"], "ollama")
                self.assertEqual(current["default_embedding"]["provider_key"], "ollama")
                self.assertTrue(provider(current, "openai")["default_connection_available"])
                self.assertTrue(provider(current, "ollama")["default_connection_available"])
                self.assertNotIn("test-only-secret", str(current))
                self.assertNotIn("test-only-secret", str(listing))
                self.assertNotIn("test-only-secret", str(embedding_listing))
