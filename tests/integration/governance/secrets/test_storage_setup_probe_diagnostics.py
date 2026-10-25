"""Only closed adapter probe facts cross native setup's result boundary."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import admitted_provider
from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
from branespace.bootstrap.adapters.secrets.boot_credentials import BootCredentialVault
from branespace.bootstrap.storage.credential_intents import read_setup_custody
from branespace.bootstrap.storage.files import read_bindings
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.core_storage_v1 import StorageSetupProbeFailure
from tests.integration.governance.secrets.test_storage_setup_operations import OwnedAPI


class StorageSetupProbeDiagnosticTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "home"
        self.api = OwnedAPI()
        self.owner = StorageSetupOwner(
            self.home, generation_id=str(uuid4()), owned_vault=BootCredentialVault(self.api)
        )
        self.addCleanup(self.owner.close)

    def payload(self, profile):
        descriptor = admitted_provider(profile, engine="postgresql")
        return {
            "profile": descriptor.profile,
            "provider_id": descriptor.provider_id,
            "artifact_digest": descriptor.artifact_digest,
            "destination": {
                "host": "localhost",
                "port": 5432,
                "database": "synthetic",
                "namespace": "synthetic",
                "runtime_user": "runtime",
                "operator_user": "operator",
                "transport": "tls",
                "tls_ca_certificate": "",
            },
            "passwords": {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
            "test_id": str(uuid4()),
        }

    def run_probe(self, failure, profile="personal-core.v1"):
        payload = self.payload(profile)
        test_id = payload["test_id"]
        with patch(
            "branespace.data_layer.postgresql.runtime.provider.probe_initialization_credentials",
            side_effect=failure,
        ):
            self.owner.dispatch("test-connection", payload)
            self.owner._thread.join(10)
            self.assertFalse(self.owner._thread.is_alive())
        result = self.owner.inspect()
        self.assertEqual(result["operation"]["connection_test_id"], test_id)
        self.assertEqual(result["operation"]["state"], "unavailable")
        self.assertEqual(payload, {})
        self.assertEqual(self.api.creates, 0)
        self.assertEqual(read_setup_custody(self.home).intents, ())
        self.assertEqual(read_bindings(self.home), (None, None))
        self.assertEqual(list((self.home / "data").iterdir()), [])
        self.assertNotIn("synthetic-runtime", json.dumps(result))
        self.assertNotIn("synthetic-operator", json.dumps(result))
        self.assertNotIn("private native diagnostic", json.dumps(result))
        return result["operation"]["error_code"]

    def test_personal_and_managed_probes_project_only_closed_codes(self):
        for profile in ("personal-core.v1", "managed-core.model-only.v1"):
            for code in StorageSetupProbeFailure.CODES:
                with self.subTest(profile=profile, code=code):
                    failure = StorageSetupProbeFailure(code)
                    failure.args = ("private native diagnostic",)
                    self.assertEqual(self.run_probe(failure, profile), code)

    def test_unknown_corrupted_and_subclass_diagnostics_are_not_projected(self):
        class ForeignFailure(StorageSetupProbeFailure):
            pass

        corrupted = StorageSetupProbeFailure("operator_permissions_required")
        corrupted.code = "private native diagnostic"
        unhashable = StorageSetupProbeFailure("operator_permissions_required")
        unhashable.code = []
        absent = StorageSetupProbeFailure("operator_permissions_required")
        del absent.code
        failures = (
            RuntimeError("synthetic-runtime private native diagnostic"),
            corrupted,
            unhashable,
            absent,
            ForeignFailure("operator_permissions_required"),
        )
        for failure in failures:
            with self.subTest(kind=type(failure).__name__):
                self.assertEqual(self.run_probe(failure), "target_unavailable")

    def test_probe_contract_rejects_unbounded_diagnostics_without_echo(self):
        for value in ("private native diagnostic", "", None, [], 1):
            with self.subTest(kind=type(value).__name__):
                with self.assertRaises(CoreStorageUnavailable) as failure:
                    StorageSetupProbeFailure(value)
                self.assertEqual(
                    str(failure.exception), "Storage setup probe diagnostic is invalid."
                )
