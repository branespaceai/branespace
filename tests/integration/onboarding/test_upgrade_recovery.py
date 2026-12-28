from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core as initialize_database
from branespace.app.server.application.main import create_server_app
from branespace.bootstrap.home.paths import ensure_home
from tests.integration.onboarding.test_first_run_runtime_expansion import (
    AUTHORIZATION,
    MODEL_ID,
    activated_runtime_identity,
    default_sequential_preset,
    ollama_fixture,
    runtime_document,
    stage_first_run_bundle_catalogs,
)

AGENT_PLUGIN_ID = "ai.branespace.core.agentic_engine"


class OnboardingUpgradeRecoveryTests(unittest.TestCase):
    def test_changed_engine_version_requires_review_and_recovers_through_lifecycle(self) -> None:
        self._configured_engine_upgrade("version")

    def test_changed_same_version_manifest_requires_review_and_preserves_profile(self) -> None:
        self._configured_engine_upgrade("manifest")

    def _configured_engine_upgrade(self, entry_point: str) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            ollama_fixture() as ollama_url,
            patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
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
            rollovers = []
            with TestClient(
                create_server_app(
                    app_home=home,
                    plugin_source_roots=roots,
                    request_runtime_rollover=lambda: rollovers.append("requested") or True,
                )
            ) as client:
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
                if entry_point == "version":
                    manifest["version"] = "999.0.0"
                else:
                    manifest["name"] += " reviewed release"
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                available = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(available.status_code, 200, available.text)
                self.assertEqual(available.json()["state"], "configured")
                self.assertEqual(
                    activated_runtime_identity(runtime_document(client), AGENT_PLUGIN_ID),
                    original_runtime,
                )

                # Setup cannot silently replace a release while preparing a model
                # or saving settings. Its repair action uses normal plugin lifecycle.
                selection["settings"] = {}
                blocked = client.post(
                    "/api/v1/onboarding/apply", headers=AUTHORIZATION, json=request
                )
                self.assertEqual(blocked.status_code, 422, blocked.text)
                self.assertEqual(blocked.json()["failure_code"], "plugin_release_review_required")
                self.assertEqual(blocked.json()["repair_plugin_ids"], [AGENT_PLUGIN_ID])
                self.assertEqual(blocked.json()["completed_steps"], [])
                retained_profile = default_sequential_preset(client)
                self.assertEqual(retained_profile, original_profile)
                self.assertEqual(rollovers, [])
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
                self.assertTrue(rollovers)
                for _ in range(2):
                    applied = client.post(
                        "/api/v1/onboarding/apply", headers=AUTHORIZATION, json=request
                    )
                    self.assertEqual(applied.status_code, 422, applied.text)
                    self.assertEqual(applied.json()["failure_code"], "runtime_restart_required")
                    self.assertEqual(applied.json()["repair_plugin_ids"], [AGENT_PLUGIN_ID])
                    self.assertEqual(applied.json()["completed_steps"], [])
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
                # A definite canonical activation may have happened through another
                # interface. Exact Activate readback can request the missing rollover
                # without appending another activation or replaying setup.
                catalog = client.get("/api/v1/plugins", headers=AUTHORIZATION).json()
                entry = next(
                    item for item in catalog["entries"] if item["plugin_id"] == AGENT_PLUGIN_ID
                )
                identity = {
                    f"expected_{key}": entry[key]
                    for key in (
                        "source_version",
                        "source_manifest_digest",
                        "lifecycle_version",
                        "lifecycle_state",
                    )
                }
                prior_rollovers = len(rollovers)
                rejected = client.post(
                    f"/api/v1/plugins/{AGENT_PLUGIN_ID}/activate",
                    headers=AUTHORIZATION,
                    json={**identity, "expected_source_manifest_digest": "sha256:" + "0" * 64},
                )
                self.assertEqual(rejected.status_code, 409, rejected.text)
                self.assertEqual(len(rollovers), prior_rollovers)
                repaired = client.post(
                    f"/api/v1/plugins/{AGENT_PLUGIN_ID}/activate",
                    headers=AUTHORIZATION,
                    json=identity,
                )
                self.assertEqual(repaired.status_code, 200, repaired.text)
                self.assertTrue(repaired.json()["already_activated"])
                self.assertFalse(repaired.json()["event_appended"])
                self.assertEqual(repaired.json()["runtime_reconciliation"], "managed_reconnect")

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
                completed = restarted.post(
                    "/api/v1/onboarding/apply", headers=AUTHORIZATION, json=request
                )
                self.assertEqual(completed.status_code, 200, completed.text)
                self.assertFalse(completed.json()["restart_required"])
                unchanged = restarted.post(
                    f"/api/v1/plugins/{AGENT_PLUGIN_ID}/activate",
                    headers=AUTHORIZATION,
                    json=identity,
                )
                self.assertEqual(unchanged.status_code, 200, unchanged.text)
                self.assertTrue(unchanged.json()["already_activated"])
                self.assertFalse(unchanged.json()["event_appended"])
                self.assertEqual(unchanged.json()["runtime_reconciliation"], "not_required")


if __name__ == "__main__":
    unittest.main()
