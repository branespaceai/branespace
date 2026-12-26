from __future__ import annotations

import ctypes
import os
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from branespace.bootstrap.adapters.secrets import linux_secret_service as native
from branespace.bootstrap.storage.credential_claims import BootCredentialOwnershipError
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretBackendUnavailable,
    SecretNotFound,
)
from tests.integration.governance.secrets import test_linux_secret_service as linux_fixture


class BootLinuxCredentialTests(unittest.TestCase):
    """Exercise native call ordering portably; this is not a Linux service proof."""

    def setUp(self) -> None:
        self.api = object.__new__(native.LibsecretAPI)
        self.api._ready = True
        self.api._secret = Mock()
        self.api._glib = Mock()
        self.api._object = Mock()
        self.api._gio = Mock()
        self.api._open_existing_service = Mock(return_value=9)
        self.cancelled = False
        self.api._gio.g_cancellable_new.return_value = 11
        self.api._gio.g_cancellable_is_cancelled.side_effect = lambda _: self.cancelled
        self.api._secret.secret_collection_for_alias_sync.return_value = 51
        self.api._secret.secret_collection_get_locked.return_value = False
        self.api._secret.secret_item_get_locked.return_value = False
        self.api._secret.secret_item_get_attributes.return_value = 8
        self.api._secret.secret_item_load_secret_sync.return_value = True
        self.api._secret.secret_item_get_secret.return_value = 71
        self.api._secret.secret_value_new.return_value = 72
        self.api._secret.secret_item_create_sync.return_value = 41
        self.api._secret.secret_item_delete_sync.return_value = True
        self.api._glib.g_hash_table_size.return_value = 3
        self.attributes = {
            key: ctypes.create_string_buffer(value)
            for key, value in (
                (b"service", b"synthetic-service"),
                (b"account", b"synthetic-account"),
                (b"xdg:schema", native._SCHEMA_NAME),
            )
        }
        self.api._glib.g_hash_table_lookup.side_effect = lambda table, key: ctypes.addressof(
            self.attributes[key]
        )
        self.raw = ctypes.create_string_buffer("synthetic-owned-ž\x00tail".encode())
        self.api._secret.secret_value_get.side_effect = self._value

        @contextmanager
        def attributes(service, account):
            self.assertEqual((service, account), ("synthetic-service", "synthetic-account"))
            yield 7

        self.api._attributes = attributes
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {"DBUS_SESSION_BUS_ADDRESS": "synthetic-unused-bus"}).start()
        self._matches(1)

    def _value(self, value, length):
        self.assertEqual(value, 71)
        ctypes.cast(length, ctypes.POINTER(ctypes.c_size_t))[0] = len(self.raw) - 1
        return ctypes.addressof(self.raw)

    def _matches(self, count):
        self.nodes = []
        pointer = None
        for index in range(count):
            node = native._GList(41 + index, pointer, None)
            self.nodes.append(node)
            pointer = ctypes.addressof(node)
        self.api._secret.secret_service_search_sync.return_value = pointer

    def _call(self, method, *args):
        return getattr(self.api, method)("synthetic-service", "synthetic-account", *args)

    def _validate(self, value):
        self.assertEqual(value, "synthetic-owned-ž\x00tail")
        self.api._glib.g_list_free_full.assert_not_called()
        return "synthetic-password"

    def test_create_uses_no_replacement_and_one_native_attempt(self) -> None:
        self._matches(0)
        self._call("create_only", "synthetic-new")
        call = self.api._secret.secret_item_create_sync.call_args.args
        self.assertEqual(call[:3], (51, None, 7))
        self.assertEqual(call[5], 0)
        self.assertEqual(self.api._secret.secret_item_create_sync.call_count, 1)
        self.api._secret.secret_item_set_secret_sync.assert_not_called()

    def test_existing_item_even_if_locked_is_an_ownership_refusal(self) -> None:
        self.api._secret.secret_item_get_locked.return_value = True
        with self.assertRaisesRegex(BootCredentialOwnershipError, "ownership"):
            self._call("create_only", "synthetic-new")
        self.api._secret.secret_item_create_sync.assert_not_called()
        self.api._secret.secret_item_get_locked.assert_not_called()

    def test_invalid_utf8_or_size_fails_before_native_session(self) -> None:
        for value in ("", "\ud800", "x" * (native._MAX_SECRET_BYTES + 1)):
            with (
                self.subTest(size=len(value)),
                self.assertRaises(SecretBackendPreconditionUnavailable) as failure,
            ):
                self._call("create_only", value)
            self.assertIsNone(failure.exception.__context__)
        self.api._gio.g_cancellable_new.assert_not_called()

    def test_malformed_native_bytes_never_escape_through_exception_context(self) -> None:
        self.raw = ctypes.create_string_buffer(b"synthetic-private-\xff")
        with self.assertRaises(SecretBackendUnavailable) as failure:
            self._call("read_checked", self._validate)
        error = failure.exception
        while error is not None:
            self.assertNotIsInstance(error, UnicodeError)
            self.assertNotIn("synthetic-private", repr(error.args))
            error = error.__context__
        self.api._secret.secret_item_delete_sync.assert_not_called()

    def test_checked_read_keeps_item_during_validation(self) -> None:
        self.assertEqual(self._call("read_checked", self._validate), "synthetic-password")
        self.api._secret.secret_item_load_secret_sync.assert_called_once()
        self.assertEqual(self.api._secret.secret_service_search_sync.call_count, 1)
        self.api._glib.g_list_free_full.assert_called_once()

    def test_checked_delete_uses_the_validated_handle_without_another_search(self) -> None:
        def replaced_name(value):
            result = self._validate(value)
            self.api._secret.secret_service_search_sync.return_value = None
            return result

        self._call("delete_checked", replaced_name)
        self.assertEqual(self.api._secret.secret_item_delete_sync.call_args.args[0], 41)
        self.assertEqual(self.api._secret.secret_service_search_sync.call_count, 1)
        self.api._glib.g_list_free_full.assert_called_once()

    def test_rejected_envelope_is_not_deleted(self) -> None:
        def reject(value):
            raise BootCredentialOwnershipError("boot credential ownership is unconfirmed")

        with self.assertRaises(BootCredentialOwnershipError):
            self._call("delete_checked", reject)
        self.api._secret.secret_item_delete_sync.assert_not_called()
        self.api._glib.g_list_free_full.assert_called_once()

    def test_ambiguous_or_foreign_attributes_fail_owned_operations(self) -> None:
        for mismatch in ("duplicates", "extra_attribute", "different_attribute"):
            self._matches(2 if mismatch == "duplicates" else 1)
            self.api._glib.g_hash_table_size.return_value = (
                4 if mismatch == "extra_attribute" else 3
            )
            foreign = ctypes.create_string_buffer(b"synthetic-foreign")
            self.api._glib.g_hash_table_lookup.side_effect = (
                lambda table, key, foreign=foreign, mismatch=mismatch: (
                    ctypes.addressof(foreign)
                    if mismatch == "different_attribute" and table == 8
                    else ctypes.addressof(self.attributes[key])
                )
            )
            for method, value in (
                ("create_only", "synthetic-new"),
                ("read_checked", self._validate),
                ("delete_checked", self._validate),
            ):
                with (
                    self.subTest(mismatch=mismatch, method=method),
                    self.assertRaises(BootCredentialOwnershipError),
                ):
                    self._call(method, value)
        self.api._secret.secret_item_load_secret_sync.assert_not_called()
        self.api._secret.secret_item_create_sync.assert_not_called()
        self.api._secret.secret_item_delete_sync.assert_not_called()

    def test_missing_and_locked_reads_do_not_validate_or_delete(self) -> None:
        validate = Mock()
        self._matches(0)
        with self.assertRaises(SecretNotFound):
            self._call("delete_checked", validate)
        self._matches(1)
        self.api._secret.secret_item_get_locked.return_value = True
        with self.assertRaises(SecretBackendPreconditionUnavailable):
            self._call("delete_checked", validate)
        validate.assert_not_called()
        self.api._secret.secret_item_delete_sync.assert_not_called()

    def test_cancelled_create_acknowledgement_remains_uncertain_and_is_not_retried(self) -> None:
        self._matches(0)

        def completed_then_cancelled(*args):
            self.cancelled = True
            return 41

        self.api._secret.secret_item_create_sync.side_effect = completed_then_cancelled
        with self.assertRaises(SecretBackendUnavailable) as failure:
            self._call("create_only", "synthetic-new")
        self.assertNotIsInstance(failure.exception, SecretBackendPreconditionUnavailable)
        self.assertEqual(self.api._secret.secret_item_create_sync.call_count, 1)

    def test_failed_delete_acknowledgement_remains_uncertain_and_is_not_retried(self) -> None:
        self.api._secret.secret_item_delete_sync.return_value = False
        with self.assertRaises(SecretBackendUnavailable) as failure:
            self._call("delete_checked", self._validate)
        self.assertNotIsInstance(failure.exception, SecretBackendPreconditionUnavailable)
        self.assertEqual(self.api._secret.secret_item_delete_sync.call_count, 1)


