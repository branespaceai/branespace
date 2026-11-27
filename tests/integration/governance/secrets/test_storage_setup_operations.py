"""Real custody files and initialization with bounded native-vault fault seams."""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import admitted_provider, select_core_storage
from branespace.app.runtime.storage_setup.credentials import SetupOperationFailure
from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
from branespace.bootstrap.adapters.secrets.boot_credentials import BootCredentialVault
from branespace.bootstrap.storage.credential_claims import BootCredentialOwnershipError
from branespace.bootstrap.storage.credential_intents import CoreSetupCustody, read_setup_custody
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.secrets import SecretBackendUnavailable, SecretNotFound
from tests.integration.substrate.runtime.test_core_storage_maintenance import (
    NativeStoragePackageFixture,
)


class OwnedAPI:
    def __init__(self):
        self.items = {}
        self.creates = 0
        self.lose_write_ack = False
        self.entered = None
        self.release = None

    def create_only(self, service, account, value):
        self.creates += 1
        if self.entered is not None:
            self.entered.set()
            if not self.release.wait(5):
                raise AssertionError("native writer was not released")
        if account in self.items:
            raise BootCredentialOwnershipError("unavailable")
        self.items[account] = value
        if self.lose_write_ack:
            raise SecretBackendUnavailable("unavailable")

    def read_checked(self, service, account, validate):
        if account not in self.items:
            raise SecretNotFound("unavailable")
        return validate(self.items[account])

    def delete_checked(self, service, account, validate):
        self.read_checked(service, account, validate)
        del self.items[account]


class StorageSetupOperationsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "home"
        self.api = OwnedAPI()
        self.vault = BootCredentialVault(self.api)
        self.owner = self.new_owner()
        self.destination = {
            "host": "localhost",
            "port": 5432,
            "database": "synthetic",
            "namespace": "synthetic",
            "runtime_user": "runtime",
            "operator_user": "operator",
            "transport": "tls",
            "tls_ca_certificate": "",
        }

    def test_transport_modes_are_adapter_validated_and_managed_never_accepts_tcp(self):
        from dataclasses import replace
        from types import SimpleNamespace

        from branespace.app.runtime.storage_setup.profiles import setup_profile
        from branespace.data_layer.mysql.database.destination import MySQLCoreDestination
        from branespace.data_layer.mysql.runtime.provider import (
            compose_managed_core_storage as mysql,
        )
        from branespace.data_layer.oracle.database.destination import OracleCoreDestination
        from branespace.data_layer.oracle.runtime.provider import (
            compose_managed_core_storage as oracle,
        )
        from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination
        from branespace.data_layer.postgresql.runtime.provider import (
            compose_managed_core_storage as postgres,
        )
        from branespace.data_layer.sqlserver.database.destination import SQLServerCoreDestination
        from branespace.data_layer.sqlserver.runtime.provider import (
            compose_managed_core_storage as sqlserver,
        )

        common = dict(
            host="localhost",
            port=1521,
            runtime_secret_ref="env:BRANE_RUNTIME",
            operator_secret_ref="env:BRANE_OPERATOR",
            runtime_user="runtime",
            operator_user="owner",
        )
        cases = [
            (PostgreSQLCoreDestination, postgres, dict(database="core", namespace="core")),
            (
                OracleCoreDestination,
                oracle,
                dict(
                    service_name="FREEPDB1",
                    namespace="BRANE_CORE",
                    runtime_user="BRANE_RUNTIME",
                    operator_user="BRANE_CORE",
                ),
            ),
            (
                MySQLCoreDestination,
                mysql,
                dict(database="core", runtime_account_host="%", operator_account_host="%"),
            ),
            (SQLServerCoreDestination, sqlserver, dict(database="core", namespace="dbo")),
        ]
        for cls, managed_factory, extra in cases:
            with self.subTest(engine=cls.__name__):
                target = cls(**{**common, **extra})
                if cls is SQLServerCoreDestination:
                    with self.assertRaises(CoreStorageUnavailable):
                        replace(target, namespace="core")
                self.assertEqual(target.transport, "tls")
                local = replace(target, transport="local-tcp")
                self.assertEqual(local.runtime(SimpleNamespace()).host, "127.0.0.1")
                self.assertTrue(local.runtime(SimpleNamespace()).local_tcp)
                with self.assertRaises(CoreStorageUnavailable):
                    replace(local, host="database.example.test")
                with self.assertRaises(CoreStorageUnavailable):
                    replace(local, host="192.168.1.10")
                with self.assertRaises(CoreStorageUnavailable):
                    managed_factory(SimpleNamespace(destination=local.to_bytes()))
        self.assertEqual(self.owner.inspect()["state"], "blank")
        profile = setup_profile(self.home, "personal-core.v1", "branespace.storage.oracle.bundled")
        inputs = dict(
            host="localhost",
            port=1521,
            connection_type="service-name",
            service_name="FREEPDB1",
            sid="",
            namespace="BRANE_CORE",
            runtime_user="BRANE_RUNTIME",
            operator_user="BRANE_CORE",
            transport="local-tcp",
            tls_ca_certificate="",
            backup_directory="",
        )
        intent = profile.prepare(inputs)
        self.assertEqual(json.loads(intent.destination)["transport"], "local-tcp")
        with self.assertRaises(CoreStorageUnavailable):
            setup_profile(
                self.home, "managed-core.model-only.v1", "branespace.storage.oracle.bundled"
            ).prepare(inputs)

    def test_certificate_import_rejects_private_keys_and_malformed_public_material(self):
        import base64

        from branespace.data_layer.common.transport.security import certificate_bytes, setup_fields
        from branespace.plugin_api.infrastructure.setup_fields_v1 import storage_setup_fields

        fields = setup_fields(personal=True)
        self.assertEqual(storage_setup_fields([field.to_payload() for field in fields]), fields)
        for value in (
            "!",
            base64.b64encode(
                b"-----BEGIN PRIVATE KEY-----\nsecret\n-----END PRIVATE KEY-----"
            ).decode(),
            base64.b64encode(
                b"-----BEGIN CERTIFICATE-----\ninvalid\n-----END CERTIFICATE-----"
            ).decode(),
            "a" * 24577,
        ):
            with self.subTest(length=len(value)), self.assertRaises(ValueError):
                certificate_bytes(value)
        self.assertEqual(certificate_bytes(""), b"")

    def new_owner(self):
        owner = StorageSetupOwner(self.home, generation_id=str(uuid4()), owned_vault=self.vault)
        self.addCleanup(owner.close)
        return owner

    def run_operation(self, name, payload):
        self.owner.dispatch(name, payload)
        self.owner._thread.join(10)
        self.assertFalse(self.owner._thread.is_alive())
        return self.owner.inspect()

    @staticmethod
    def target(snapshot):
        intent = snapshot["intent"]
        return {"intent_id": intent["intent_id"], "expected_revision": intent["revision"]}

    def prepare(self, managed=False):
        descriptor = admitted_provider(
            "managed-core.model-only.v1" if managed else "personal-core.v1"
        )
        return self.run_operation(
            "prepare",
            {
                "profile": descriptor.profile,
                "provider_id": descriptor.provider_id,
                "artifact_digest": descriptor.artifact_digest,
                "destination": self.destination if managed else None,
            },
        )

    def test_catalog_is_available_before_any_setup_or_storage_record_exists(self):
        from branespace.app.runtime.storage_setup.profiles import setup_catalog
        from branespace.surfaces.http.features.governance.storage_setup.schemas import Snapshot

        self.assertFalse((self.home / "config/core-storage.lock").exists())
        choices = setup_catalog(self.home)
        self.assertEqual(sum(item["is_default"] for item in choices), 1)
        self.assertEqual(choices[0]["engine"], "sqlite")
        Snapshot.model_validate(self.owner.inspect())
        self.assertEqual(read_setup_custody(self.home).intents, ())
        self.assertEqual(read_bindings(self.home), (None, None))
        self.assertEqual(list((self.home / "data").iterdir()), [])

    def connection_test_payload(self, *, managed=False):
        descriptor = admitted_provider(
            "managed-core.model-only.v1" if managed else "personal-core.v1", engine="postgresql"
        )
        return {
            "profile": descriptor.profile,
            "provider_id": descriptor.provider_id,
            "artifact_digest": descriptor.artifact_digest,
            "destination": self.destination.copy(),
            "passwords": {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
            "test_id": str(uuid4()),
        }

    def test_connection_probe_composes_each_profile_without_vault_or_durable_setup(self):
        for managed in (False, True):
            with self.subTest(managed=managed):
                readers = []

                def probe(operator, runtime, readers=readers):
                    self.assertEqual(operator.password(), "synthetic-operator")
                    self.assertEqual(runtime.password(), "synthetic-runtime")
                    readers.extend((operator.password, runtime.password))

                payload = self.connection_test_payload(managed=managed)
                test_id = payload["test_id"]
                with patch(
                    "branespace.data_layer.postgresql.runtime.provider.probe_initialization_credentials",
                    side_effect=probe,
                ):
                    result = self.run_operation("test-connection", payload)
                self.assertEqual(
                    result["operation"],
                    {
                        "state": "completed",
                        "error_code": None,
                        "connection_test_id": test_id,
                    },
                )
                self.assertEqual(len(readers), 2)
                for reader in readers:
                    with self.assertRaises(SetupOperationFailure):
                        reader()
                self.assertEqual(payload, {})
                self.assertEqual(self.api.creates, 0)
                self.assertEqual(read_setup_custody(self.home).intents, ())
                self.assertEqual(read_bindings(self.home), (None, None))
                self.assertEqual(list((self.home / "data").iterdir()), [])
                self.assertNotIn("synthetic-runtime", json.dumps(result))

    def test_connection_probe_failure_is_closed_and_does_not_retain_passwords(self):
        payload = self.connection_test_payload()
        with patch(
            "branespace.data_layer.postgresql.runtime.provider.probe_initialization_credentials",
            side_effect=RuntimeError("synthetic-runtime must not reach diagnostics"),
        ):
            result = self.run_operation("test-connection", payload)
        self.assertEqual(result["operation"]["error_code"], "target_unavailable")
        self.assertNotIn("synthetic-runtime", json.dumps(result))
        self.assertEqual(payload, {})
        self.assertEqual(self.api.creates, 0)
        self.assertEqual(read_setup_custody(self.home).intents, ())

    def test_connection_probe_rejects_stale_provider_or_existing_setup_before_connecting(self):
        payload = self.connection_test_payload()
        payload["artifact_digest"] = "0" * 64
        with patch(
            "branespace.app.runtime.storage_setup.profiles.PersonalSetupProfile.probe"
        ) as probe:
            self.assertEqual(
                self.run_operation("test-connection", payload)["operation"]["error_code"],
                "target_unavailable",
            )
            self.prepare()
            result = self.run_operation("test-connection", self.connection_test_payload())
            self.assertEqual(result["operation"]["error_code"], "setup_conflict")
            probe.assert_not_called()
        self.assertEqual(self.api.creates, 0)

    def test_connection_probe_retains_native_ownership_and_excludes_other_dispatch(self):
        entered, release = threading.Event(), threading.Event()

        def probe(*args):
            entered.set()
            if not release.wait(5):
                raise AssertionError("probe was not released")

        payload = self.connection_test_payload()
        test_id = payload["test_id"]
        with patch(
            "branespace.app.runtime.storage_setup.profiles.PersonalSetupProfile.probe",
            side_effect=probe,
        ):
            try:
                self.owner.dispatch("test-connection", payload)
                self.assertTrue(entered.wait(5))
                conflicting = self.connection_test_payload()
                blocked = self.owner.dispatch("test-connection", conflicting)
                self.assertEqual(conflicting, {})
                self.assertEqual(blocked["operation"]["connection_test_id"], test_id)
                self.assertEqual(blocked["operation"]["state"], "running")
                closing = threading.Thread(target=self.owner.close)
                closing.start()
                closing.join(0.05)
                self.assertTrue(closing.is_alive())
            finally:
                release.set()
                self.owner.close()
            closing.join(5)
        self.assertEqual(payload, {})
        self.assertEqual(self.api.creates, 0)

    def test_personal_prepare_does_not_create_database_then_offline_create_survives_restart(self):
        with patch("socket.socket.connect", side_effect=AssertionError("network forbidden")):
            prepared = self.prepare()
            self.assertEqual(prepared["state"], "setup")
            self.assertEqual(read_bindings(self.home), (None, None))
            self.assertEqual(list((self.home / "data").iterdir()), [])
            ready = self.run_operation("create", {**self.target(prepared), "passwords": {}})
            self.assertEqual(ready["state"], "personal_ready", ready)
            binding = select_core_storage(self.home).binding
            self.owner.close()
            self.owner = self.new_owner()
            reopened = self.owner.inspect()
            self.assertEqual(reopened["intent"], ready["intent"])
            self.assertEqual(select_core_storage(self.home).binding, binding)
            response = self.owner.request_continue(self.target(reopened))
            self.assertEqual(response["state"], "personal_handoff_requested")

    def test_stale_revision_never_enters_vault_or_initializer(self):
        prepared = self.prepare(managed=True)
        result = self.run_operation(
            "create",
            {
                **self.target(prepared),
                "expected_revision": 9,
                "passwords": {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
            },
        )
        self.assertEqual(result["operation"]["error_code"], "setup_conflict")
        self.assertEqual(self.api.creates, 0)
        self.assertEqual(read_bindings(self.home), (None, None))

    def test_lost_write_ack_reconciles_exact_owned_item_without_second_write(self):
        prepared = self.prepare(managed=True)
        self.api.lose_write_ack = True
        result = self.run_operation(
            "create",
            {
                **self.target(prepared),
                "passwords": {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
            },
        )
        self.assertEqual(result["operation"]["state"], "outcome_unknown")
        self.assertEqual(result["intent"]["credentials"]["runtime"], "write_entered")
        self.owner.close()
        self.owner = self.new_owner()
        inspected = self.owner.inspect()
        reconciled = self.run_operation("reconcile", self.target(inspected))
        self.assertEqual(reconciled["intent"]["credentials"]["runtime"], "verified")
        self.assertEqual(self.api.creates, 1)
        self.assertEqual(read_bindings(self.home), (None, None))
        raw = (self.home / "config/core-storage.setup.json").read_text()
        for password in ("synthetic-runtime", "synthetic-operator"):
            self.assertNotIn(password, raw)
            self.assertNotIn(password, json.dumps(reconciled))

    def test_missing_uncertain_item_remains_unresolved_and_abandonment_retains_custody(self):
        prepared = self.prepare(managed=True)
        with patch.object(
            self.api, "create_only", side_effect=SecretBackendUnavailable("unavailable")
        ):
            result = self.run_operation(
                "create",
                {
                    **self.target(prepared),
                    "passwords": {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
                },
            )
        result = self.run_operation("reconcile", self.target(result))
        self.assertEqual(result["operation"]["state"], "outcome_unknown")
        abandoned = self.run_operation("abandon", self.target(result))
        self.assertIsNone(abandoned["intent"])
        retained = abandoned["retained_intents"][0]
        cleaned = self.run_operation(
            "cleanup",
            {
                "intent_id": retained["intent_id"],
                "expected_revision": retained["revision"],
            },
        )
        self.assertEqual(cleaned["operation"]["state"], "outcome_unknown")
        self.assertEqual(len(cleaned["retained_intents"]), 1)
        fresh = self.prepare(managed=True)
        self.assertNotEqual(fresh["intent"]["intent_id"], retained["intent_id"])
        self.assertEqual(len(fresh["retained_intents"]), 1)

    def test_cleanup_checks_exact_native_item_and_never_deletes_foreign_replacement(self):
        prepared = self.prepare(managed=True)
        self.api.lose_write_ack = True
        result = self.run_operation(
            "create",
            {
                **self.target(prepared),
                "passwords": {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
            },
        )
        account = next(iter(self.api.items))
        self.api.items[account] = "foreign-synthetic-value"
        result = self.run_operation("cleanup", self.target(result))
        self.assertEqual(result["operation"]["error_code"], "credential_ownership_conflict")
        self.assertEqual(self.api.items[account], "foreign-synthetic-value")

    def test_entered_initializer_failure_requires_explicit_reconcile_and_forbids_cleanup(self):
        prepared = self.prepare()
        from branespace.app.runtime.storage_setup.profiles import PersonalSetupProfile

        with patch.object(PersonalSetupProfile, "initialize", side_effect=OSError("lost ACK")):
            failed = self.run_operation("create", {**self.target(prepared), "passwords": {}})
        self.assertEqual(failed["intent"]["state"], "storage_entered")
        self.assertEqual(failed["operation"]["state"], "outcome_unknown")
        rejected = self.run_operation("cleanup", self.target(failed))
        self.assertEqual(rejected["operation"]["error_code"], "setup_conflict")
        self.owner.close()
        self.owner = self.new_owner()
        ready = self.run_operation("reconcile", self.target(self.owner.inspect()))
        self.assertEqual(ready["state"], "personal_ready", ready)

    def test_close_and_competing_operations_do_not_release_a_live_native_writer(self):
        prepared = self.prepare(managed=True)
        self.api.entered, self.api.release = threading.Event(), threading.Event()
        self.owner.dispatch(
            "create",
            {
                **self.target(prepared),
                "passwords": {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
            },
        )
        self.assertTrue(self.api.entered.wait(3))
        with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(self.home):
            pass
        closing = threading.Thread(target=self.owner.close)
        closing.start()
        self.assertTrue(closing.is_alive())
        payload = {**self.target(prepared), "passwords": {"runtime": "must-be-cleared"}}
        self.owner.dispatch("create", payload)
        self.assertEqual(payload, {})
        self.api.release.set()
        closing.join(10)
        self.assertFalse(closing.is_alive())
        with personal_storage_maintenance(self.home):
            pass

    def test_monotonic_custody_rejects_rewind_and_abandoned_adoption(self):
        self.prepare(managed=True)
        record = read_setup_custody(self.home)
        intent = record.active.advance(
            state="writing", role="runtime", credential_state="write_entered"
        )
        record = record.replace(intent)
        with self.assertRaises(CoreStorageUnavailable):
            intent.advance(role="runtime", credential_state="unentered")
        abandoned = intent.advance(state="abandoned")
        with self.assertRaises(CoreStorageUnavailable):
            abandoned.advance(state="storage_entered")
        self.assertEqual(CoreSetupCustody.from_bytes(record.to_bytes()), record)

    def test_owned_resolver_refuses_unadopted_reference(self):
        self.prepare(managed=True)
        record = read_setup_custody(self.home)
        resolver = BootCredentialResolver(self.home, object(), owned=self.vault)
        with self.assertRaises(BootCredentialOwnershipError):
            resolver.read_secret(record.active.credentials[0].claim.secret_ref)

    def test_continue_requires_exact_ready_target(self):
        prepared = self.prepare()
        with self.assertRaises(SetupOperationFailure):
            self.owner.request_continue(self.target(prepared))
        ready = self.run_operation("create", {**self.target(prepared), "passwords": {}})
        with self.assertRaises(SetupOperationFailure):
            self.owner.request_continue({"expected_binding_digest": "a" * 64})
        self.assertEqual(
            self.owner.request_continue(
                {
                    "expected_binding_digest": ready["recovery"]["binding_digest"],
                }
            )["state"],
            "personal_handoff_requested",
        )

    def test_process_death_after_entered_marker_does_not_allow_password_retry(self):
        self.prepare(managed=True)
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                """
import os, sys
from pathlib import Path
from branespace.app.runtime.storage_setup.credentials import SetupMutation
from branespace.bootstrap.storage.credential_intents import read_setup_custody
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
home = Path(sys.argv[1])
with personal_storage_maintenance(home) as custody:
    mutation = SetupMutation(home, custody, read_setup_custody(home))
    mutation.save(mutation.record.active.advance(state="writing", role="runtime", credential_state="write_entered"))
    os._exit(77)
""",
                str(self.home),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 77, result.stderr)
        self.owner.close()
        self.owner = self.new_owner()
        before = self.owner.inspect()
        unresolved = self.run_operation("reconcile", self.target(before))
        self.assertEqual(unresolved["operation"]["state"], "outcome_unknown")
        retry = self.run_operation(
            "create",
            {
                **self.target(unresolved),
                "passwords": {"operator": "synthetic-operator"},
            },
        )
        self.assertEqual(retry["operation"]["state"], "outcome_unknown")
        self.assertEqual(self.api.creates, 0)
        self.assertEqual(read_bindings(self.home), (None, None))

    def test_capacity_never_evicts_uncertain_abandoned_credentials(self):
        for _ in range(8):
            prepared = self.prepare(managed=True)
            with patch.object(
                self.api, "create_only", side_effect=SecretBackendUnavailable("unavailable")
            ):
                failed = self.run_operation(
                    "create",
                    {
                        **self.target(prepared),
                        "passwords": {
                            "runtime": "synthetic-runtime",
                            "operator": "synthetic-operator",
                        },
                    },
                )
            self.run_operation("abandon", self.target(failed))
        before = read_setup_custody(self.home)
        denied = self.prepare(managed=True)
        self.assertEqual(denied["operation"]["error_code"], "setup_capacity")
        self.assertEqual(read_setup_custody(self.home), before)
        self.assertEqual(len(denied["retained_intents"]), 8)

    def test_personal_initialization_has_no_native_vault_dependency(self):
        with patch(
            "branespace.bootstrap.adapters.secrets.registry.default_secret_vault_registry",
            side_effect=AssertionError("no vault needed"),
        ):
            prepared = self.prepare()
            ready = self.run_operation("create", {**self.target(prepared), "passwords": {}})
        self.assertEqual(ready["state"], "personal_ready", ready)

    def test_headless_initialization_cannot_replace_a_prepared_setup_choice(self):
        from branespace.app.runtime.storage.selection import initialize_selected_core

        prepared = self.prepare(managed=True)
        before = read_setup_custody(self.home)
        with self.assertRaises(CoreStorageUnavailable):
            initialize_selected_core(self.home)
        self.assertEqual(read_setup_custody(self.home), before)
        self.assertEqual(read_bindings(self.home), (None, None))
        self.assertEqual(self.owner.inspect()["intent"], prepared["intent"])

    def test_never_entered_cleanup_has_no_native_vault_dependency(self):
        for managed in (False, True):
            with self.subTest(managed=managed):
                prepared = self.prepare(managed=managed)
                with patch.object(
                    self.owner, "_owned_vault", side_effect=AssertionError("unneeded vault")
                ):
                    settled = self.run_operation("cleanup", self.target(prepared))
                self.assertEqual(settled["operation"]["state"], "completed", settled)
                self.assertIsNone(settled["intent"])

    def test_lost_delete_ack_reconciles_absence_without_repeating_delete(self):
        prepared = self.prepare(managed=True)
        self.api.lose_write_ack = True
        failed = self.run_operation(
            "create",
            {
                **self.target(prepared),
                "passwords": {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
            },
        )
        deleted = []
        original = self.api.delete_checked

        def lose_ack(service, account, validate):
            original(service, account, validate)
            deleted.append(account)
            raise SecretBackendUnavailable("unavailable")

        with patch.object(self.api, "delete_checked", side_effect=lose_ack):
            unknown = self.run_operation("cleanup", self.target(failed))
        self.assertEqual(unknown["operation"]["state"], "outcome_unknown")
        retained = unknown["retained_intents"][0]
        settled = self.run_operation(
            "cleanup",
            {
                "intent_id": retained["intent_id"],
                "expected_revision": retained["revision"],
            },
        )
        self.assertEqual(settled["operation"]["state"], "completed", settled)
        self.assertEqual(settled["retained_intents"][0]["credentials"]["runtime"], "deleted")
        self.assertEqual(len(deleted), 1)

    def test_worker_start_refusal_clears_passwords_and_does_not_wedge_owner(self):
        prepared = self.prepare(managed=True)
        payload = {
            **self.target(prepared),
            "passwords": {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
        }
        with patch("threading.Thread.start", side_effect=RuntimeError("cannot start")):
            refused = self.owner.dispatch("create", payload)
        self.assertEqual(refused["operation"], {"state": "unavailable", "error_code": "setup_busy"})
        self.assertEqual(payload, {})
        self.assertIsNone(self.owner._thread)
        self.assertEqual(self.api.creates, 0)
        self.owner.close()

    def test_existing_personal_artifact_maintenance_has_exact_recovery_and_continue_target(self):
        from dataclasses import replace

        from branespace.app.runtime.storage.selection import (
            admitted_provider,
            initialize_selected_core,
        )

        initialize_selected_core(self.home)
        original = self.owner.inspect()
        old_digest = original["recovery"]["binding_digest"]
        self.assertIsNone(original["intent"])
        descriptor = replace(admitted_provider(), artifact_digest="b" * 64)
        with patch(
            "branespace.app.runtime.storage.selection.admitted_provider", return_value=descriptor
        ):
            unavailable = self.owner.inspect()
            self.assertEqual(unavailable["state"], "recovery_required")
            self.assertEqual(unavailable["recovery"]["binding_digest"], old_digest)
            ready = self.run_operation("maintain", {"expected_binding_digest": old_digest})
            self.assertEqual(ready["state"], "personal_ready", ready)
            self.assertNotEqual(ready["recovery"]["binding_digest"], old_digest)
            with self.assertRaises(SetupOperationFailure):
                self.owner.request_continue({"expected_binding_digest": old_digest})
            self.assertEqual(
                self.owner.request_continue(
                    {
                        "expected_binding_digest": ready["recovery"]["binding_digest"],
                    }
                )["state"],
                "personal_handoff_requested",
            )

    def test_missing_drivers_refuse_prepare_before_custody_even_when_choice_is_visible(self):
        with patch(
            "branespace.app.runtime.storage_setup.profiles.importlib.util.find_spec",
            return_value=None,
        ):
            choices = self.owner.inspect()["profiles"]
            self.assertEqual([item["engine"] for item in choices if item["available"]], ["sqlite"])
            self.assertFalse(any(item["engine"] == "postgresql" for item in choices))
            denied = self.prepare(managed=True)
            self.assertEqual(denied["operation"]["error_code"], "target_unavailable")
            self.assertIsNone(denied["intent"])
            sqlserver = [item for item in choices if item["engine"] == "sqlserver"]
            self.assertEqual(len(sqlserver), 2)
            for item in sqlserver:
                denied = self.run_operation(
                    "prepare",
                    {
                        "profile": item["id"],
                        "provider_id": item["provider_id"],
                        "artifact_digest": item["artifact_digest"],
                        "destination": {field["key"]: field["default"] for field in item["fields"]},
                    },
                )
                self.assertEqual(denied["operation"]["error_code"], "target_unavailable")
                self.assertIsNone(denied["intent"])
        self.assertEqual(self.api.creates, 0)
        self.assertEqual(read_setup_custody(self.home).intents, ())

    def test_destination_cannot_borrow_unowned_references_even_with_consistent_digests(self):
        import hashlib
        from dataclasses import replace

        from branespace.bootstrap.storage.credential_intents import CoreSetupIntent

        self.prepare(managed=True)
        intent = read_setup_custody(self.home).active
        target = json.loads(intent.destination)
        target["runtime_secret_ref"] = "env:FOREIGN"
        destination = (json.dumps(target, sort_keys=True, separators=(",", ":")) + "\n").encode()
        binding = replace(
            intent.binding, destination_digest=hashlib.sha256(destination).hexdigest()
        )
        credentials = tuple(
            replace(
                item,
                claim=replace(
                    item.claim,
                    target_digest=binding.identity.bootstrap_digest,
                ),
            )
            for item in intent.credentials
        )
        with self.assertRaises(CoreStorageUnavailable):
            CoreSetupIntent(binding, destination, credentials)


class PackagedStorageSetupTests(NativeStoragePackageFixture, unittest.TestCase):
    def test_manifest_setup_fields_are_closed_bounded_inert_non_secret_inputs(self):
        from branespace.app.runtime.storage.package_manifest import StoragePackageManifest

        self.inspect()
        field = {"key": "server", "label": "Server", "kind": "text", "default": "", "limit": 100}
        numeric = {
            "key": "partition",
            "label": "Partition",
            "kind": "integer",
            "default": 0,
            "minimum": 0,
            "maximum": 9,
        }
        manifest = {
            **self.manifest,
            "destination_kind": "coordinates",
            "destination": "config/core-storage.destination.json",
            "setup": {"label": "Private adapter", "fields": [field, numeric]},
        }
        accepted = StoragePackageManifest.from_bytes(json.dumps(manifest).encode())
        self.assertEqual([f.to_payload() for f in accepted.setup_fields], [field, numeric])
        managed = StoragePackageManifest.from_bytes(
            json.dumps({**manifest, "profile": "managed-core.model-only.v1"}).encode()
        )
        self.assertEqual(managed.pin("a" * 64).profile, "managed-core.model-only.v1")
        for invalid in (
            {**manifest, "profile": "unknown.v1"},
            {**self.manifest, "profile": "managed-core.model-only.v1"},
            {**manifest, "provider_id": "fixture.storage.invalid-name"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(CoreStorageUnavailable):
                StoragePackageManifest.from_bytes(json.dumps(invalid).encode())
        for fields in (
            [],
            [field, field],
            [{**field, "key": "runtime_secret_ref"}],
            [{**field, "limit": 1025}],
            [{**field, "default": "unbounded", "limit": 1}],
            [{**field, "label": "Server\npassword"}],
            [{**field, "script": "must-not-execute"}],
            [{**numeric, "default": True}],
            [{**numeric, "default": -1}],
            [{**numeric, "maximum": 2**31}],
            [{**field, "key": f"field_{n}"} for n in range(17)],
        ):
            with self.subTest(fields=fields), self.assertRaises(CoreStorageUnavailable):
                StoragePackageManifest.from_bytes(
                    json.dumps(
                        {**manifest, "setup": {"label": "Private adapter", "fields": fields}}
                    ).encode()
                )
        with self.assertRaises(CoreStorageUnavailable):
            StoragePackageManifest.from_bytes(
                json.dumps({**self.manifest, "setup": manifest["setup"]}).encode()
            )
        self.assertFalse(self.marker.exists())

    def test_adapter_guidance_is_bounded_inert_and_round_trips_through_http(self):
        from dataclasses import replace

        from branespace.plugin_api.infrastructure.setup_fields_v1 import StorageSetupField
        from branespace.surfaces.http.features.governance.storage_setup.schemas import (
            TextSetupField,
        )

        field = StorageSetupField(
            "owner",
            "Schema owner",
            "text",
            "",
            limit=30,
            help="Use the existing dedicated owner account.",
            section="accounts",
        )
        self.assertEqual(StorageSetupField.from_payload(field.to_payload()), field)
        self.assertEqual(TextSetupField.model_validate(field.to_payload()).help, field.help)
        for changes in ({"help": "x" * 1025}, {"help": "two\nlines"}, {"section": "script"}):
            with self.subTest(changes=changes), self.assertRaises(CoreStorageUnavailable):
                replace(field, **changes)
        from branespace.data_layer.mysql.database.destination import SETUP_FIELDS as mysql
        from branespace.data_layer.oracle.database.destination import SETUP_FIELDS as oracle
        from branespace.data_layer.postgresql.runtime.setup import SETUP_FIELDS as postgresql
        from branespace.data_layer.sqlserver.database.destination import SETUP_FIELDS as sqlserver

        for fields in (oracle, mysql, sqlserver, postgresql):
            for item in fields:
                with self.subTest(key=item.key):
                    self.assertTrue(item.help)
                    self.assertEqual(StorageSetupField.from_payload(item.to_payload()), item)
        oracle_help = {item.key: item.help for item in oracle}
        self.assertIn("TCPS", oracle_help["port"])
        self.assertIn("same uppercase name", oracle_help["namespace"])
        self.assertIn("checksum is calculated automatically", oracle_help["tls_ca_certificate"])
        self.assertNotIn("tls_root_sha256", oracle_help)

    def test_native_setup_selects_exact_package_and_protects_pending_artifact(self):
        from fastapi.testclient import TestClient

        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.runtime.storage_setup.authority import StorageSetupAuthority
        from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
        from branespace.app.server.application.storage_setup import create_storage_setup_app
        from branespace.bootstrap.storage.credential_intents import read_setup_custody
        from branespace.bootstrap.storage.packages import read_package_pin

        self.admit(self.inspect())
        origin, prefix = "http://127.0.0.1:39281", "/api/v1/storage-setup"
        authority = StorageSetupAuthority(self.home, origin, "127.0.0.1:39281")
        owner = StorageSetupOwner(self.home, generation_id=authority.generation_id)
        continued = []
        with TestClient(
            create_storage_setup_app(
                owner=owner, authority=authority, on_continue=lambda: continued.append(True)
            ),
            base_url=origin,
        ) as client:
            handoff = client.post(
                prefix + "/authority-handoff",
                headers={"Origin": origin},
                json={"handoff_code": authority.launch_url().split("=", 1)[1]},
            )
            self.assertEqual(handoff.status_code, 200)
            headers = {
                "Origin": origin,
                "Authorization": "Bearer " + handoff.json()["authority_token"],
            }

            def post(action, payload):
                reply = client.post(prefix + "/" + action, headers=headers, json=payload)
                self.assertEqual(reply.status_code, 200, reply.text)
                if action not in ("inspect", "continue"):
                    owner._thread.join(15)
                    self.assertFalse(owner._thread.is_alive())
                    return post("inspect", {})
                return reply.json()

            def choice():
                return next(
                    p
                    for p in post("inspect", {})["profiles"]
                    if p["provider_id"] == self.manifest["provider_id"]
                )

            self.assertFalse(choice()["available"])
            self.manifest["setup"] = {"label": "Private SQLite adapter", "fields": []}
            digest = self.inspect()
            self.admit(digest)
            selected = choice()
            self.assertTrue(selected["available"])
            self.assertFalse(self.marker.exists())
            payload = {
                "profile": selected["id"],
                "provider_id": selected["provider_id"],
                "artifact_digest": digest,
                "destination": None,
            }
            refused = post("prepare", {**payload, "artifact_digest": "0" * 64})
            self.assertEqual(refused["operation"]["error_code"], "target_unavailable")
            self.assertIsNone(read_setup_custody(self.home).active)
            self.assertFalse(self.marker.exists())
            prepared = post("prepare", payload)
            self.assertEqual(prepared["operation"]["state"], "completed", prepared)
            self.assertEqual(prepared["intent"]["provider_id"], selected["provider_id"])
            self.assertTrue(self.marker.exists())
            self.assertEqual(list((self.home / "data").iterdir()), [])
            self.assertEqual(read_bindings(self.home), (None, None))
            entry = self.package / "sqlite/runtime/provider.py"
            entry.write_text(entry.read_text() + "\n# replacement during prepared setup\n")
            self.admit(self.inspect(), expected=1)
            self.assertEqual(
                read_package_pin(self.home, selected["provider_id"]).artifact_digest, digest
            )
            intent = prepared["intent"]
            ready = post(
                "create",
                {
                    "intent_id": intent["intent_id"],
                    "expected_revision": intent["revision"],
                    "passwords": {},
                },
            )
            self.assertEqual(ready["state"], "personal_ready", ready)
            reopened = select_core_storage(self.home)
            self.assertEqual(reopened.binding.provider_id, selected["provider_id"])
            self.assertEqual(reopened.binding.artifact_digest, digest)
            with reopened.conversation_storage().session(readonly=True) as session:
                self.assertIsNotNone(session.local_identity.read())
            intent = ready["intent"]
            post(
                "continue",
                {"intent_id": intent["intent_id"], "expected_revision": intent["revision"]},
            )
            self.assertEqual(continued, [True])
            self.assertEqual(
                client.post(prefix + "/inspect", headers=headers, json={}).status_code, 401
            )
        staged = (
            self.home / "runtime_artifacts" / digest / "packaged_storage/sqlite/runtime/provider.py"
        )
        staged.chmod(0o600)
        staged.write_text(staged.read_text() + "\n# damaged admitted artifact\n")
        staged.chmod(0o400)
        self.marker.unlink()
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                """
import json, sys
from pathlib import Path
from uuid import uuid4
from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
print(json.dumps(StorageSetupOwner(Path(sys.argv[1]), generation_id=str(uuid4())).inspect()))
""",
                str(self.home),
            ],
            capture_output=True,
            text=True,
            timeout=40,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        damaged = json.loads(result.stdout)
        self.assertEqual(damaged["state"], "recovery_required")
        self.assertEqual(damaged["recovery"]["provider_id"], selected["provider_id"])
        self.assertEqual(damaged["intent"]["artifact_digest"], digest)
        self.assertFalse(
            next(p for p in damaged["profiles"] if p["provider_id"] == selected["provider_id"])[
                "available"
            ]
        )
        self.assertFalse(self.marker.exists())
