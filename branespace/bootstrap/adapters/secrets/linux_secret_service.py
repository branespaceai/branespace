from __future__ import annotations

import ctypes
import os
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from branespace.bootstrap.storage.credential_claims import BootCredentialOwnershipError
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretBackendUnavailable,
    SecretNotFound,
)

_UNAVAILABLE = "secret backend is unavailable: os"
_OWNERSHIP = "boot credential ownership is unconfirmed"
_MAX_SECRET_BYTES = 1024 * 1024
_OPERATION_SECONDS = 30.0
_SCHEMA_NAME = b"ai.branespace.secrets.v1"


class LinuxSecretServiceVault:
    """The os namespace in an existing, unlocked desktop Secret Service."""

    SERVICE_NAME = "ai.branespace.secrets"
    namespace = "os"

    def __init__(self, api: LibsecretAPI | None = None) -> None:
        self._api = api if api is not None else LibsecretAPI()

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self._require_namespace(secret_ref)
        return self._api.has(self.SERVICE_NAME, secret_ref.name)

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self._require_namespace(secret_ref)
        try:
            return SecretValue(self._api.read(self.SERVICE_NAME, secret_ref.name))
        except ValueError:
            raise SecretBackendUnavailable(_UNAVAILABLE) from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._require_namespace(secret_ref)
        self._api.store(self.SERVICE_NAME, secret_ref.name, secret_value.reveal())

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._require_namespace(secret_ref)
        self._api.update(self.SERVICE_NAME, secret_ref.name, secret_value.reveal())

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self._require_namespace(secret_ref)
        self._api.delete(self.SERVICE_NAME, secret_ref.name)

    def _require_namespace(self, secret_ref: SecretRef) -> None:
        if secret_ref.namespace == "os" and secret_ref.name.startswith("core-storage."):
            raise SecretBackendPreconditionUnavailable("boot credentials require owned custody")
        if secret_ref.namespace != self.namespace:
            raise SecretBackendUnavailable(_UNAVAILABLE)


class _GList(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("next", ctypes.c_void_p), ("prev", ctypes.c_void_p)]


