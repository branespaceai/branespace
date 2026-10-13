"""Native adapter setup through the public HTTP contract and owned vault envelopes."""

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.managed import select_managed_core_storage
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.runtime.storage_setup.authority import StorageSetupAuthority
from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
from branespace.app.server.application.storage_setup import create_storage_setup_app
from branespace.bootstrap.adapters.secrets.boot_credentials import BootCredentialVault
from branespace.bootstrap.storage.credential_intents import read_setup_custody
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.files import read_bindings
from tests.integration.governance.secrets.test_storage_setup_operations import OwnedAPI

ORIGIN = "http://127.0.0.1:39281"
PREFIX = "/api/v1/storage-setup/"


class NativeSetupContract:
    """Only the OS vault API is replaced; setup and database interfaces are real."""

    def _open_setup(self):
        authority = StorageSetupAuthority(self.home, ORIGIN, "127.0.0.1:39281")
        self.owner = StorageSetupOwner(
            self.home, generation_id=authority.generation_id, owned_vault=self.vault
        )
        self.addCleanup(self.owner.close)
        self.client = self.enterContext(
            TestClient(
                create_storage_setup_app(owner=self.owner, authority=authority), base_url=ORIGIN
            )
        )
        handoff = self.client.post(
            PREFIX + "authority-handoff",
            headers={"Origin": ORIGIN},
            json={"handoff_code": authority.launch_url().split("=", 1)[1]},
        )
        self.assertEqual(handoff.status_code, 200)
        self.headers = {
            "Origin": ORIGIN,
            "Authorization": "Bearer " + handoff.json()["authority_token"],
        }

    def _post(self, action, payload):
        response = self.client.post(PREFIX + action, headers=self.headers, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        if action != "inspect":
            self.owner._thread.join(60)
            self.assertFalse(self.owner._thread.is_alive(), "setup did not finish within its bound")
            return self._post("inspect", {})
        return response.json()

    def _prepare(self, profile, destination):
        observed = self._post("inspect", {})
        self.assertEqual([p["engine"] for p in observed["profiles"] if p["is_default"]], ["sqlite"])
        choice = next(
            p for p in observed["profiles"] if p["engine"] == self.engine and p["id"] == profile
        )
        prepared = self._post(
            "prepare",
            {
                "profile": profile,
                "provider_id": choice["provider_id"],
                "artifact_digest": choice["artifact_digest"],
                "destination": destination,
            },
        )
        self.assertEqual(prepared["operation"]["state"], "completed", prepared)
        self.assertEqual(read_bindings(self.home), (None, None))
        return prepared

    @staticmethod
    def _target(snapshot):
        return {
            "intent_id": snapshot["intent"]["intent_id"],
            "expected_revision": snapshot["intent"]["revision"],
        }

    def _workflow(self, profile):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "home"
        self.api = OwnedAPI()
        self.vault = BootCredentialVault(self.api)
        self._open_setup()
        destination = self.destination()
        prepared = self._prepare(profile, destination)
        ready = self._post(
            "create",
            {
                **self._target(prepared),
                "passwords": {
                    "runtime": self.native.runtime.password(),
                    "operator": self.native.owner.password(),
                },
            },
        )
        managed = profile == "managed-core.model-only.v1"
        state = "managed_storage_ready" if managed else "personal_ready"
        self.assertEqual(ready["state"], state, ready)
        self.assertEqual(ready["operation"]["state"], "completed", ready)
        self.assertEqual(len(self.api.items), 2)
        intent = read_setup_custody(self.home).active
        self.assertEqual(intent.binding.provider_id, ready["intent"]["provider_id"])
        for path in self.home.rglob("*"):
            if path.is_file():
                for native in (self.native.runtime, self.native.owner):
                    self.assertFalse(
                        native.password().encode() in path.read_bytes(),
                        "credential unexpectedly persisted in " + str(path),
                    )
        # Ordinary restart must need only the runtime item; migration authority
        # remains distinct and is not needed to disclose existing data.
        self.owner.close()
        self.client.__exit__(None, None, None)
        operator = next(c.claim for c in intent.credentials if c.claim.role == "operator")
        self.vault.delete_owned(operator)
        resolver = BootCredentialResolver(self.home, None, owned=self.vault)
        selector = select_managed_core_storage if managed else select_core_storage
        selected = selector(self.home, vault=resolver)
        storage = selected.runtime_storage() if managed else selected.conversation_storage()
        with storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.history.current().identity, intent.binding.identity)
            if not managed:
                self.assertIsNotNone(session.local_identity.read())
        self._open_setup()
        self.assertEqual(self._post("inspect", {})["state"], state)

    def test_personal_password_setup_and_runtime_only_restart(self):
        self._workflow("personal-core.v1")

    def test_managed_password_setup_and_runtime_only_restart(self):
        self._workflow("managed-core.model-only.v1")

    def test_invalid_tls_is_rejected_before_initialization_and_unused_credentials_can_be_removed(
        self,
    ):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "home"
        self.api = OwnedAPI()
        self.vault = BootCredentialVault(self.api)
        self._open_setup()
        prepared = self._prepare("personal-core.v1", self.invalid_tls_destination())
        failed = self._post(
            "create",
            {
                **self._target(prepared),
                "passwords": {
                    "runtime": self.native.runtime.password(),
                    "operator": self.native.owner.password(),
                },
            },
        )
        self.assertEqual(failed["operation"]["error_code"], "target_unavailable", failed)
        self.assertEqual(read_bindings(self.home), (None, None))
        cleaned = self._post("cleanup", self._target(failed))
        self.assertEqual(cleaned["operation"]["state"], "completed", cleaned)
        self.assertIsNone(cleaned["intent"])
        self.assertEqual(self.api.items, {})
