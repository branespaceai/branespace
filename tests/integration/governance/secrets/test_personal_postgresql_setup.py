"""Independent PostgreSQL setup through the native-authorized HTTP surface."""

import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.runtime.storage_setup.authority import StorageSetupAuthority
from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
from branespace.app.server.application.storage_setup import create_storage_setup_app
from branespace.bootstrap.adapters.secrets.boot_credentials import BootCredentialVault
from branespace.bootstrap.storage.credential_intents import read_setup_custody
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.files import read_bindings
from tests.integration.governance.secrets.test_storage_setup_operations import OwnedAPI
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import PostgreSQLTLSFixture

ORIGIN = "http://127.0.0.1:39281"
PREFIX = "/api/v1/storage-setup"
DESTINATION = {
    "host": "localhost",
    "port": 5432,
    "database": "synthetic",
    "namespace": "synthetic",
    "runtime_user": "runtime",
    "operator_user": "operator",
    "transport": "tls",
    "tls_ca_certificate": "",
}


class PersonalPostgreSQLSetupAdmissionTests(unittest.TestCase):
    def test_http_prepare_pins_personal_profile_and_postgresql_engine_without_effects(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            authority = StorageSetupAuthority(home, ORIGIN, "127.0.0.1:39281")
            owner = StorageSetupOwner(home, generation_id=authority.generation_id)
            with TestClient(
                create_storage_setup_app(owner=owner, authority=authority), base_url=ORIGIN
            ) as client:
                handoff = client.post(
                    PREFIX + "/authority-handoff",
                    headers={"Origin": ORIGIN},
                    json={"handoff_code": authority.launch_url().split("=", 1)[1]},
                )
                self.assertEqual(handoff.status_code, 200)
                headers = {
                    "Origin": ORIGIN,
                    "Authorization": "Bearer " + handoff.json()["authority_token"],
                }
                catalog = client.post(PREFIX + "/inspect", headers=headers, json={}).json()[
                    "profiles"
                ]
                local = next(item for item in catalog if item["is_default"])
                remote = next(
                    item
                    for item in catalog
                    if item["id"] == "personal-core.v1" and item["engine"] == "postgresql"
                )
                valid = {
                    "profile": remote["id"],
                    "provider_id": remote["provider_id"],
                    "artifact_digest": remote["artifact_digest"],
                    "destination": DESTINATION,
                }
                for payload in (
                    {
                        **valid,
                        "profile": "managed-core.model-only.v1",
                        "provider_id": local["provider_id"],
                    },
                    {
                        **valid,
                        "provider_id": local["provider_id"],
                        "artifact_digest": local["artifact_digest"],
                    },
                    {**valid, "destination": None},
                    {**valid, "provider_id": "unadmitted"},
                    {**valid, "artifact_digest": "0" * 64},
                ):
                    rejected = client.post(
                        PREFIX + "/prepare",
                        headers=headers,
                        json=payload,
                    )
                    self.assertEqual(rejected.status_code, 200)
                    owner._thread.join(10)
                    self.assertFalse(owner._thread.is_alive())
                    rejected_snapshot = client.post(
                        PREFIX + "/inspect", headers=headers, json={}
                    ).json()
                    self.assertEqual(rejected_snapshot["operation"]["state"], "unavailable")
                    self.assertEqual(read_setup_custody(home).intents, ())
                response = client.post(
                    PREFIX + "/prepare",
                    headers=headers,
                    json=valid,
                )
                self.assertEqual(response.status_code, 200, response.text)
                owner._thread.join(10)
                self.assertFalse(owner._thread.is_alive())
                snapshot = client.post(PREFIX + "/inspect", headers=headers, json={}).json()
                self.assertEqual(snapshot["operation"]["state"], "completed", snapshot)
                self.assertEqual(snapshot["intent"]["profile"], "personal-core.v1")
                self.assertEqual(snapshot["intent"]["engine"], "postgresql")
                self.assertEqual(
                    snapshot["intent"]["credentials"],
                    {"runtime": "unentered", "operator": "unentered"},
                )
                binding = read_setup_custody(home).active.binding
                self.assertEqual(binding.provider_id, "branespace.storage.postgresql.bundled")
                self.assertEqual(read_bindings(home), (None, None))
                self.assertEqual(list((home / "data").iterdir()), [])


# These workflows use real TLS PostgreSQL and the normal setup owner. The native
# vault boundary alone is replaceable so loss/absence can be tested deterministically.


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PersonalPostgreSQLSetupWorkflowTests(PostgreSQLTLSFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.home = self.home.resolve()
        self.api = OwnedAPI()
        self.vault = BootCredentialVault(self.api)
        self.continued = []
        self._open_setup()

    def _open_setup(self):
        self.authority = StorageSetupAuthority(self.home, ORIGIN, "127.0.0.1:39281")
        self.owner = StorageSetupOwner(
            self.home, generation_id=self.authority.generation_id, owned_vault=self.vault
        )
        self.client = self.enterContext(
            TestClient(
                create_storage_setup_app(
                    owner=self.owner,
                    authority=self.authority,
                    on_continue=lambda: self.continued.append(True),
                ),
                base_url=ORIGIN,
            )
        )
        reply = self.client.post(
            PREFIX + "/authority-handoff",
            headers={"Origin": ORIGIN},
            json={"handoff_code": self.authority.launch_url().split("=", 1)[1]},
        )
        self.assertEqual(reply.status_code, 200)
        self.headers = {
            "Origin": ORIGIN,
            "Authorization": "Bearer " + reply.json()["authority_token"],
        }

    def post(self, action, payload):
        reply = self.client.post(PREFIX + "/" + action, headers=self.headers, json=payload)
        self.assertEqual(reply.status_code, 200, reply.text)
        if action not in ("inspect", "continue"):
            self.owner._thread.join(20)
            self.assertFalse(self.owner._thread.is_alive())
            return self.post("inspect", {})
        return reply.json()

    def test_readonly_connection_test_authenticates_both_roles_and_rejects_bad_credentials_or_trust(
        self,
    ):
        from branespace.data_layer.postgresql.database.connection import open_connection

        catalog = self.post("inspect", {})["profiles"]
        profile = next(
            item
            for item in catalog
            if item["id"] == "personal-core.v1" and item["engine"] == "postgresql"
        )
        destination = {
            key: value for key, value in self.destination.items() if not key.endswith("_secret_ref")
        }
        destination["tls_ca_certificate"] = base64.b64encode(
            Path(destination.pop("tls_root_certificate")).read_bytes()
        ).decode("ascii")
        destination.pop("tls_root_sha256")
        destination["transport"] = "tls"
        passwords = {
            "runtime": self.env["BRANESPACE_BOOT_RUNTIME"],
            "operator": self.env["BRANESPACE_BOOT_OPERATOR"],
        }
        for coordinates, values, expected in (
            (destination, {**passwords, "runtime": "synthetic-wrong-password"}, "unavailable"),
            ({**destination, "tls_ca_certificate": ""}, passwords, "unavailable"),
            (destination, passwords, "completed"),
        ):
            test_id = str(uuid4())
            result = self.post(
                "test-connection",
                {
                    "profile": profile["id"],
                    "provider_id": profile["provider_id"],
                    "artifact_digest": profile["artifact_digest"],
                    "destination": coordinates,
                    "passwords": values,
                    "test_id": test_id,
                },
            )
            self.assertEqual(result["operation"]["state"], expected, result["operation"])
            self.assertEqual(result["operation"]["connection_test_id"], test_id)
            self.assertEqual(result["state"], "blank")
            self.assertEqual(read_setup_custody(self.home).intents, ())
            self.assertEqual(read_bindings(self.home), (None, None))
            self.assertEqual(self.api.creates, 0)
            with open_connection(
                self.operator, namespace_required=False, readonly=True
            ) as connection:
                self.assertIsNone(
                    connection.execute(
                        "SELECT 1 FROM pg_namespace WHERE nspname=%s", (self.namespace,)
                    ).fetchone()
                )

    @staticmethod
    def target(snapshot):
        intent = snapshot["intent"]
        return {"intent_id": intent["intent_id"], "expected_revision": intent["revision"]}

    def prepare(
        self,
        *,
        profile="personal-core.v1",
        provider_id="branespace.storage.postgresql.bundled",
        **changes,
    ):
        destination = {
            key: value for key, value in self.destination.items() if not key.endswith("_secret_ref")
        }
        destination["tls_ca_certificate"] = base64.b64encode(
            Path(destination.pop("tls_root_certificate")).read_bytes()
        ).decode("ascii")
        destination.pop("tls_root_sha256")
        destination["transport"] = "tls"
        destination.update(changes)
        choice = next(
            item
            for item in self.post("inspect", {})["profiles"]
            if item["id"] == profile and item["provider_id"] == provider_id
        )
        return self.post(
            "prepare",
            {
                "profile": profile,
                "provider_id": choice["provider_id"],
                "artifact_digest": choice["artifact_digest"],
                "destination": destination,
            },
        )

    def create(self, prepared):
        return self.post(
            "create",
            {
                **self.target(prepared),
                "passwords": {
                    "runtime": self.env["BRANESPACE_BOOT_RUNTIME"],
                    "operator": self.env["BRANESPACE_BOOT_OPERATOR"],
                },
            },
        )

    def selected(self):
        return select_core_storage(
            self.home, vault=BootCredentialResolver(self.home, None, owned=self.vault)
        )

    def test_packaged_adapter_probes_credentials_then_reopens_the_exact_target(self):
        import importlib.metadata
        import json

        from branespace.app.runtime.storage.package_manifest import storage_api_digest
        from branespace.app.runtime.storage.packages import (
            admit_storage_package,
            inspect_storage_package,
        )
        from branespace.data_layer.postgresql.runtime.setup import SETUP_FIELDS
        from branespace.plugin_api.infrastructure.core_storage_v1 import CORE_STORAGE_CONTRACT
        from tests.integration.substrate.runtime.test_core_storage_maintenance import (
            copy_storage_package,
        )

        source = self.root / "remote-package"
        package = copy_storage_package(source, "postgresql")
        marker = self.root / "provider-imported"
        entry = package / "postgresql/runtime/provider.py"
        entry.write_text(
            entry.read_text()
            + f"\nfrom pathlib import Path\nPath({str(marker)!r}).write_text('imported')\n"
        )
        provider_id = "fixture.setup.postgresql"
        manifest = {
            "schema": "branespace.core-storage-package.v1",
            "provider_id": provider_id,
            "engine": "postgresql",
            "profile": "personal-core.v1",
            "contract_id": CORE_STORAGE_CONTRACT,
            "api_digest": storage_api_digest(),
            "factory": "packaged_storage.postgresql.runtime.provider:compose_core_storage",
            "destination_kind": "coordinates",
            "destination": "config/core-storage.destination.json",
            "artifacts": sorted(
                str(p.relative_to(source)) for p in source.rglob("*") if p.is_file()
            ),
            "dependencies": {
                name: importlib.metadata.version(name) for name in ("psycopg", "psycopg-binary")
            },
            "setup": {
                "label": "Private PostgreSQL adapter",
                "fields": [field.to_payload() for field in SETUP_FIELDS],
            },
        }
        (source / "storage-provider.json").write_text(json.dumps(manifest) + "\n")
        _, digest = inspect_storage_package(source)
        admit_storage_package(self.home, source, digest)
        choice = next(
            p for p in self.post("inspect", {})["profiles"] if p["provider_id"] == provider_id
        )
        self.assertTrue(choice["available"])
        self.assertFalse(marker.exists())
        prepared = self.prepare(provider_id=provider_id)
        self.assertTrue(marker.exists())
        failed = self.post(
            "create",
            {
                **self.target(prepared),
                "passwords": {
                    "runtime": "synthetic-wrong-password",
                    "operator": self.env["BRANESPACE_BOOT_OPERATOR"],
                },
            },
        )
        self.assertEqual(failed["operation"]["error_code"], "target_unavailable", failed)
        self.assertEqual(read_bindings(self.home), (None, None))
        cleaned = self.post("cleanup", self.target(failed))
        self.assertIsNone(cleaned["intent"])
        ready = self.create(self.prepare(provider_id=provider_id))
        self.assertEqual(ready["state"], "personal_ready", ready)
        self.assertEqual(ready["intent"]["provider_id"], provider_id)
        before = self.selected().binding
        self.assertEqual(before.artifact_digest, digest)
        self.client.__exit__(None, None, None)
        self._open_setup()
        self.assertEqual(self.post("inspect", {})["state"], "personal_ready")
        self.assertEqual(self.selected().binding, before)
        self.post("continue", self.target(self.post("inspect", {})))
        self.assertEqual(self.continued, [True])

    def test_password_setup_restart_and_continue_preserve_personal_identity(self):
        ready = self.create(self.prepare())
        self.assertEqual(ready["state"], "personal_ready", ready)
        self.assertEqual(ready["recovery"]["engine"], "postgresql")
        self.assertEqual(self.api.creates, 2)
        selected = self.selected()
        with selected.conversation_storage().session(readonly=True) as session:
            principal = session.local_identity.read()
        self.assertIsNotNone(principal)
        self.assertEqual(selected.binding.profile, "personal-core.v1")
        for secret in (self.env["BRANESPACE_BOOT_RUNTIME"], self.env["BRANESPACE_BOOT_OPERATOR"]):
            self.assertNotIn(secret, str(ready))
            for path in (self.home / "config").iterdir():
                if path.is_file():
                    self.assertNotIn(secret.encode(), path.read_bytes())
        self.client.__exit__(None, None, None)
        # Startup uses only the runtime item, including when inspecting setup.
        intent = read_setup_custody(self.home).active
        operator = next(row for row in intent.credentials if row.claim.role == "operator")
        del self.api.items[operator.claim.secret_ref.name]
        self._open_setup()
        restarted = self.post("inspect", {})
        self.assertEqual(restarted["state"], "personal_ready", restarted)
        self.assertEqual(self.selected().binding, selected.binding)
        with self.selected().conversation_storage().session(readonly=True) as session:
            self.assertEqual(session.local_identity.read(), principal)
        receipt = self.post("continue", self.target(restarted))
        self.assertEqual(receipt["state"], "personal_handoff_requested")
        self.assertEqual(self.continued, [True])
        denied = self.client.post(PREFIX + "/inspect", headers=self.headers, json={})
        self.assertEqual(denied.status_code, 401)

    def test_lost_native_write_ack_requires_reconciliation_before_initialization(self):
        self.api.lose_write_ack = True
        failed = self.create(self.prepare())
        self.assertEqual(failed["operation"]["error_code"], "credential_outcome_unknown")
        self.assertEqual(read_bindings(self.home), (None, None))
        self.client.__exit__(None, None, None)
        self.api.lose_write_ack = False
        self._open_setup()
        settled = self.post("reconcile", self.target(self.post("inspect", {})))
        self.assertEqual(settled["intent"]["credentials"]["runtime"], "verified")
        ready = self.post(
            "create",
            {
                **self.target(settled),
                "passwords": {"operator": self.env["BRANESPACE_BOOT_OPERATOR"]},
            },
        )
        self.assertEqual(ready["state"], "personal_ready", ready)
        self.assertEqual(self.api.creates, 2)

    def test_lost_database_publication_keeps_credentials_and_reconciles_exact_target(self):
        from branespace.app.runtime.storage import selection

        original = selection.publish_binding

        def lose_ack(home, binding, *, current=False):
            result = original(home, binding, current=current)
            if current:
                raise OSError("synthetic lost publication acknowledgement")
            return result

        with patch.object(selection, "publish_binding", side_effect=lose_ack):
            failed = self.create(self.prepare())
        self.assertEqual(failed["operation"]["error_code"], "storage_outcome_unknown")
        before = read_bindings(self.home)[1]
        refused = self.post("cleanup", self.target(failed))
        self.assertEqual(refused["operation"]["error_code"], "setup_conflict")
        self.assertEqual(len(self.api.items), 2)
        self.client.__exit__(None, None, None)
        self._open_setup()
        ready = self.post("reconcile", self.target(self.post("inspect", {})))
        self.assertEqual(ready["state"], "personal_ready", ready)
        self.assertEqual(self.selected().binding, before)
        self.assertEqual(self.api.creates, 2)

    def test_invalid_tls_cannot_enter_database_and_allows_exact_unused_credential_cleanup(self):
        failed = self.create(self.prepare(tls_ca_certificate=""))
        self.assertEqual(failed["operation"]["error_code"], "target_unavailable", failed)
        self.assertEqual(failed["intent"]["state"], "credentials_verified")
        self.assertEqual(read_bindings(self.home), (None, None))
        cleaned = self.post("cleanup", self.target(failed))
        self.assertEqual(cleaned["operation"]["state"], "completed", cleaned)
        self.assertEqual(self.api.items, {})
        self.assertIsNone(cleaned["intent"])

    def test_personal_maintenance_retains_owned_credentials_and_exact_continue_target(self):
        from dataclasses import replace

        from branespace.app.runtime.storage.selection import admitted_provider

        ready = self.create(self.prepare())
        original = self.selected()
        with original.conversation_storage().session(readonly=True) as session:
            principal = session.local_identity.read()
        before = ready["recovery"]["binding_digest"]
        descriptor = replace(admitted_provider(engine="postgresql"), artifact_digest="b" * 64)
        with patch(
            "branespace.app.runtime.storage.selection.admitted_provider", return_value=descriptor
        ):
            unavailable = self.post("inspect", {})
            self.assertEqual(unavailable["state"], "recovery_required")
            self.assertEqual(unavailable["recovery"]["engine"], "postgresql")
            updated = self.post("maintain", {"expected_binding_digest": before})
            self.assertEqual(updated["state"], "personal_ready", updated)
            self.assertNotEqual(updated["recovery"]["binding_digest"], before)
            selected = self.selected()
            self.assertEqual(selected.binding.identity, original.binding.identity)
            with selected.conversation_storage().session(readonly=True) as session:
                self.assertEqual(session.local_identity.read(), principal)
            rejected = self.client.post(
                PREFIX + "/continue",
                headers=self.headers,
                json={"expected_binding_digest": before},
            )
            self.assertEqual(rejected.status_code, 503)
            self.post(
                "continue", {"expected_binding_digest": updated["recovery"]["binding_digest"]}
            )
        self.assertEqual(self.api.creates, 2)

    def test_initializer_rejects_changed_destination_before_any_binding_or_database_write(self):
        from branespace.app.runtime.storage.selection import (
            initialize_selected_core_under_maintenance,
        )
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.prepare()
        intent = read_setup_custody(self.home).active
        with (
            personal_storage_maintenance(self.home) as custody,
            self.assertRaises(CoreStorageUnavailable),
        ):
            initialize_selected_core_under_maintenance(
                self.home,
                custody=custody,
                expected_binding=intent.binding,
                destination=intent.destination + b" ",
                vault=BootCredentialResolver(self.home, None, owned=self.vault),
            )
        self.assertEqual(read_bindings(self.home), (None, None))
        self.assertFalse((self.home / "config/core-storage.destination.json").exists())
        self.assertEqual(self.api.creates, 0)

    def test_another_homes_credential_resolver_cannot_open_the_selected_database(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.create(self.prepare())
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(
                self.home,
                vault=BootCredentialResolver(self.root / "other-home", None, owned=self.vault),
            )

    def test_managed_setup_remains_a_separate_service_without_personal_continue(self):
        from branespace.app.runtime.storage.managed import select_managed_core_storage

        ready = self.create(self.prepare(profile="managed-core.model-only.v1"))
        self.assertEqual(ready["state"], "managed_storage_ready", ready)
        self.assertEqual(ready["intent"]["engine"], "postgresql")
        selected = select_managed_core_storage(
            self.home, vault=BootCredentialResolver(self.home, None, owned=self.vault)
        )
        self.assertEqual(selected.binding.profile, "managed-core.model-only.v1")
        rejected = self.client.post(
            PREFIX + "/continue", headers=self.headers, json=self.target(ready)
        )
        self.assertEqual(rejected.status_code, 503)
        self.assertEqual(self.continued, [])
