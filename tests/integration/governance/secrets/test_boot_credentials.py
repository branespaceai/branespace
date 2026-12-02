"""Owned pre-Core envelopes and exact native-item custody."""

import ctypes
import json
import os
import sys
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.bootstrap.adapters.secrets.boot_credentials import (
    BootCredentialVault,
    default_boot_credential_vault,
)
from branespace.bootstrap.adapters.secrets.macos_keychain import MacOSSecurityAPI
from branespace.bootstrap.storage.credential_claims import (
    BootCredentialClaim,
    BootCredentialOwnershipError,
    decode_owned_credential,
    encode_owned_credential,
    reference_for,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretBackendUnavailable,
    SecretNotFound,
)


def claim():
    intent, custody = str(uuid4()), str(uuid4())
    return BootCredentialClaim(
        intent,
        custody,
        "runtime",
        "a" * 64,
        reference_for(intent, custody, "runtime"),
    )


class BootCredentialClaimTests(unittest.TestCase):
    def test_roundtrip_closed_claim_and_redacted_envelope(self):
        expected = claim()
        self.assertEqual(BootCredentialClaim.from_payload(expected.to_payload()), expected)
        value = SecretValue("synthetic-value\x00žluťoučký")
        envelope = encode_owned_credential(expected, value)
        self.assertEqual(decode_owned_credential(expected, envelope).reveal(), value.reveal())
        self.assertNotIn(value.reveal(), str(envelope))
        self.assertNotIn(value.reveal(), repr(envelope))
        self.assertNotIn("password", json.dumps(expected.to_payload()))

    def test_generated_reference_and_every_ownership_field_are_exact(self):
        expected = claim()
        for field, value in (
            ("intent_id", str(uuid4())),
            ("custody_id", str(uuid4())),
            ("role", "operator"),
            ("secret_ref", SecretRef("env", "FIXTURE")),
            ("target_digest", "A" * 64),
        ):
            with self.subTest(field=field), self.assertRaises(BootCredentialOwnershipError):
                replace(expected, **{field: value})
        envelope = encode_owned_credential(expected, SecretValue("synthetic-owned"))
        with self.assertRaises(BootCredentialOwnershipError):
            decode_owned_credential(replace(expected, target_digest="b" * 64), envelope)

    def test_malformed_closed_envelopes_reject_without_secret_exception_graph(self):
        expected = claim()
        valid = json.loads(
            encode_owned_credential(expected, SecretValue("synthetic-owned")).reveal()
        )
        variants = [
            "synthetic-foreign",
            '{"password":"synthetic-owned',
            json.dumps({**valid, "version": True}),
            json.dumps({**valid, "extra": 1}),
            json.dumps({**valid, "password": 5}),
            json.dumps({**valid, "claim": {**valid["claim"], "extra": 1}}),
            '{"version":1,"version":1,"claim":{},"password":"synthetic-owned"}',
        ]
        for raw in variants:
            with (
                self.subTest(raw=raw[:12]),
                self.assertRaises(BootCredentialOwnershipError) as caught,
            ):
                decode_owned_credential(expected, SecretValue(raw))
            self.assertIsNone(caught.exception.__context__)
            self.assertIsNone(caught.exception.__cause__)
            self.assertNotIn("synthetic", str(caught.exception))

    def test_factory_rejects_unsupported_platform_without_fallback(self):
        with (
            patch("sys.platform", "freebsd"),
            self.assertRaises(SecretBackendPreconditionUnavailable),
        ):
            default_boot_credential_vault()


class _FakeOwnedAPI:
    def __init__(self):
        self.items = {}
        self.creates = 0
        self.lose_ack = False

    def create_only(self, service, account, value):
        if account in self.items:
            raise BootCredentialOwnershipError("boot credential ownership is unavailable")
        self.creates += 1
        self.items[account] = value
        if self.lose_ack:
            raise SecretBackendUnavailable("secret backend is unavailable: os")

    def read_checked(self, service, account, validate):
        if account not in self.items:
            raise SecretNotFound("secret ref is not configured")
        return validate(self.items[account])

    def delete_checked(self, service, account, validate):
        self.read_checked(service, account, validate)
        del self.items[account]


