from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.bootstrap.adapters.secrets import windows_vault
from branespace.bootstrap.adapters.secrets.boot_credentials import (
    BootCredentialVault,
    default_boot_credential_vault,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.adapters.secrets.windows_vault import WindowsSecretVault
from branespace.bootstrap.storage.credential_claims import (
    BootCredentialClaim,
    BootCredentialOwnershipError,
    reference_for,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretBackendUnavailable,
    SecretNotFound,
)


def claim():
    intent, custody = str(uuid4()), str(uuid4())
    return BootCredentialClaim(
        intent, custody, "runtime", "a" * 64, reference_for(intent, custody, "runtime")
    )


class WindowsVaultContractTests(unittest.TestCase):
    def setUp(self):
        self.vault = WindowsSecretVault(directory=Path("unused"))
        self.owned = BootCredentialVault(self.vault)
        self.records = {}
        self.native = {}
        self.remove_attempts = 0

        test = self

        class Records:
            def read(self, name, maximum):
                return test.records.get(name)

            def publish(self, name, contents, maximum, *, replace):
                if not replace and name in test.records:
                    raise CoreStorageUnavailable("occupied")
                test.records[name] = contents

            def remove(self, name, maximum, *, expected):
                test.remove_attempts += 1
                if test.records.get(name) != expected:
                    raise CoreStorageUnavailable("changed")
                del test.records[name]

        self.files = Records()

        class Protection:
            def protect(self, plaintext, purpose):
                blob = uuid4().bytes
                test.native[blob] = (purpose, plaintext)
                return blob

            def unprotect(self, ciphertext, purpose):
                payload = test.native.get(ciphertext)
                if payload is None or payload[0] != purpose:
                    raise OSError("wrong protection purpose")
                return payload[1]

        for factory in ("private_directory", "locked_directory"):
            self.enterContext(
                patch.object(
                    windows_vault, factory, side_effect=lambda *a, **k: nullcontext(self.files)
                )
            )
        self.enterContext(patch.object(windows_vault, "WindowsDataProtection", Protection))

    def test_reference_case_and_namespace_are_distinct_and_mutations_are_explicit(self):
        upper, lower = SecretRef("os", "QA"), SecretRef("os", "qa")
        self.assertFalse(self.vault.has_secret(upper))
        with self.assertRaises(SecretNotFound):
            self.vault.update_secret(upper, SecretValue("unused"))
        self.vault.store_secret(upper, SecretValue("initial"))
        self.vault.store_secret(upper, SecretValue("new-value"))
        self.assertEqual(self.vault.read_secret(upper).reveal(), "new-value")
        self.assertFalse(self.vault.has_secret(lower))
        self.vault.update_secret(upper, SecretValue("rotated"))
        self.assertEqual(self.vault.read_secret(upper).reveal(), "rotated")
        self.vault.delete_secret(upper)
        with self.assertRaises(SecretNotFound):
            self.vault.delete_secret(upper)
        with self.assertRaises(SecretBackendUnavailable):
            self.vault.has_secret(SecretRef("env", "qa"))

    def test_foreign_ciphertext_and_foreign_claim_cannot_be_read_replaced_or_deleted(self):
        first, second = claim(), claim()
        self.owned.create_owned(first, SecretValue("synthetic-original"))
        with self.assertRaises(BootCredentialOwnershipError):
            self.owned.create_owned(first, SecretValue("replacement"))
        with self.assertRaises(BootCredentialOwnershipError):
            self.owned.delete_owned(replace(first, target_digest="b" * 64))
        with self.assertRaises(SecretBackendPreconditionUnavailable):
            self.vault.delete_secret(first.secret_ref)
        self.assertEqual(self.owned.read_owned(first).reveal(), "synthetic-original")
        self.owned.create_owned(second, SecretValue("different"))
        key1, key2 = self.records
        self.records[key2] = self.records[key1]
        with self.assertRaises(SecretBackendUnavailable):
            self.owned.read_owned(second)
        with self.assertRaises(SecretBackendUnavailable):
            self.owned.delete_owned(second)
        self.assertEqual(self.remove_attempts, 0)
        self.owned.delete_owned(first)
        self.assertIn(key2, self.records)

    def test_uncertain_publication_is_not_replayed_or_misclassified_as_precondition(self):
        ref = SecretRef("os", "unique")
        original = self.files.publish
        calls = []

        def lost_ack(*args, **kwargs):
            calls.append(None)
            original(*args, **kwargs)
            raise CoreStorageUnavailable("synthetic native diagnostic")

        with (
            patch.object(self.files, "publish", side_effect=lost_ack),
            self.assertRaises(SecretBackendUnavailable) as failure,
        ):
            self.vault.store_secret(ref, SecretValue("sensitive-example"))
        self.assertNotIsInstance(failure.exception, SecretBackendPreconditionUnavailable)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(failure.exception.__context__)
        self.assertEqual(self.vault.read_secret(ref).reveal(), "sensitive-example")

    def test_existing_record_inspection_fails_before_credential_mutation(self):
        ref = SecretRef("os", "test-inspection")
        self.vault.store_secret(ref, SecretValue("synthetic-original"))
        with patch.object(self.files, "read", side_effect=CoreStorageUnavailable("read failed")):
            with self.assertRaises(SecretBackendPreconditionUnavailable) as failure:
                self.vault.store_secret(ref, SecretValue("replacement"))
            self.assertIsNone(failure.exception.__context__)
            with self.assertRaises(SecretBackendPreconditionUnavailable):
                self.vault.delete_secret(ref)
        self.assertEqual(self.vault.read_secret(ref).reveal(), "synthetic-original")
        self.assertEqual(self.remove_attempts, 0)

    def test_unavailable_profile_is_a_sanitized_precondition_before_any_write(self):
        @contextmanager
        def unavailable(*args, **kwargs):
            raise OSError("private diagnostic")
            yield

        with (
            patch.object(windows_vault, "locked_directory", unavailable),
            self.assertRaises(SecretBackendPreconditionUnavailable) as failure,
        ):
            self.vault.store_secret(SecretRef("os", "first"), SecretValue("private value"))
        self.assertIsNone(failure.exception.__context__)
        self.assertFalse(self.records)


@unittest.skipUnless(sys.platform == "win32", "requires native Windows user custody")
class WindowsVaultNativeTests(unittest.TestCase):
    def test_default_routes_round_trip_rotation_owned_create_and_exact_cleanup(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(windows_vault, "local_app_data", return_value=directory))
        ref = SecretRef("os", "user-model." + uuid4().hex)
        owned = claim()
        initial, updated = (
            SecretValue("synthetic-first-" + uuid4().hex),
            SecretValue("Příliš-" + uuid4().hex),
        )
        self.assertFalse(default_secret_vault_registry().has_secret(ref))
        self.assertEqual(list(directory.iterdir()), [])
        default_secret_vault_registry().store_secret(ref, initial)
        default_secret_vault_registry().update_secret(ref, updated)
        self.assertEqual(
            default_secret_vault_registry().read_secret(ref).reveal(), updated.reveal()
        )
        default_boot_credential_vault().create_owned(owned, initial)
        with self.assertRaises(BootCredentialOwnershipError):
            default_boot_credential_vault().create_owned(owned, updated)
        with self.assertRaises(BootCredentialOwnershipError):
            default_boot_credential_vault().delete_owned(replace(owned, target_digest="c" * 64))
        self.assertEqual(
            default_boot_credential_vault().read_owned(owned).reveal(), initial.reveal()
        )
        files = list((directory / "BranespaceCredentialVault").glob("*.vault"))
        self.assertEqual(len(files), 2)
        for file in files:
            blob = file.read_bytes()
            for value in (initial, updated):
                self.assertNotIn(value.reveal().encode(), blob)
                self.assertNotIn(value.reveal().encode("utf-16-le"), blob)
        default_boot_credential_vault().delete_owned(owned)
        default_secret_vault_registry().delete_secret(ref)
        self.assertFalse(default_secret_vault_registry().has_secret(ref))
        self.assertEqual(list((directory / "BranespaceCredentialVault").glob("*.vault")), [])
