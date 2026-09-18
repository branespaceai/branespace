from __future__ import annotations

import ctypes
import sys

from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendUnavailable,
    SecretNotFound,
)

ERR_SEC_SUCCESS = 0
ERR_SEC_DUPLICATE_ITEM = -25299
ERR_SEC_ITEM_NOT_FOUND = -25300


class MacOSKeychainSecretVault:
    SERVICE_NAME = "ai.branespace.secrets"
    namespace = "os"

    def __init__(self, api: MacOSSecurityAPI | None = None) -> None:
        self._api = api if api is not None else MacOSSecurityAPI()

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self._require_namespace(secret_ref)
        return self._api.has(self.SERVICE_NAME, secret_ref.name)

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self._require_namespace(secret_ref)
        return SecretValue(self._api.read(self.SERVICE_NAME, secret_ref.name))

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
        if secret_ref.namespace != self.namespace:
            raise SecretBackendUnavailable("secret backend is unavailable: os")


class MacOSSecurityAPI:
    def __init__(self) -> None:
        self._security: ctypes.CDLL | None = None
        self._core_foundation: ctypes.CDLL | None = None
        if sys.platform != "darwin":
            return

        try:
            self._security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
            self._core_foundation = ctypes.CDLL(
                "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
            )
        except OSError:
            self._security = None
            self._core_foundation = None
            return

        self._configure_security_api()

    def has(self, service: str, account: str) -> bool:
        try:
            item_ref = self._find_item(service, account)
        except SecretNotFound:
            return False

        self._release(item_ref)
        return True

    def read(self, service: str, account: str) -> str:
        security = self._require_security()
        service_bytes = service.encode("utf-8")
        account_bytes = account.encode("utf-8")
        password_length = ctypes.c_uint32()
        password_data = ctypes.c_void_p()

        status = security.SecKeychainFindGenericPassword(
            None,
            len(service_bytes),
            service_bytes,
            len(account_bytes),
            account_bytes,
            ctypes.byref(password_length),
            ctypes.byref(password_data),
            None,
        )
        self._raise_for_status(status)
        if not password_data.value:
            raise SecretBackendUnavailable("secret backend is unavailable: os")
        try:
            try:
                return ctypes.string_at(password_data, password_length.value).decode("utf-8")
            except UnicodeDecodeError:
                raise SecretBackendUnavailable("secret backend is unavailable: os") from None
        finally:
            security.SecKeychainItemFreeContent(None, password_data)

    def store(self, service: str, account: str, value: str) -> None:
        security = self._require_security()
        service_bytes = service.encode("utf-8")
        account_bytes = account.encode("utf-8")
        value_bytes = value.encode("utf-8")
        value_buffer = ctypes.create_string_buffer(value_bytes)
        item_ref = ctypes.c_void_p()

        status = security.SecKeychainAddGenericPassword(
            None,
            len(service_bytes),
            service_bytes,
            len(account_bytes),
            account_bytes,
            len(value_bytes),
            ctypes.cast(value_buffer, ctypes.c_void_p),
            ctypes.byref(item_ref),
        )

        if status == ERR_SEC_DUPLICATE_ITEM:
            self._release(item_ref)
            self.update(service, account, value)
            return

        try:
            self._raise_for_status(status)
        finally:
            self._release(item_ref)

    def update(self, service: str, account: str, value: str) -> None:
        security = self._require_security()
        value_bytes = value.encode("utf-8")
        value_buffer = ctypes.create_string_buffer(value_bytes)
        item_ref = self._find_item(service, account)

        try:
            status = security.SecKeychainItemModifyAttributesAndData(
                item_ref,
                None,
                len(value_bytes),
                ctypes.cast(value_buffer, ctypes.c_void_p),
            )
            self._raise_for_status(status)
        finally:
            self._release(item_ref)

    def delete(self, service: str, account: str) -> None:
        security = self._require_security()
        item_ref = self._find_item(service, account)

        try:
            status = security.SecKeychainItemDelete(item_ref)
            self._raise_for_status(status)
        finally:
            self._release(item_ref)

    def _configure_security_api(self) -> None:
        security = self._require_security()
        core_foundation = self._require_core_foundation()

        security.SecKeychainAddGenericPassword.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_char_p,
            ctypes.c_uint32,
            ctypes.c_char_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        security.SecKeychainAddGenericPassword.restype = ctypes.c_int32

        security.SecKeychainFindGenericPassword.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_char_p,
            ctypes.c_uint32,
            ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        security.SecKeychainFindGenericPassword.restype = ctypes.c_int32

        security.SecKeychainItemModifyAttributesAndData.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
        ]
        security.SecKeychainItemModifyAttributesAndData.restype = ctypes.c_int32

        security.SecKeychainItemDelete.argtypes = [ctypes.c_void_p]
        security.SecKeychainItemDelete.restype = ctypes.c_int32

        security.SecKeychainItemFreeContent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        security.SecKeychainItemFreeContent.restype = ctypes.c_int32

        core_foundation.CFRelease.argtypes = [ctypes.c_void_p]
        core_foundation.CFRelease.restype = None

    def _find_item(self, service: str, account: str) -> ctypes.c_void_p:
        security = self._require_security()
        service_bytes = service.encode("utf-8")
        account_bytes = account.encode("utf-8")
        item_ref = ctypes.c_void_p()

        status = security.SecKeychainFindGenericPassword(
            None,
            len(service_bytes),
            service_bytes,
            len(account_bytes),
            account_bytes,
            None,
            None,
            ctypes.byref(item_ref),
        )
        self._raise_for_status(status)
        if not item_ref.value:
            raise SecretBackendUnavailable("secret backend is unavailable: os")
        return item_ref

    def _release(self, item_ref: ctypes.c_void_p) -> None:
        if item_ref.value and self._core_foundation is not None:
            self._core_foundation.CFRelease(item_ref)

    def _require_security(self) -> ctypes.CDLL:
        if self._security is None:
            raise SecretBackendUnavailable("secret backend is unavailable: os")
        return self._security

    def _require_core_foundation(self) -> ctypes.CDLL:
        if self._core_foundation is None:
            raise SecretBackendUnavailable("secret backend is unavailable: os")
        return self._core_foundation

    def _raise_for_status(self, status: int) -> None:
        if status == ERR_SEC_SUCCESS:
            return
        if status == ERR_SEC_ITEM_NOT_FOUND:
            raise SecretNotFound("secret ref is not configured")
        raise SecretBackendUnavailable("secret backend is unavailable: os")