class BootCredentialVaultTests(unittest.TestCase):
    def test_lost_write_ack_is_reconciled_by_read_without_repeated_creation(self):
        api, expected = _FakeOwnedAPI(), claim()
        vault = BootCredentialVault(api)
        api.lose_ack = True
        with self.assertRaises(SecretBackendUnavailable):
            vault.create_owned(expected, SecretValue("synthetic-owned"))
        self.assertEqual(vault.read_owned(expected).reveal(), "synthetic-owned")
        self.assertEqual(api.creates, 1)
        vault.delete_owned(expected)
        with self.assertRaises(SecretNotFound):
            vault.read_owned(expected)

    def test_foreign_or_replaced_envelope_is_never_adopted_or_deleted(self):
        api, expected = _FakeOwnedAPI(), claim()
        vault = BootCredentialVault(api)
        api.items[expected.secret_ref.name] = "synthetic-foreign"
        for operation in (
            lambda: vault.create_owned(expected, SecretValue("synthetic-owned")),
            lambda: vault.read_owned(expected),
            lambda: vault.delete_owned(expected),
        ):
            with self.assertRaises(BootCredentialOwnershipError):
                operation()
        self.assertEqual(api.items[expected.secret_ref.name], "synthetic-foreign")
        self.assertEqual(api.creates, 0)


class MacOSOwnedHandleTests(unittest.TestCase):
    def test_invalid_native_create_text_has_no_secret_exception_context(self):
        api = MacOSSecurityAPI.__new__(MacOSSecurityAPI)
        with self.assertRaises(SecretBackendPreconditionUnavailable) as failure:
            api.create_only("service", "account", "synthetic-\ud800")
        self.assertIsNone(failure.exception.__context__)

    def test_validation_and_deletion_retain_same_handle_when_name_is_replaced(self):
        api = MacOSSecurityAPI.__new__(MacOSSecurityAPI)
        original, replacement = ctypes.c_void_p(10), ctypes.c_void_p(20)
        current = [original]
        deleted = []

        class Security:
            def SecKeychainItemDelete(self, item):
                deleted.append(item.value)
                return 0

        api._security = Security()

        @contextmanager
        def item(*args, **kwargs):
            held = current[0]
            yield held
            self.assertEqual(deleted, [10])

        def validate(value):
            self.assertEqual(value, "synthetic-owned")
            current[0] = replacement
            return value

        api._owned_item = item
        api._read_owned_item = lambda held: "synthetic-owned" if held is original else "foreign"
        api.delete_checked("service", "account", validate)
        self.assertIs(current[0], replacement)
        self.assertEqual(deleted, [10])

    def test_rejected_validation_never_enters_native_delete(self):
        api = MacOSSecurityAPI.__new__(MacOSSecurityAPI)

        @contextmanager
        def item(*args, **kwargs):
            yield ctypes.c_void_p(10)

        def reject(value):
            raise BootCredentialOwnershipError("boot credential ownership is unavailable")

        api._owned_item = item
        api._read_owned_item = lambda held: "synthetic-foreign"
        api._security = None  # Entering deletion would raise the wrong exception.
        with self.assertRaises(BootCredentialOwnershipError):
            api.delete_checked("service", "account", reject)


@unittest.skipUnless(
    sys.platform == "darwin" and os.environ.get("BRANESPACE_TEST_BOOT_KEYCHAIN") == "1",
    "requires explicitly enabled synthetic macOS Keychain rehearsal",
)
class MacOSBootCredentialNativeTests(unittest.TestCase):
    def test_owned_create_read_duplicate_foreign_claim_and_exact_cleanup(self):
        expected = claim()
        vault = default_boot_credential_vault()
        value = SecretValue("synthetic-only-" + uuid4().hex + "\x00žluťoučký")
        vault.create_owned(expected, value)
        try:
            self.assertEqual(vault.read_owned(expected).reveal(), value.reveal())
            with self.assertRaises(BootCredentialOwnershipError):
                vault.create_owned(expected, SecretValue("synthetic-replacement"))
            with self.assertRaises(BootCredentialOwnershipError):
                vault.delete_owned(replace(expected, target_digest="b" * 64))
            self.assertEqual(vault.read_owned(expected).reveal(), value.reveal())
        finally:
            vault.delete_owned(expected)
        with self.assertRaises(SecretNotFound):
            vault.read_owned(expected)


if __name__ == "__main__":
    unittest.main()