class BootLinuxCredentialNativeTests(linux_fixture.LinuxSecretServiceFixture, unittest.TestCase):
    """Own only synthetic records on the inherited opt-in isolated Linux bus."""

    def test_boot_owned_roundtrip_rejects_replacement_and_wrong_envelope(self) -> None:
        api = native.LibsecretAPI()
        service, account = native.LinuxSecretServiceVault.SERVICE_NAME, self.ref.name
        api.create_only(service, account, "synthetic-owned")

        def valid(value):
            if value != "synthetic-owned":
                raise BootCredentialOwnershipError("boot credential ownership is unconfirmed")
            return "synthetic-password"

        def wrong(value):
            raise BootCredentialOwnershipError("boot credential ownership is unconfirmed")

        self.assertEqual(api.read_checked(service, account, valid), "synthetic-password")
        with self.assertRaises(BootCredentialOwnershipError):
            api.create_only(service, account, "synthetic-replacement")
        with self.assertRaises(BootCredentialOwnershipError):
            api.delete_checked(service, account, wrong)
        self.assertEqual(api.read(service, account), "synthetic-owned")
        api.delete_checked(service, account, valid)
        self.assertFalse(api.has(service, account))

    def test_boot_nonreplacing_creation_duplicates_fail_owned_readback(self) -> None:
        api = native.LibsecretAPI()
        service, account = native.LinuxSecretServiceVault.SERVICE_NAME, self.ref.name
        api.create_only(service, account, "synthetic-first")

        @contextmanager
        def absent_after_concurrent_writer(*args, **kwargs):
            yield None

        with patch.object(api, "_item", absent_after_concurrent_writer):
            api.create_only(service, account, "synthetic-second")
        for action in (
            lambda: api.create_only(service, account, "synthetic-third"),
            lambda: api.read_checked(service, account, str),
            lambda: api.delete_checked(service, account, str),
        ):
            with self.subTest(action=action), self.assertRaises(BootCredentialOwnershipError):
                action()

    def test_boot_replaced_name_survives_exact_item_deletion(self) -> None:
        api = native.LibsecretAPI()
        other = native.LibsecretAPI()
        service, account = native.LinuxSecretServiceVault.SERVICE_NAME, self.ref.name
        api.create_only(service, account, "synthetic-original")

        def replace_after_validation(value):
            self.assertEqual(value, "synthetic-original")
            other.delete(service, account)
            other.create_only(service, account, "synthetic-replacement")
            return value

        try:
            api.delete_checked(service, account, replace_after_validation)
        except SecretBackendUnavailable as failure:
            self.assertNotIsInstance(failure, SecretBackendPreconditionUnavailable)
        self.assertEqual(other.read(service, account), "synthetic-replacement")
        other.delete(service, account)

    def test_boot_created_then_cancelled_retains_the_one_created_item(self) -> None:
        api = native.LibsecretAPI()
        service, account = native.LinuxSecretServiceVault.SERVICE_NAME, self.ref.name
        original = api._secret.secret_item_create_sync
        calls = []

        def completed_then_cancelled(*args):
            calls.append(1)
            result = original(*args)
            api._gio.g_cancellable_cancel(args[-2])
            return result

        with (
            patch.object(api._secret, "secret_item_create_sync", completed_then_cancelled),
            self.assertRaises(SecretBackendUnavailable) as failure,
        ):
            api.create_only(service, account, "synthetic-retained")
        self.assertNotIsInstance(failure.exception, SecretBackendPreconditionUnavailable)
        self.assertEqual(calls, [1])
        self.assertEqual(api.read_checked(service, account, str), "synthetic-retained")
        api.delete_checked(service, account, str)
