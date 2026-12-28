from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
    provider,
    stage_first_run_bundle_catalogs,
    stage_manifest_plugin,
)
from tests.support.secrets.local_http import RecordingSecretVault


class MultipleModelProvidersTests(unittest.TestCase):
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
