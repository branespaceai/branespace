from __future__ import annotations

import json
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
    MODEL_ID,
    OLLAMA_PLUGIN_ID,
    activated_runtime_identity,
    default_sequential_preset,
    ollama_fixture,
    runtime_document,
    stage_first_run_bundle_catalogs,
)

AGENT_PLUGIN_ID = "ai.branespace.core.agentic_engine"


class OnboardingUpgradeRecoveryTests(unittest.TestCase):
    def test_provider_preparation_reports_restart_without_changing_connection(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            ollama_fixture() as ollama_url,
            patch(
                "branespace.app.server.application.main."
                "generate_local_http_command_authority_token",
                return_value="local-secret",
            ),
        ):
            root = Path(directory)
            home = ensure_home(root / "home")
            initialize_database(home)
            roots = stage_first_run_bundle_catalogs(root / "plugins")
            preparation = {
                "provider_key": "ollama",
                "settings": {"base_url": ollama_url},
                "secret_values": {},
            }
            with TestClient(create_server_app(app_home=home, plugin_source_roots=roots)) as client:
                prepared = client.post(
                    "/api/v1/onboarding/prepare-provider", headers=AUTHORIZATION, json=preparation
                )
                self.assertEqual(prepared.status_code, 200, prepared.text)
                original_runtime = activated_runtime_identity(
                    runtime_document(client), OLLAMA_PLUGIN_ID
                )
                connections = client.get("/api/v1/connections", headers=AUTHORIZATION)
                self.assertEqual(connections.status_code, 200, connections.text)
                manifest_path = roots[1] / "provider.ollama/plugin.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest["version"] = "999.0.0"
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                preparation["settings"] = {"base_url": "http://127.0.0.1:1"}
                failed = client.post(
                    "/api/v1/onboarding/prepare-provider", headers=AUTHORIZATION, json=preparation
                )
                self.assertEqual(failed.status_code, 422, failed.text)
                self.assertEqual(failed.json()["failure_code"], "runtime_restart_required")
                self.assertEqual(
                    client.get("/api/v1/connections", headers=AUTHORIZATION).json(),
                    connections.json(),
                )
                self.assertEqual(
                    activated_runtime_identity(runtime_document(client), OLLAMA_PLUGIN_ID),
                    original_runtime,
                )

    def test_configured_engine_upgrade_requires_restart_and_preserves_profile(self) -> None:
        self._configured_engine_upgrade("onboarding")

    def test_plugin_update_keeps_setup_configured_and_reports_restart(self) -> None:
        self._configured_engine_upgrade("plugins")

    def _configured_engine_upgrade(self, entry_point: str) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            ollama_fixture() as ollama_url,
            patch(
                "branespace.app.server.application.main."
                "generate_local_http_command_authority_token",
                return_value="local-secret",
            ),
        ):
            root = Path(directory)
            home = ensure_home(root / "home")
            initialize_database(home)
            roots = stage_first_run_bundle_catalogs(root / "plugins")
            selection = {
                "provider_key": "ollama",
                "model_id": MODEL_ID,
                "settings": {"base_url": ollama_url},
                "secret_values": {},
            }
            request = {"inference": selection, "embedding": selection}
            with TestClient(create_server_app(app_home=home, plugin_source_roots=roots)) as client:
                initial = client.post(
                    "/api/v1/onboarding/apply", headers=AUTHORIZATION, json=request
                )
                self.assertEqual(initial.status_code, 200, initial.text)
                self.assertFalse(initial.json()["restart_required"])
                original_profile = default_sequential_preset(client)
                original_runtime = activated_runtime_identity(
                    runtime_document(client), AGENT_PLUGIN_ID
                )

                manifest_path = roots[2] / "agentic_engine/plugin.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest["version"] = "999.0.0"
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                available = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(available.status_code, 200, available.text)
                self.assertEqual(available.json()["state"], "configured")
                self.assertEqual(
                    activated_runtime_identity(runtime_document(client), AGENT_PLUGIN_ID),
                    original_runtime,
                )

                # An explicit setup repair may activate the release, but a mounted
                # participant cannot be replaced by monotonic runtime expansion.
                selection["settings"] = {}
                if entry_point == "plugins":
                    for operation in ("install", "enable", "activate"):
                        catalog = client.get("/api/v1/plugins", headers=AUTHORIZATION)
                        self.assertEqual(catalog.status_code, 200, catalog.text)
                        entry = next(
                            item
                            for item in catalog.json()["entries"]
                            if item["plugin_id"] == AGENT_PLUGIN_ID
                        )
                        result = client.post(
                            f"/api/v1/plugins/{AGENT_PLUGIN_ID}/{operation}",
                            headers=AUTHORIZATION,
                            json={
                                "expected_source_version": entry["source_version"],
                                "expected_source_manifest_digest": entry["source_manifest_digest"],
                                "expected_lifecycle_version": entry["lifecycle_version"],
                                "expected_lifecycle_state": entry["lifecycle_state"],
                            },
                        )
                        self.assertEqual(result.status_code, 200, result.text)
                    status = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                    self.assertEqual(status.status_code, 200, status.text)
                    self.assertEqual(status.json()["state"], "configured")
                    self.assertTrue(status.json()["restart_required"])
                for _ in range(2):
                    applied = client.post(
                        "/api/v1/onboarding/apply", headers=AUTHORIZATION, json=request
                    )
                    self.assertEqual(applied.status_code, 422, applied.text)
                    self.assertEqual(applied.json()["failure_code"], "runtime_restart_required")
                    self.assertFalse(
                        any(
                            step.startswith(
                                (
                                    "connection:",
                                    "inference_preset:",
                                    "embedding_preset:",
                                    "memory_settings:",
                                    "sequential_preset:",
                                )
                            )
                            for step in applied.json()["completed_steps"]
                        )
                    )
                    status = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                    self.assertEqual(status.status_code, 200, status.text)
                    self.assertEqual(status.json()["state"], "configured")
                    self.assertEqual(status.json()["readiness_state"], "repair_required")
                    self.assertTrue(status.json()["restart_required"])
                    self.assertEqual(
                        status.json()["readiness_blockers"],
                        [
                            {
                                "plugin_id": AGENT_PLUGIN_ID,
                                "phase": "runtime",
                                "code": "runtime_not_loaded",
                            }
                        ],
                    )
                    self.assertEqual(
                        activated_runtime_identity(runtime_document(client), AGENT_PLUGIN_ID),
                        original_runtime,
                    )

            with TestClient(
                create_server_app(app_home=home, plugin_source_roots=roots)
            ) as restarted:
                status = restarted.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(status.status_code, 200, status.text)
                self.assertEqual(status.json()["state"], "configured")
                self.assertEqual(status.json()["readiness_state"], "ready")
                self.assertFalse(status.json()["restart_required"])
                profile = default_sequential_preset(restarted)
                self.assertEqual(profile["preset_id"], original_profile["preset_id"])
                self.assertEqual(profile["revision"], original_profile["revision"])
                self.assertEqual(profile["model_id"], original_profile["model_id"])
                self.assertNotEqual(
                    activated_runtime_identity(runtime_document(restarted), AGENT_PLUGIN_ID),
                    original_runtime,
                )


if __name__ == "__main__":
    unittest.main()
