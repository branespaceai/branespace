"""Only closed adapter probe facts cross native setup's result boundary."""

import json
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import admitted_provider
from branespace.app.runtime.storage_setup.connection_test import ConnectionTestCredentials
from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
from branespace.app.runtime.storage_setup.profiles import PersonalSetupProfile, setup_profile
from branespace.bootstrap.adapters.secrets.boot_credentials import BootCredentialVault
from branespace.bootstrap.storage.credential_intents import read_setup_custody
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.core_storage_v1 import (
    StorageSetupNativeIndexFact,
    StorageSetupProbeFailure,
)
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

    def successful_probe(self, fact):
        payload = self.payload("personal-core.v1")
        test_id = payload["test_id"]
        with patch(
            "branespace.data_layer.postgresql.runtime.provider.probe_initialization_credentials",
            return_value=fact,
        ):
            self.owner.dispatch("test-connection", payload)
            self.owner._thread.join(10)
            self.assertFalse(self.owner._thread.is_alive())
        result = self.owner.inspect()
        self.assertEqual(payload, {})
        self.assertEqual(result["operation"]["connection_test_id"], test_id)
        self.assertEqual(self.api.creates, 0)
        self.assertEqual(read_setup_custody(self.home).intents, ())
        self.assertEqual(read_bindings(self.home), (None, None))
        self.assertEqual(list((self.home / "data").iterdir()), [])
        return result

    def test_optional_facts_are_content_free_correlated_and_replaced_by_each_probe(self):
        from branespace.surfaces.http.features.governance.storage_setup.schemas import Snapshot

        for state in ("configuration_required", "ready", "unavailable"):
            with self.subTest(state=state):
                fact = StorageSetupNativeIndexFact(state)
                result = self.successful_probe(fact)
                self.assertEqual(result["operation"]["state"], "completed")
                self.assertIsNone(result["operation"]["error_code"])
                self.assertEqual(result["operation"]["native_index"], fact.to_payload())
                self.assertEqual(
                    Snapshot.model_validate(result).operation.native_index.state, state
                )
                for private in ("synthetic-runtime", "synthetic-operator"):
                    self.assertNotIn(private, json.dumps(result))
                for private in ("SELECT", "SYS."):
                    self.assertNotIn(private, json.dumps(result["operation"]))
                result["operation"]["native_index"]["state"] = "modified snapshot"
                self.assertEqual(
                    self.owner.inspect()["operation"]["native_index"], fact.to_payload()
                )
        result = self.successful_probe(None)
        self.assertEqual(result["operation"]["state"], "completed")
        self.assertNotIn("native_index", result["operation"])
        self.assertIsNone(Snapshot.model_validate(result).operation.native_index)

    def test_failed_outer_cleanup_withholds_observed_native_fact(self):
        settled = []

        @contextmanager
        def unacknowledged(home):
            with personal_storage_maintenance(home) as custody:
                yield custody
            settled.append(True)
            raise RuntimeError("private outer cleanup diagnostic")

        with patch(
            "branespace.app.runtime.storage_setup.operations.personal_storage_maintenance",
            side_effect=unacknowledged,
        ):
            result = self.successful_probe(StorageSetupNativeIndexFact("ready"))
        self.assertEqual(settled, [True])
        self.assertEqual(result["operation"]["state"], "unavailable")
        self.assertEqual(result["operation"]["error_code"], "setup_recovery_required")
        self.assertNotIn("native_index", result["operation"])
        self.assertNotIn("private outer cleanup diagnostic", json.dumps(result))

    def test_other_adapter_factories_keep_unreported_probe_results(self):
        self.assertEqual(self.owner.inspect()["state"], "blank")
        for engine, port, probe_path in (
            ("sqlite", None, None),
            ("postgresql", 5432, "postgresql.runtime.provider"),
            ("mysql", 3306, "mysql.runtime.privileges"),
            ("sqlserver", 1433, "sqlserver.runtime.privileges"),
        ):
            with self.subTest(engine=engine), personal_storage_maintenance(self.home):
                profile = setup_profile(
                    self.home, "personal-core.v1", f"branespace.storage.{engine}.bundled"
                )
                destination = None
                if engine != "sqlite":
                    values = {
                        "host": "localhost",
                        "port": port,
                        "database": "synthetic",
                        "namespace": "dbo" if engine == "sqlserver" else "synthetic",
                        "runtime_user": "runtime",
                        "operator_user": "operator",
                    }
                    destination = {
                        field.key: values.get(field.key, field.default) for field in profile.fields
                    }
                intent = profile.prepare(destination)
                credentials = ConnectionTestCredentials(
                    self.home,
                    intent,
                    {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
                )
                try:
                    if probe_path is None:
                        self.assertIsNone(profile.probe(intent, credentials))
                    else:
                        with patch(
                            f"branespace.data_layer.{probe_path}.probe_initialization_credentials",
                            return_value=None,
                        ) as probe:
                            self.assertIsNone(profile.probe(intent, credentials))
                        probe.assert_called_once()
                        self.assertEqual(probe.call_args.kwargs, {})
                finally:
                    credentials.clear()
        self.assertEqual(read_setup_custody(self.home).intents, ())
        self.assertEqual(read_bindings(self.home), (None, None))
        self.assertEqual(self.api.creates, 0)

    def test_invalid_optional_fact_is_never_projected(self):
        class ForeignFact(StorageSetupNativeIndexFact):
            pass

        corrupted = StorageSetupNativeIndexFact("ready")
        object.__setattr__(corrupted, "state", "private native diagnostic")
        for fact in ({"state": "ready"}, corrupted, ForeignFact("ready")):
            with self.subTest(kind=type(fact).__name__):
                result = self.successful_probe(fact)
                self.assertEqual(result["operation"]["state"], "unavailable")
                self.assertEqual(result["operation"]["error_code"], "target_unavailable")
                self.assertNotIn("native_index", result["operation"])
                self.assertNotIn("private native diagnostic", json.dumps(result))

    def test_create_rechecks_optional_fact_without_blocking_storage_or_persisting_it(self):
        descriptor = admitted_provider("personal-core.v1", engine="sqlite")
        self.owner.dispatch(
            "prepare",
            {
                "profile": descriptor.profile,
                "provider_id": descriptor.provider_id,
                "artifact_digest": descriptor.artifact_digest,
                "destination": None,
            },
        )
        self.owner._thread.join(10)
        intent = self.owner.inspect()["intent"]
        original = PersonalSetupProfile._services
        probes = []

        def services(profile, intent, vault=None):
            def probe():
                probes.append(True)
                return StorageSetupNativeIndexFact("configuration_required")

            return replace(original(profile, intent, vault), probe_initialization=probe)

        with patch.object(PersonalSetupProfile, "_services", services):
            self.owner.dispatch(
                "create",
                {
                    "intent_id": intent["intent_id"],
                    "expected_revision": intent["revision"],
                    "passwords": {},
                },
            )
            self.owner._thread.join(10)
            self.assertFalse(self.owner._thread.is_alive())
        result = self.owner.inspect()
        self.assertEqual(probes, [True])
        self.assertEqual(result["state"], "personal_ready", result)
        self.assertEqual(result["intent"]["state"], "published")
        self.assertEqual(result["operation"]["state"], "completed")
        self.assertEqual(result["operation"]["native_index"]["state"], "configuration_required")
        self.assertIsNotNone(read_bindings(self.home)[1])
        self.owner.close()
        self.owner = StorageSetupOwner(
            self.home, generation_id=str(uuid4()), owned_vault=BootCredentialVault(self.api)
        )
        self.addCleanup(self.owner.close)
        self.assertEqual(self.owner.inspect()["state"], "personal_ready")
        self.assertNotIn("native_index", self.owner.inspect()["operation"])

    def test_fact_contract_and_http_boundary_reject_unknown_or_unsettled_facts(self):
        from pydantic import ValidationError

        from branespace.surfaces.http.features.governance.storage_setup.schemas import Operation

        for invalid in ("", None, [], 1, "private native diagnostic"):
            with (
                self.subTest(invalid=type(invalid).__name__),
                self.assertRaises(CoreStorageUnavailable),
            ):
                StorageSetupNativeIndexFact(invalid)
        fact = StorageSetupNativeIndexFact("ready").to_payload()
        for state in ("idle", "running", "unavailable", "outcome_unknown"):
            with self.subTest(state=state), self.assertRaises(ValidationError):
                Operation.model_validate({"state": state, "error_code": None, "native_index": fact})
        for value in ({**fact, "guidance": "execute SQL"}, {**fact, "error": "private"}):
            with self.assertRaises(ValidationError):
                Operation.model_validate(
                    {"state": "completed", "error_code": None, "native_index": value}
                )

    def test_create_preserves_closed_probe_diagnostic_before_storage_entry(self):
        self._assert_create_probe_diagnostic("personal-core.v1")

    def test_managed_create_preserves_closed_probe_diagnostic_before_storage_entry(self):
        self._assert_create_probe_diagnostic("managed-core.model-only.v1")

    def _assert_create_probe_diagnostic(self, profile):
        payload = self.payload(profile)
        passwords = payload.pop("passwords")
        payload.pop("test_id")
        self.owner.dispatch("prepare", payload)
        self.owner._thread.join(10)
        self.assertFalse(self.owner._thread.is_alive())
        intent = self.owner.inspect()["intent"]
        failure = StorageSetupProbeFailure("operator_permissions_required")
        failure.args = ("private native diagnostic",)
        with (
            patch(
                "branespace.data_layer.postgresql.runtime.provider.probe_initialization_credentials",
                side_effect=failure,
            ),
            patch(
                "branespace.app.runtime.storage_setup.profiles.PersonalSetupProfile.initialize"
            ) as init,
            patch(
                "branespace.app.runtime.storage_setup.profiles.ManagedSetupProfile.initialize"
            ) as managed,
        ):
            values = {
                "intent_id": intent["intent_id"],
                "expected_revision": intent["revision"],
                "passwords": passwords,
            }
            self.owner.dispatch("create", values)
            self.owner._thread.join(10)
            self.assertFalse(self.owner._thread.is_alive())
        init.assert_not_called()
        managed.assert_not_called()
        result = self.owner.inspect()
        self.assertEqual(result["operation"]["error_code"], "operator_permissions_required")
        self.assertEqual(read_setup_custody(self.home).active.state, "credentials_verified")
        self.assertEqual(read_bindings(self.home), (None, None))
        self.assertEqual(list((self.home / "data").iterdir()), [])
        self.assertEqual(values, {})
        self.assertEqual(self.api.creates, 2)
        for private in ("synthetic-runtime", "synthetic-operator", "private native diagnostic"):
            self.assertNotIn(private, json.dumps(result))
