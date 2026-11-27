"""Authenticated read-only inspection of the running Core's retained provider."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.substrate_inspection.storage import AppCoreStorageReader
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.bootstrap.storage.destination import publish_destination
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.plugin_api.infrastructure.setup_fields_v1 import StorageSetupField
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import StaticStatusService

_MODULE = "branespace.app.server.features.substrate_inspection.storage"
_HEADERS = {"Authorization": "Bearer disposable-storage-inspection"}


class CoreStorageInspectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.home = Path(cls.directory.name).resolve() / "personal"
        initialize_selected_core(cls.home)
        cls.selected = cls.enterClassContext(select_core_storage(cls.home))

    def client(self, reader):
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    core_storage_reader=reader,
                    local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                        expected_token="disposable-storage-inspection",
                        authority_scope="local-node:storage-inspection",
                    ),
                )
            )
        )

    def test_real_selected_database_is_checked_without_reselection(self):
        reader = AppCoreStorageReader(self.selected)
        with patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("inspection must retain startup's selection"),
        ):
            response = self.client(reader).get("/api/v1/core-storage", headers=_HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.json()
        self.assertTrue(body["available"])
        self.assertEqual(body["engine"], "sqlite")
        self.assertEqual(body["store_id"], self.selected.binding.store_id)
        self.assertEqual(body["home"], str(self.home))
        self.assertEqual(body["details"][0]["label"], "Database file")

    def test_missing_wrong_or_duplicate_authority_cannot_inspect(self):
        reader = Mock()
        for headers in ({}, {"Authorization": "Bearer incorrect"}, list(_HEADERS.items()) * 2):
            with self.subTest(headers=headers):
                response = self.client(reader).get("/api/v1/core-storage", headers=headers)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["cache-control"], "no-store")
        reader.inspect.assert_not_called()

    def test_destination_selectors_and_mutation_are_not_supported(self):
        reader = Mock()
        client = self.client(reader)
        response = client.get("/api/v1/core-storage?home=/another/home", headers=_HEADERS)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(client.post("/api/v1/core-storage", headers=_HEADERS).status_code, 405)
        reader.inspect.assert_not_called()

    def test_unavailable_database_retains_configuration_without_raw_driver_error(self):
        reader = AppCoreStorageReader(self.selected)
        with patch(
            f"{_MODULE}.require_selected_core_ready",
            side_effect=RuntimeError("private-driver-detail"),
        ):
            response = self.client(reader).get("/api/v1/core-storage", headers=_HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["available"])
        self.assertNotIn("private-driver-detail", response.text)
        self.assertEqual(response.json()["store_id"], self.selected.binding.store_id)

    def test_inspection_error_is_closed_and_sanitized(self):
        reader = Mock()
        reader.inspect.side_effect = RuntimeError("synthetic-sensitive-coordinate")
        response = self.client(reader).get("/api/v1/core-storage", headers=_HEADERS)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("synthetic-sensitive-coordinate", response.text)

    def test_remote_details_use_only_declared_nonsecret_active_fields(self):
        fields = (
            StorageSetupField("host", "Database host", "text", "", limit=253),
            StorageSetupField(
                "kind",
                "Identifier",
                "choice",
                "service",
                choices=(("service", "Service name"), ("sid", "SID")),
            ),
            StorageSetupField(
                "service", "Service name", "text", "", limit=255, when=("kind", "service")
            ),
            StorageSetupField("sid", "SID", "text", "", limit=255, when=("kind", "sid")),
            StorageSetupField(
                "certificate", "Custom CA", "certificate", "", limit=1024, optional=True
            ),
        )
        destination = dict(
            host="db.example.test",
            kind="sid",
            service="",
            sid="INSTANCE",
            certificate="synthetic-certificate-bytes",
            runtime_secret_ref="synthetic-vault-reference",
            operator_secret_ref="synthetic-operator-reference",
            unexpected="synthetic-secret",
        )
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "config").mkdir(mode=0o700)
            digest = publish_destination(home, json.dumps(destination).encode())
            selected = replace(
                self.selected,
                home=home,
                engine="fixture-remote",
                binding=replace(
                    self.selected.binding,
                    destination_digest=digest,
                ),
            )
            with patch(f"{_MODULE}.binding_profile", return_value=SimpleNamespace(fields=fields)):
                reader = AppCoreStorageReader(selected)
            response = self.client(reader).get("/api/v1/core-storage", headers=_HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [(row["label"], row["value"]) for row in response.json()["details"]],
            [
                ("Database host", "db.example.test"),
                ("Identifier", "SID"),
                ("SID", "INSTANCE"),
                ("Custom CA", "Configured"),
            ],
        )
        self.assertNotIn("synthetic-", response.text)

    def test_conditional_details_honor_provider_defaults_in_saved_coordinates(self):
        fields = (
            StorageSetupField(
                "kind",
                "Identifier",
                "choice",
                "service",
                choices=(("service", "Service name"), ("sid", "SID")),
            ),
            StorageSetupField(
                "service", "Service name", "text", "", limit=255, when=("kind", "service")
            ),
        )
        selected = replace(
            self.selected, binding=replace(self.selected.binding, destination_digest="a" * 64)
        )
        with patch(f"{_MODULE}.binding_profile", return_value=SimpleNamespace(fields=fields)):
            reader = AppCoreStorageReader(selected)
        with patch(f"{_MODULE}.read_destination", return_value=b'{"service":"FREEPDB1"}'):
            projection = reader.inspect()
        self.assertEqual(
            [(row.label, row.value) for row in projection.details],
            [
                ("Identifier", "Service name"),
                ("Service name", "FREEPDB1"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