class LibsecretAPI:
    """Direct Secret Service calls; no password backend, process, or plaintext fallback.

    Native cancellation is requested after 30 seconds, not a hard-return promise.
    The calling thread retains native custody until the native call has returned.
    Create/delete may require the native service's own confirmation. The adapter
    never unlocks, creates a collection, or retries a credential mutation.
    """

    def __init__(self) -> None:
        self._ready = False
        if not sys.platform.startswith("linux"):
            return
        try:
            self._secret = ctypes.CDLL("libsecret-1.so.0")
            self._glib = ctypes.CDLL("libglib-2.0.so.0")
            self._object = ctypes.CDLL("libgobject-2.0.so.0")
            self._gio = ctypes.CDLL("libgio-2.0.so.0")
            self._configure()
        except OSError, AttributeError:
            return
        self._ready = True

    def has(self, service: str, account: str) -> bool:
        with (
            self._operation() as operation,
            self._attributes(service, account) as attrs,
            self._item(operation, attrs) as item,
        ):
            return item is not None

    def read(self, service: str, account: str) -> str:
        with (
            self._operation() as operation,
            self._attributes(service, account) as attrs,
            self._item(operation, attrs, required=True) as item,
        ):
            return self._read_item(operation, item)

    def _read_item(self, operation: _Operation, item: int) -> str:
        operation.require(self._secret.secret_item_load_secret_sync, item)
        value = self._secret.secret_item_get_secret(item)
        if not value:
            raise SecretBackendUnavailable(_UNAVAILABLE)
        try:
            length = ctypes.c_size_t()
            data = self._secret.secret_value_get(value, ctypes.byref(length))
            if not data or not 0 < length.value <= _MAX_SECRET_BYTES:
                raise SecretBackendUnavailable(_UNAVAILABLE)
            try:
                return ctypes.string_at(data, length.value).decode("utf-8")
            except UnicodeDecodeError:
                pass
            raise SecretBackendUnavailable(_UNAVAILABLE)
        finally:
            self._secret.secret_value_unref(value)

    def create_only(self, service: str, account: str, value: str) -> None:
        """Create once without replacement under the caller's exclusive home custody."""
        try:
            raw = value.encode("utf-8")
        except UnicodeEncodeError:
            raw = b""
        if not 0 < len(raw) <= _MAX_SECRET_BYTES:
            raise SecretBackendPreconditionUnavailable(_UNAVAILABLE)
        with (
            self._operation() as operation,
            self._attributes(service, account) as attrs,
            self._item(operation, attrs, owned=True, absent=True),
            self._default_collection(operation) as collection,
        ):
            buffer = ctypes.create_string_buffer(raw)
            native_value = self._secret.secret_value_new(buffer, len(raw), b"text/plain")
            if not native_value:
                raise SecretBackendUnavailable(_UNAVAILABLE)
            try:
                created = operation.mutate(
                    self._secret.secret_item_create_sync,
                    collection,
                    None,
                    attrs,
                    b"Branespace boot credential",
                    native_value,
                    0,  # No replacement; libsecret does not guarantee attribute uniqueness.
                )
                self._object.g_object_unref(created)
            finally:
                self._secret.secret_value_unref(native_value)

    def read_checked(self, service: str, account: str, validate: Callable[[str], str]) -> str:
        with (
            self._operation() as operation,
            self._attributes(service, account) as attrs,
            self._item(operation, attrs, required=True, owned=True) as item,
        ):
            return validate(self._read_item(operation, item))

    def delete_checked(self, service: str, account: str, validate: Callable[[str], str]) -> None:
        with (
            self._operation() as operation,
            self._attributes(service, account) as attrs,
            self._item(operation, attrs, required=True, owned=True) as item,
        ):
            validate(self._read_item(operation, item))
            operation.mutate(self._secret.secret_item_delete_sync, item)

    def store(self, service: str, account: str, value: str) -> None:
        self._write(service, account, value, required=False)

    def update(self, service: str, account: str, value: str) -> None:
        self._write(service, account, value, required=True)

    def _write(self, service: str, account: str, value: str, *, required: bool) -> None:
        # Validate size before opening a bus session or performing an effect.
        try:
            raw = value.encode("utf-8")
        except UnicodeEncodeError:
            raise SecretBackendPreconditionUnavailable(_UNAVAILABLE) from None
        if not 0 < len(raw) <= _MAX_SECRET_BYTES:
            raise SecretBackendPreconditionUnavailable(_UNAVAILABLE)
        with (
            self._operation() as operation,
            self._attributes(service, account) as attrs,
            self._item(operation, attrs, required=required) as item,
        ):
            buffer = ctypes.create_string_buffer(raw)
            native_value = self._secret.secret_value_new(buffer, len(raw), b"text/plain")
            if not native_value:
                raise SecretBackendUnavailable(_UNAVAILABLE)
            try:
                if item is not None:
                    operation.mutate(self._secret.secret_item_set_secret_sync, item, native_value)
                else:
                    with self._default_collection(operation) as collection:
                        created = operation.mutate(
                            self._secret.secret_item_create_sync,
                            collection,
                            None,
                            attrs,
                            b"Branespace secret",
                            native_value,
                            2,  # SECRET_ITEM_CREATE_REPLACE; one create, no unlock/retry.
                        )
                        self._object.g_object_unref(created)
            finally:
                self._secret.secret_value_unref(native_value)

    def delete(self, service: str, account: str) -> None:
        with (
            self._operation() as operation,
            self._attributes(service, account) as attrs,
            self._item(operation, attrs, required=True) as item,
        ):
            operation.mutate(self._secret.secret_item_delete_sync, item)

    @contextmanager
    def _operation(self) -> Iterator[_Operation]:
        if not self._ready or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            raise SecretBackendPreconditionUnavailable(_UNAVAILABLE)
        cancellable = self._gio.g_cancellable_new()
        if not cancellable:
            raise SecretBackendPreconditionUnavailable(_UNAVAILABLE)
        timer = threading.Timer(_OPERATION_SECONDS, self._gio.g_cancellable_cancel, (cancellable,))
        timer.daemon = True
        operation = _Operation(self, cancellable)
        try:
            timer.start()
            operation.service = self._open_existing_service(operation)
            try:
                yield operation
                operation.check_cancelled()
            finally:
                self._object.g_object_unref(operation.service)
        except BootCredentialOwnershipError:
            if operation.mutation_entered:
                raise SecretBackendUnavailable(_UNAVAILABLE) from None
            raise
        except SecretBackendUnavailable:
            if not operation.mutation_entered:
                raise SecretBackendPreconditionUnavailable(_UNAVAILABLE) from None
            raise
        finally:
            # Do not release the cancellable while its timer callback can use it.
            timer.cancel()
            timer.join()
            self._object.g_object_unref(cancellable)

    def _open_existing_service(self, operation: _Operation) -> int:
        # No session-bus autolaunch, Secret Service activation, or cached default proxy.
        proxy = operation.require(
            self._gio.g_dbus_proxy_new_for_bus_sync,
            2,  # G_BUS_TYPE_SESSION
            7,  # no properties, no signals, DO_NOT_AUTO_START
            None,
            b"org.freedesktop.secrets",
            b"/org/freedesktop/secrets",
            b"org.freedesktop.Secret.Service",
        )
        try:
            owner = self._gio.g_dbus_proxy_get_name_owner(proxy)
            if not owner:
                raise SecretBackendUnavailable(_UNAVAILABLE)
            try:
                return operation.require(
                    self._secret.secret_service_open_sync,
                    self._secret.secret_service_get_type(),
                    ctypes.cast(owner, ctypes.c_char_p),
                    2,  # SECRET_SERVICE_OPEN_SESSION
                )
            finally:
                self._glib.g_free(owner)
        finally:
            self._object.g_object_unref(proxy)

    @contextmanager
    def _attributes(self, service: str, account: str) -> Iterator[int]:
        pairs = (
            (b"service", service.encode()),
            (b"account", account.encode()),
            (b"xdg:schema", _SCHEMA_NAME),
        )
        attrs = self._glib.g_hash_table_new(self._glib.g_str_hash, self._glib.g_str_equal)
        if not attrs:
            raise SecretBackendUnavailable(_UNAVAILABLE)
        # GLib borrows these buffers; their ownership remains in this context.
        buffers = [
            (ctypes.create_string_buffer(key), ctypes.create_string_buffer(value))
            for key, value in pairs
        ]
        try:
            for key, value in buffers:
                self._glib.g_hash_table_insert(attrs, key, value)
            yield attrs
        finally:
            self._glib.g_hash_table_unref(attrs)

    @contextmanager
    def _item(
        self,
        operation: _Operation,
        attrs: int,
        *,
        required: bool = False,
        owned: bool = False,
        absent: bool = False,
    ) -> Iterator[int | None]:
        invalid = BootCredentialOwnershipError if owned else SecretBackendUnavailable
        message = _OWNERSHIP if owned else _UNAVAILABLE
        items = operation.call(
            self._secret.secret_service_search_sync, operation.service, None, attrs, 2
        )  # ALL: count locked matches too, without unlocking or loading values.
        try:
            if not items:
                operation.check_cancelled()
                if required:
                    raise SecretNotFound("secret ref is not configured")
                yield None
                return
            node = ctypes.cast(items, ctypes.POINTER(_GList)).contents
            if node.next or not node.data:
                raise invalid(message)
            item = node.data
            actual = self._secret.secret_item_get_attributes(item)
            if not actual:
                raise SecretBackendUnavailable(_UNAVAILABLE)
            try:
                if self._glib.g_hash_table_size(actual) != 3:
                    raise invalid(message)
                for key in (b"service", b"account", b"xdg:schema"):
                    expected = self._glib.g_hash_table_lookup(attrs, key)
                    observed = self._glib.g_hash_table_lookup(actual, key)
                    if not observed or ctypes.string_at(expected) != ctypes.string_at(observed):
                        raise invalid(message)
            finally:
                self._glib.g_hash_table_unref(actual)
            if absent:
                raise BootCredentialOwnershipError(_OWNERSHIP)
            if self._secret.secret_item_get_locked(item):
                raise SecretBackendUnavailable(_UNAVAILABLE)
            yield item
        finally:
            if items:
                self._glib.g_list_free_full(items, self._object.g_object_unref)

    @contextmanager
    def _default_collection(self, operation: _Operation) -> Iterator[int]:
        collection = operation.require(
            self._secret.secret_collection_for_alias_sync, operation.service, b"default", 0
        )
        try:
            if self._secret.secret_collection_get_locked(collection):
                raise SecretBackendUnavailable(_UNAVAILABLE)
            yield collection
        finally:
            self._object.g_object_unref(collection)

    def _configure(self) -> None:
        p, s, i, z = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_size_t
        error = ctypes.POINTER(p)
        signatures = (
            (self._secret, "secret_service_get_type", [], z),
            (self._secret, "secret_service_open_sync", [z, s, i, p, error], p),
            (self._secret, "secret_service_search_sync", [p, p, p, i, p, error], p),
            (self._secret, "secret_item_create_sync", [p, p, p, s, p, i, p, error], p),
            (self._secret, "secret_item_get_attributes", [p], p),
            (self._secret, "secret_item_get_locked", [p], i),
            (self._secret, "secret_item_load_secret_sync", [p, p, error], i),
            (self._secret, "secret_item_get_secret", [p], p),
            (self._secret, "secret_item_set_secret_sync", [p, p, p, error], i),
            (self._secret, "secret_item_delete_sync", [p, p, error], i),
            (self._secret, "secret_value_new", [p, ctypes.c_ssize_t, s], p),
            (self._secret, "secret_value_get", [p, ctypes.POINTER(z)], p),
            (self._secret, "secret_value_unref", [p], None),
            (self._secret, "secret_collection_for_alias_sync", [p, s, i, p, error], p),
            (self._secret, "secret_collection_get_locked", [p], i),
            (self._gio, "g_cancellable_new", [], p),
            (self._gio, "g_cancellable_cancel", [p], None),
            (self._gio, "g_cancellable_is_cancelled", [p], i),
            (self._gio, "g_dbus_proxy_new_for_bus_sync", [i, i, p, s, s, s, p, error], p),
            (self._gio, "g_dbus_proxy_get_name_owner", [p], p),
            (self._glib, "g_error_free", [p], None),
            (self._glib, "g_free", [p], None),
            (self._glib, "g_hash_table_new", [p, p], p),
            (self._glib, "g_hash_table_insert", [p, p, p], i),
            (self._glib, "g_hash_table_lookup", [p, s], p),
            (self._glib, "g_hash_table_size", [p], ctypes.c_uint),
            (self._glib, "g_hash_table_unref", [p], None),
            (self._glib, "g_list_free_full", [p, p], None),
            (self._object, "g_object_unref", [p], None),
        )
        for library, name, args, result in signatures:
            function = getattr(library, name)
            function.argtypes = args
            function.restype = result


class _Operation:
    def __init__(self, api: LibsecretAPI, cancellable: int) -> None:
        self.api = api
        self.cancellable = cancellable
        self.service: int | None = None
        self.mutation_entered = False

    def check_cancelled(self) -> None:
        if self.api._gio.g_cancellable_is_cancelled(self.cancellable):
            raise SecretBackendUnavailable(_UNAVAILABLE)

    def call(self, function: object, *args: object) -> object:
        self.check_cancelled()
        error = ctypes.c_void_p()
        result = function(*args, self.cancellable, ctypes.byref(error))
        if error.value:
            # Backend diagnostics can contain secret values; never decode their message.
            self.api._glib.g_error_free(error)
            raise SecretBackendUnavailable(_UNAVAILABLE)
        return result

    def require(self, function: object, *args: object) -> object:
        result = self.call(function, *args)
        if not result:
            raise SecretBackendUnavailable(_UNAVAILABLE)
        return result

    def mutate(self, function: object, *args: object) -> object:
        self.check_cancelled()
        self.mutation_entered = True
        return self.require(function, *args)
