from __future__ import annotations

import inspect
import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core as initialize_database
from branespace.app.server.application.main import create_server_app
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretBackendUnavailable,
)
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
from tests.support.secrets.recording_vault import RecordingReadWriteVault
from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls


class MultipleModelProvidersTests(unittest.TestCase):
    def test_catalog_providers_offer_only_their_roles_and_mount_only_after_selection(self) -> None:
        keys = ("deepseek", "groq", "lmstudio", "mistral", "openrouter", "xai")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = ensure_home(root / "home")
            initialize_database(home)
            roots = stage_first_run_bundle_catalogs(root / "starter")
            vault = RecordingReadWriteVault()
            with patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="local-secret",
            ):
                starter = create_server_app(app_home=home, plugin_source_roots=roots)
                with TestClient(starter) as client:
                    listed = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                    self.assertTrue(
                        set(keys).isdisjoint(row["provider_key"] for row in listed["providers"])
                    )
                sources = root / "optional"
                for key in keys:
                    name = f"provider.{key}"
                    stage_manifest_plugin(EXTERNAL_PLUGIN_SOURCE_ROOT / name, sources / name)
                app = create_server_app(app_home=home, plugin_source_roots=(*roots, sources))

            with (
                patch(
                    "branespace.app.services.governance.connections.lifecycle.onboarding.default_secret_vault_registry",
                    return_value=vault,
                ),
                TestClient(app) as client,
            ):
                snapshot = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                for index, key in enumerate(keys):
                    with self.subTest(provider=key):
                        local = key == "lmstudio"
                        plugin_id = f"ai.branespace.provider.{key}"
                        row = provider(snapshot, key)
                        self.assertTrue(row["source_discovered"])
                        self.assertFalse(row["installed"])
                        self.assertFalse(row["runtime_loaded"])
                        self.assertEqual(row["plugin_id"], plugin_id)
                        self.assertEqual(row["support_state"], "supported")
                        self.assertEqual(row["kind"], "local" if local else "cloud")
                        self.assertEqual(
                            row["model_provider_id"],
                            plugin_id + (".local" if local else ".default"),
                        )
                        self.assertEqual(
                            row["embedding_provider_id"],
                            plugin_id + ".embedding" if key in {"lmstudio", "mistral"} else None,
                        )
                        self.assertEqual(
                            row["connection_type_id"],
                            plugin_id + (".connection.runtime" if local else ".connection.account"),
                        )
                        self.assertEqual(row["required_secret_names"], [] if local else ["api_key"])
                        self.assertEqual(
                            row["connection_secret_requirements"]["api_key"]["required"], not local
                        )
                        self.assertEqual(row["suggested_model_ids"], [])
                        if local:
                            self.assertEqual(row["suggested_base_url"], "http://127.0.0.1:1234")
                            self.assertIn(
                                "authentication_required",
                                row["connection_settings_schema"]["properties"],
                            )
                        request = {
                            "provider_key": key,
                            "settings": {},
                            "secret_values": {}
                            if local
                            else {"api_key": "fixture-only-provider-key"},
                        }
                        denied = client.post("/api/v1/onboarding/prepare-provider", json=request)
                        self.assertIn(denied.status_code, (401, 403))
                        prepared = client.post(
                            "/api/v1/onboarding/prepare-provider",
                            headers=AUTHORIZATION,
                            json=request,
                        )
                        self.assertEqual(prepared.status_code, 200, prepared.text)
                        self.assertFalse(prepared.json()["restart_required"])
                        snapshot = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                        self.assertTrue(provider(snapshot, key)["default_connection_available"])
                        self.assertEqual(
                            {name for name in keys if provider(snapshot, name)["runtime_loaded"]},
                            set(keys[: index + 1]),
                        )
                        self.assertIsNone(snapshot["default_inference"])
                        self.assertIsNone(snapshot["default_embedding"])
                        self.assertNotIn("fixture-only-provider-key", str(snapshot))
                self.assertEqual(vault.read_refs, [])

    def test_prepare_new_cloud_providers_and_apply_independent_embeddings(self) -> None:
        cases = (("google", "gemini"), ("anthropic", "anthropic"))
        for key, plugin_name in cases:
            with (
                self.subTest(provider=key),
                tempfile.TemporaryDirectory() as directory,
                ExitStack() as cleanup,
                ollama_fixture() as ollama_url,
            ):
                root = Path(directory)
                home = ensure_home(root / ".branespace")
                cleanup.callback(restore_fixture_runtime_artifact_acls, home)
                initialize_database(home)
                roots = stage_first_run_bundle_catalogs(root / "catalog-fixture")
                cloud_root = root / "cloud-provider"
                stage_manifest_plugin(
                    EXTERNAL_PLUGIN_SOURCE_ROOT / f"provider.{plugin_name}",
                    cloud_root / f"provider.{plugin_name}",
                )
                roots = (*roots, cloud_root)
                with patch(
                    "branespace.app.server.application.main._generate_http_command_authority_secret",
                    return_value="local-secret",
                ):
                    app = create_server_app(app_home=home, plugin_source_roots=roots)
                vault = RecordingReadWriteVault()
                with (
                    patch(
                        "branespace.app.services.governance.connections.lifecycle.onboarding.default_secret_vault_registry",
                        return_value=vault,
                    ),
                    patch(
                        "branespace.app.services.models.provider_account_catalog.queries.default_secret_vault_registry",
                        return_value=vault,
                    ),
                    TestClient(app) as client,
                ):
                    initial = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                    selected = provider(initial, key)
                    self.assertEqual(selected["support_state"], "supported")
                    self.assertEqual(
                        selected["model_provider_id"],
                        f"ai.branespace.provider.{plugin_name}.default",
                    )
                    self.assertEqual(
                        selected["embedding_provider_id"],
                        "ai.branespace.provider.gemini.embedding" if key == "google" else None,
                    )
                    self.assertFalse(selected["runtime_loaded"])
                    prepared = client.post(
                        "/api/v1/onboarding/prepare-provider",
                        headers=AUTHORIZATION,
                        json={
                            "provider_key": key,
                            "settings": {},
                            "secret_values": {"api_key": "fixture-only-cloud-key"},
                        },
                    )
                    self.assertEqual(prepared.status_code, 200, prepared.text)
                    self.assertFalse(prepared.json()["restart_required"])
                    status = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                    self.assertTrue(provider(status, key)["runtime_loaded"])
                    self.assertTrue(provider(status, key)["default_connection_available"])
                    model_id = f"{plugin_name}-fixture-future-model"
                    provider_id = selected["model_provider_id"]
                    resolver = next(
                        item.resolver
                        for item in app.state.plugin_runtime.loading_result.model_provider_account_catalog_resolvers
                        if item.provider_id == provider_id
                    )
                    if key == "google":
                        native_catalog = {
                            "models": [
                                {
                                    "name": f"models/{model_id}",
                                    "supportedGenerationMethods": ["generateContent"],
                                }
                            ],
                        }
                        transport_name = "request_json"
                        catalog_result = native_catalog
                    else:
                        native_catalog = {
                            "data": [
                                {
                                    "type": "model",
                                    "id": model_id,
                                    "created_at": "2026-09-30T00:00:00Z",
                                }
                            ],
                            "has_more": False,
                        }
                        transport_name = "run_anthropic_http_transport_process"
                        catalog_result = json.dumps(native_catalog).encode("utf-8")
                    # Keep the real mounted resolver and its scoped credential
                    # context, replacing only the external transport boundary.
                    transport = Mock(return_value=catalog_result)
                    with (
                        patch.dict(
                            inspect.unwrap(resolver).__globals__,
                            {transport_name: transport},
                        ),
                        patch(
                            "subprocess.Popen",
                            side_effect=AssertionError("catalog fixture must not spawn transport"),
                        ),
                    ):
                        catalog = client.post(
                            f"/api/v1/model-provider-account-catalog/{provider_id}/query",
                            headers=AUTHORIZATION,
                            json={"max_models": 10},
                        )
                    self.assertEqual(catalog.status_code, 200, catalog.text)
                    transport.assert_called_once()
                    self.assertEqual(len(vault.read_refs), 1)
                    self.assertEqual(catalog.json()["models"][0]["model_id"], model_id)
                    self.assertNotIn("fixture-only-cloud-key", catalog.text)
                    applied = client.post(
                        "/api/v1/onboarding/apply",
                        headers=AUTHORIZATION,
                        json={
                            "inference": {
                                "provider_key": key,
                                "model_id": model_id,
                                "settings": {},
                                "secret_values": {},
                            },
                            "embedding": {
                                "provider_key": "ollama",
                                "model_id": MODEL_ID,
                                "settings": {"base_url": ollama_url},
                                "secret_values": {},
                            },
                        },
                    )
                    self.assertEqual(applied.status_code, 200, applied.text)
                    self.assertFalse(applied.json()["restart_required"])
                    ready = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                    self.assertEqual(ready["readiness_state"], "ready")
                    self.assertEqual(ready["default_inference"]["model_id"], model_id)
                    self.assertEqual(ready["default_inference"]["provider_key"], key)
                    self.assertEqual(ready["default_embedding"]["provider_key"], "ollama")

    def test_prepare_provider_distinguishes_vault_precondition_from_uncertain_write(self) -> None:
        raw_detail = "fixture-only-secret-with-native-error"
        cases = (
            (SecretBackendPreconditionUnavailable, "secret_backend_precondition_unavailable"),
            (SecretBackendUnavailable, "onboarding_rejected"),
        )
        for failure_type, failure_code in cases:
            with self.subTest(failure=failure_type), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                home = ensure_home(root / ".branespace")
                initialize_database(home)
                roots = stage_first_run_bundle_catalogs(root / "catalog-fixture")
                openai_root = root / "openai-catalog"
                stage_manifest_plugin(
                    EXTERNAL_PLUGIN_SOURCE_ROOT / "provider.openai",
                    openai_root / "provider.openai",
                )
                with patch(
                    "branespace.app.server.application.main._generate_http_command_authority_secret",
                    return_value="local-secret",
                ):
                    app = create_server_app(
                        app_home=home, plugin_source_roots=(*roots, openai_root)
                    )
                vault = RecordingSecretVault()
                with (
                    patch(
                        "branespace.app.services.governance.connections.lifecycle.onboarding.default_secret_vault_registry",
                        return_value=vault,
                    ),
                    patch.object(
                        vault, "store_secret", side_effect=failure_type(raw_detail)
                    ) as write,
                    TestClient(app) as client,
                ):
                    response = client.post(
                        "/api/v1/onboarding/prepare-provider",
                        headers=AUTHORIZATION,
                        json={
                            "provider_key": "openai",
                            "settings": {},
                            "secret_values": {"api_key": raw_detail},
                        },
                    )
                    if failure_type is SecretBackendPreconditionUnavailable:
                        self.assertEqual(response.status_code, 422, response.text)
                        self.assertEqual(response.json()["state"], "rejected")
                        self.assertEqual(response.json()["failure_code"], failure_code)
                        self.assertTrue(response.json()["completed_steps"])
                    else:
                        self.assertEqual(response.status_code, 503, response.text)
                        self.assertIn("outcome is unknown", response.json()["detail"])
                        self.assertIn("do not retry", response.json()["detail"])
                    self.assertNotIn(raw_detail, response.text)
                    self.assertEqual(write.call_count, 1)
                    self.assertEqual(vault.calls, [])
                    status = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                    self.assertFalse(provider(status, "openai")["default_connection_available"])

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
                "branespace.app.server.application.main._generate_http_command_authority_secret",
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
                profiles = client.get(
                    "/api/v1/agent-run-composition-presets?limit=100", headers=AUTHORIZATION
                ).json()
                primary = next(
                    item
                    for item in profiles["presets"]
                    if item["preset_id"] == applied.json()["inference_preset_id"]
                )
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
                        "compaction_provider_id": primary["compaction_provider_id"],
                        "compaction_provider_plugin_id": primary["compaction_provider_plugin_id"],
                    },
                )
                self.assertEqual(profile.status_code, 200, profile.text)
                listing = client.get(
                    "/api/v1/agent-run-composition-presets?limit=100",
                    headers=AUTHORIZATION,
                ).json()
                self.assertEqual(
                    {item["model_id"] for item in listing["presets"]},
                    {MODEL_ID, "gpt-5.6"},
                )
                self.assertTrue(
                    all(item["availability"] == "available" for item in listing["presets"]),
                    listing,
                )
                self.assertEqual(
                    listing["default"]["preset_id"], applied.json()["inference_preset_id"]
                )
                embedding = client.post(
                    "/api/v1/model-embedding-target-presets",
                    headers=AUTHORIZATION,
                    json={
                        "display_name": "OpenAI — text-embedding-3-small",
                        "embedding_provider_id": provider(status, "openai")[
                            "embedding_provider_id"
                        ],
                        "embedding_provider_plugin_id": "ai.branespace.provider.openai",
                        "embedding_model_id": "text-embedding-3-small",
                    },
                )
                self.assertEqual(embedding.status_code, 200, embedding.text)
                embedding_listing = client.get(
                    "/api/v1/model-embedding-target-presets",
                    headers=AUTHORIZATION,
                ).json()
                self.assertEqual(
                    {item["embedding_model_id"] for item in embedding_listing["presets"]},
                    {MODEL_ID, "text-embedding-3-small"},
                )
                self.assertTrue(
                    all(
                        item["availability"] == "available" for item in embedding_listing["presets"]
                    ),
                    embedding_listing,
                )
                self.assertEqual(
                    embedding_listing["default"]["preset_id"],
                    applied.json()["embedding_preset_id"],
                )
                current = client.get("/api/v1/onboarding", headers=AUTHORIZATION).json()
                self.assertEqual(current["default_inference"]["provider_key"], "ollama")
                self.assertEqual(current["default_embedding"]["provider_key"], "ollama")
                self.assertTrue(provider(current, "openai")["default_connection_available"])
                self.assertTrue(provider(current, "ollama")["default_connection_available"])
                self.assertNotIn("test-only-secret", str(current))
                self.assertNotIn("test-only-secret", str(listing))
                self.assertNotIn("test-only-secret", str(embedding_listing))
