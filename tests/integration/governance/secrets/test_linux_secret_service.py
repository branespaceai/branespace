from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.bootstrap.adapters.secrets import linux_secret_service as native
from branespace.bootstrap.adapters.secrets.linux_secret_service import (
    LibsecretAPI,
    LinuxSecretServiceVault,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretBackendUnavailable,
    SecretNotFound,
)


@unittest.skipUnless(
    sys.platform.startswith("linux")
    and os.environ.get("BRANESPACE_TEST_LINUX_SECRET_SERVICE") == "1",
    "requires the explicit isolated Linux native rehearsal",
)
class LinuxSecretServiceFixture:
    @classmethod
    def setUpClass(cls) -> None:
        # This opt-in suite only owns a fresh service on the disposable runner's bus.
        if (
            not Path("/.dockerenv").exists()
            or os.getuid() != 65534
            or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        ):
            raise RuntimeError("requires the isolated native rehearsal container")
        api = LibsecretAPI()
        if not api._ready:
            raise RuntimeError("native libsecret dependencies are unavailable")
        try:
            with api._operation():
                raise RuntimeError("the isolated bus must not already own a Secret Service")
        except SecretBackendUnavailable:
            cls._start_service()

    @classmethod
    def _start_service(cls) -> None:
        cls.home = tempfile.TemporaryDirectory(prefix="branespace-fake-keyring-")
        cls.addClassCleanup(cls.home.cleanup)
        root = Path(cls.home.name)
        runtime = root / "runtime"
        control = root / "control"
        cls.control = control
        runtime.mkdir(mode=0o700)
        control.mkdir(mode=0o700)
        cls.environment = patch.dict(
            os.environ, {"HOME": str(root), "XDG_RUNTIME_DIR": str(runtime)}
        )
        cls.environment.start()
        cls.addClassCleanup(cls.environment.stop)
        cls._launch_service()
        cls.addClassCleanup(cls._stop_service)
        api = LibsecretAPI()
        with api._operation() as operation:
            collection = operation.require(
                api._secret.secret_collection_for_alias_sync, operation.service, b"login", 0
            )
            try:
                set_alias = api._secret.secret_service_set_alias_sync
                set_alias.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_char_p,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p),
                ]
                set_alias.restype = ctypes.c_int
                operation.require(set_alias, operation.service, b"default", collection)
            finally:
                api._object.g_object_unref(collection)

    @classmethod
    def _launch_service(cls) -> None:
        cls.daemon = subprocess.Popen(
            [
                "gnome-keyring-daemon",
                "--foreground",
                "--unlock",
                "--components=secrets",
                f"--control-directory={cls.control}",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cls.daemon.stdin.write(b"synthetic-keyring-password")
        cls.daemon.stdin.close()
        probe = LinuxSecretServiceVault()
        deadline = time.monotonic() + 5
        while True:
            try:
                probe.has_secret(SecretRef("os", "native_rehearsal_probe"))
                break
            except SecretBackendUnavailable:
                if time.monotonic() >= deadline or cls.daemon.poll() is not None:
                    raise RuntimeError("isolated Secret Service did not start") from None
                time.sleep(0.02)

    @classmethod
    def _stop_service(cls) -> None:
        cls.daemon.terminate()
        try:
            cls.daemon.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.daemon.kill()
            cls.daemon.wait(timeout=5)

    def setUp(self) -> None:
        self.vault = default_secret_vault_registry()
        self.ref = SecretRef("os", "native_rehearsal_" + uuid4().hex)


class LinuxSecretServiceNativeTests(LinuxSecretServiceFixture, unittest.TestCase):
    def test_roundtrip_large_utf8_embedded_nul_and_store_replacement(self) -> None:
        value = SecretValue("synthetic-" + "žluťoučký" * 6000 + "\x00end")
        self.assertFalse(self.vault.has_secret(self.ref))
        self.vault.store_secret(self.ref, value)
        self.assertTrue(self.vault.has_secret(self.ref))
        self.assertEqual(self.vault.read_secret(self.ref).reveal(), value.reveal())
        self.vault.update_secret(self.ref, SecretValue("synthetic-rotated\x00tail"))
        self.assertEqual(self.vault.read_secret(self.ref).reveal(), "synthetic-rotated\x00tail")
        self.vault.store_secret(self.ref, SecretValue("synthetic-replaced"))
        self.assertEqual(self.vault.read_secret(self.ref).reveal(), "synthetic-replaced")
        self.vault.delete_secret(self.ref)
        self.assertFalse(self.vault.has_secret(self.ref))

    def test_missing_read_update_delete_do_not_create(self) -> None:
        for operation in (
            lambda: self.vault.read_secret(self.ref),
            lambda: self.vault.update_secret(self.ref, SecretValue("synthetic-missing")),
            lambda: self.vault.delete_secret(self.ref),
        ):
            with self.subTest(operation=operation), self.assertRaises(SecretNotFound):
                operation()
        self.assertFalse(self.vault.has_secret(self.ref))

    def test_presence_does_not_load_the_secret(self) -> None:
        api = LibsecretAPI()
        vault = LinuxSecretServiceVault(api)
        vault.store_secret(self.ref, SecretValue("synthetic-presence"))
        with patch.object(api._secret, "secret_item_load_secret_sync", side_effect=AssertionError):
            self.assertTrue(vault.has_secret(self.ref))
        vault.delete_secret(self.ref)

    def test_service_and_schema_are_both_required_identity(self) -> None:
        api = LibsecretAPI()
        api.store("other.synthetic.service", self.ref.name, "synthetic-other-service")
        with patch.object(native, "_SCHEMA_NAME", b"other.synthetic.schema"):
            api.store(LinuxSecretServiceVault.SERVICE_NAME, self.ref.name, "synthetic-other-schema")
        self.assertFalse(self.vault.has_secret(self.ref))
        self.vault.store_secret(self.ref, SecretValue("synthetic-ours"))
        self.assertEqual(self.vault.read_secret(self.ref).reveal(), "synthetic-ours")
        self.vault.delete_secret(self.ref)
        self.assertEqual(
            api.read("other.synthetic.service", self.ref.name), "synthetic-other-service"
        )
        api.delete("other.synthetic.service", self.ref.name)
        with patch.object(native, "_SCHEMA_NAME", b"other.synthetic.schema"):
            self.assertEqual(
                api.read(LinuxSecretServiceVault.SERVICE_NAME, self.ref.name),
                "synthetic-other-schema",
            )
            api.delete(LinuxSecretServiceVault.SERVICE_NAME, self.ref.name)

    def test_cancelled_write_is_unavailable_and_never_automatically_retried(self) -> None:
        api = LibsecretAPI()
        vault = LinuxSecretServiceVault(api)
        vault.store_secret(self.ref, SecretValue("synthetic-before"))
        actual = api._secret.secret_item_set_secret_sync
        calls = []

        def completed_then_cancelled(item, value, cancellable, error):
            calls.append(1)
            result = actual(item, value, cancellable, error)
            api._gio.g_cancellable_cancel(cancellable)
            return result

        with (
            patch.object(api._secret, "secret_item_set_secret_sync", completed_then_cancelled),
            self.assertRaisesRegex(
                SecretBackendUnavailable, "^secret backend is unavailable: os$"
            ) as failure,
        ):
            vault.update_secret(self.ref, SecretValue("synthetic-after"))
        self.assertNotIsInstance(failure.exception, SecretBackendPreconditionUnavailable)
        self.assertEqual(calls, [1])
        self.assertEqual(vault.read_secret(self.ref).reveal(), "synthetic-after")
        vault.delete_secret(self.ref)

    def test_deleted_captured_item_never_recreated_by_update(self) -> None:
        api = LibsecretAPI()
        vault = LinuxSecretServiceVault(api)
        vault.store_secret(self.ref, SecretValue("synthetic-before-delete"))
        actual = api._secret.secret_item_set_secret_sync
        calls = []

        def deleted_before_update(item, value, cancellable, error):
            delete_error = ctypes.c_void_p()
            self.assertTrue(
                api._secret.secret_item_delete_sync(item, cancellable, ctypes.byref(delete_error))
            )
            self.assertFalse(delete_error.value)
            calls.append(1)
            return actual(item, value, cancellable, error)

        with (
            patch.object(api._secret, "secret_item_set_secret_sync", deleted_before_update),
            patch.object(
                api._secret,
                "secret_item_create_sync",
                side_effect=AssertionError("must not recreate"),
            ),
            self.assertRaisesRegex(
                SecretBackendUnavailable, "^secret backend is unavailable: os$"
            ) as failure,
        ):
            vault.update_secret(self.ref, SecretValue("synthetic-must-not-recreate"))
        self.assertNotIsInstance(failure.exception, SecretBackendPreconditionUnavailable)
        self.assertEqual(calls, [1])
        self.assertFalse(vault.has_secret(self.ref))

    def test_duplicate_matches_are_unavailable_for_every_operation(self) -> None:
        api = LibsecretAPI()
        vault = LinuxSecretServiceVault(api)
        vault.store_secret(self.ref, SecretValue("synthetic-first"))
        with (
            api._operation() as operation,
            api._attributes(vault.SERVICE_NAME, self.ref.name) as attrs,
            api._default_collection(operation) as collection,
        ):
            raw = ctypes.create_string_buffer(b"synthetic-duplicate")
            value = api._secret.secret_value_new(raw, len(raw.value), b"text/plain")
            try:
                created = operation.require(
                    api._secret.secret_item_create_sync,
                    collection,
                    None,
                    attrs,
                    b"Other label",
                    value,
                    0,
                )
                api._object.g_object_unref(created)
            finally:
                api._secret.secret_value_unref(value)
        try:
            for action in (
                lambda: vault.has_secret(self.ref),
                lambda: vault.read_secret(self.ref),
                lambda: vault.store_secret(self.ref, SecretValue("synthetic-store")),
                lambda: vault.update_secret(self.ref, SecretValue("synthetic-update")),
                lambda: vault.delete_secret(self.ref),
            ):
                with (
                    self.subTest(action=action),
                    patch.object(
                        api._secret,
                        "secret_item_get_locked",
                        side_effect=AssertionError("ambiguity precedes unlock state"),
                    ),
                    self.assertRaises(SecretBackendUnavailable),
                ):
                    action()
        finally:
            with (
                api._operation() as operation,
                api._attributes(vault.SERVICE_NAME, self.ref.name) as attrs,
            ):
                items = operation.call(
                    api._secret.secret_service_search_sync, operation.service, None, attrs, 2
                )
                try:
                    current = items
                    count = 0
                    while current:
                        node = ctypes.cast(current, ctypes.POINTER(native._GList)).contents
                        operation.require(api._secret.secret_item_delete_sync, node.data)
                        current = node.next
                        count += 1
                    self.assertEqual(count, 2)
                finally:
                    api._glib.g_list_free_full(items, api._object.g_object_unref)

    def test_collection_locked_after_check_is_not_unlocked_or_retried(self) -> None:
        api = LibsecretAPI()
        vault = LinuxSecretServiceVault(api)
        original_collection = api._default_collection
        create = api._secret.secret_item_create_sync
        create_calls = []

        @contextmanager
        def locked_after_check(operation):
            with original_collection(operation) as collection:
                lock = api._secret.secret_service_lock_sync
                lock.argtypes = [ctypes.c_void_p] * 4 + [ctypes.POINTER(ctypes.c_void_p)]
                lock.restype = ctypes.c_int
                objects = native._GList(collection, None, None)
                error = ctypes.c_void_p()
                self.assertEqual(
                    lock(
                        operation.service,
                        ctypes.byref(objects),
                        operation.cancellable,
                        None,
                        ctypes.byref(error),
                    ),
                    1,
                )
                self.assertFalse(error.value)
                yield collection

        def counted_create(*args):
            create_calls.append(1)
            return create(*args)

        try:
            with (
                patch.object(api, "_default_collection", locked_after_check),
                patch.object(api._secret, "secret_item_create_sync", counted_create),
                self.assertRaises(SecretBackendUnavailable) as failure,
            ):
                vault.store_secret(self.ref, SecretValue("synthetic-locked"))
            self.assertNotIsInstance(failure.exception, SecretBackendPreconditionUnavailable)
            self.assertEqual(create_calls, [1])
            # A new proxy sees the canonical collection still locked.
            with api._operation() as operation:
                collection = operation.require(
                    api._secret.secret_collection_for_alias_sync, operation.service, b"default", 0
                )
                try:
                    self.assertTrue(api._secret.secret_collection_get_locked(collection))
                finally:
                    api._object.g_object_unref(collection)
            with self.assertRaises(SecretBackendPreconditionUnavailable):
                vault.store_secret(self.ref, SecretValue("synthetic-locked-again"))
        finally:
            # Only this synthetic service is restarted; no user unlock UI is involved.
            type(self)._stop_service()
            type(self)._launch_service()
        self.assertFalse(vault.has_secret(self.ref))

    def test_absent_service_is_not_auto_started(self) -> None:
        # A second isolated bus intentionally has no service; never borrow the suite bus.
        code = """
import sys
sys.path.insert(0, '/core')
from branespace.bootstrap.adapters.secrets.linux_secret_service import LinuxSecretServiceVault
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.ports.substrate.secrets import SecretBackendUnavailable
for _ in range(2):
    try:
        LinuxSecretServiceVault().has_secret(SecretRef('os', 'synthetic_absent'))
    except SecretBackendUnavailable:
        continue
    raise SystemExit(1)
"""
        subprocess.run(
            ["dbus-run-session", "--", sys.executable, "-I", "-c", code],
            check=True,
            timeout=5,
            capture_output=True,
        )

    def test_cancellation_after_empty_search_does_not_claim_secret_missing(self) -> None:
        api = LibsecretAPI()
        vault = LinuxSecretServiceVault(api)
        original = api._secret.secret_service_search_sync

        def searched_then_cancelled(*args):
            result = original(*args)
            self.assertFalse(result)
            api._gio.g_cancellable_cancel(args[-2])
            return result

        with (
            patch.object(api._secret, "secret_service_search_sync", searched_then_cancelled),
            self.assertRaises(SecretBackendPreconditionUnavailable),
        ):
            vault.read_secret(self.ref)

    def test_native_error_message_is_freed_without_exposing_diagnostics(self) -> None:
        api = LibsecretAPI()
        vault = LinuxSecretServiceVault(api)
        quark = api._glib.g_quark_from_string
        quark.argtypes, quark.restype = [ctypes.c_char_p], ctypes.c_uint
        new_error = api._glib.g_error_new_literal
        new_error.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_char_p]
        new_error.restype = ctypes.c_void_p
        original_free = api._glib.g_error_free
        released = []

        def failed_search(*args):
            error = new_error(quark(b"synthetic-test-domain"), 1, b"synthetic-private-diagnostic")
            ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_void_p))[0] = error
            return None

        def free_error(error):
            released.append(1)
            original_free(error)

        with (
            patch.object(api._secret, "secret_service_search_sync", failed_search),
            patch.object(api._glib, "g_error_free", free_error),
            self.assertRaisesRegex(
                SecretBackendPreconditionUnavailable, "^secret backend is unavailable: os$"
            ),
        ):
            vault.has_secret(self.ref)
        self.assertEqual(released, [1])
