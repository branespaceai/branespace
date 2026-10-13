from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from branespace.bootstrap.storage.credential_claims import BootCredentialOwnershipError
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretBackendUnavailable,
    SecretNotFound,
)

ERR_SEC_SUCCESS = 0
ERR_SEC_DUPLICATE_ITEM = -25299
ERR_SEC_ITEM_NOT_FOUND = -25300
_MAX_OWNED_BYTES = 1024 * 1024
_OWNERSHIP = "boot credential ownership is unavailable"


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
        if secret_ref.namespace == "os" and secret_ref.name.startswith("core-storage."):
            raise SecretBackendPreconditionUnavailable("boot credentials require owned custody")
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

    def create_only(self, service: str, account: str, value: str) -> None:
        try:
            raw = value.encode("utf-8")
        except UnicodeEncodeError:
            raw = b""
        if not 0 < len(raw) <= _MAX_OWNED_BYTES:
            raise SecretBackendPreconditionUnavailable("secret backend is unavailable: os")
        # Detect ambiguity across the search list before native Add, which itself
        # refuses a duplicate in the destination keychain. Home custody excludes
        # cooperating writers; arbitrary same-user vault changes are not isolated.
        try:
            with self._owned_item(service, account, required=False) as existing:
                if existing is not None:
                    raise BootCredentialOwnershipError(_OWNERSHIP)
        except BootCredentialOwnershipError:
            raise
        except SecretBackendUnavailable:
            raise SecretBackendPreconditionUnavailable(
                "secret backend is unavailable: os"
            ) from None
        security = self._require_security()
        service_bytes, account_bytes = service.encode("utf-8"), account.encode("utf-8")
        buffer = ctypes.create_string_buffer(raw)
        item = ctypes.c_void_p()
        try:
            status = security.SecKeychainAddGenericPassword(
                None,
                len(service_bytes),
                service_bytes,
                len(account_bytes),
                account_bytes,
                len(raw),
                ctypes.cast(buffer, ctypes.c_void_p),
                ctypes.byref(item),
            )
            if status == ERR_SEC_DUPLICATE_ITEM:
                raise BootCredentialOwnershipError(_OWNERSHIP)
            self._raise_for_status(status)
        finally:
            self._release(item)

    def read_checked(self, service: str, account: str, validate: Callable[[str], str]) -> str:
        with self._owned_item(service, account) as item:
            return validate(self._read_owned_item(item))

    def delete_checked(self, service: str, account: str, validate: Callable[[str], str]) -> None:
        with self._owned_item(service, account) as item:
            validate(self._read_owned_item(item))
            self._raise_for_status(self._require_security().SecKeychainItemDelete(item))

    def _read_owned_item(self, item: ctypes.c_void_p) -> str:
        security = self._require_security()
        length, data = ctypes.c_uint32(), ctypes.c_void_p()
        try:
            self._raise_for_status(
                security.SecKeychainItemCopyContent(
                    item,
                    None,
                    None,
                    ctypes.byref(length),
                    ctypes.byref(data),
                )
            )
            if not data.value or not 0 < length.value <= _MAX_OWNED_BYTES:
                raise BootCredentialOwnershipError(_OWNERSHIP)
            try:
                return ctypes.string_at(data, length.value).decode("utf-8")
            except UnicodeDecodeError:
                pass
            raise BootCredentialOwnershipError(_OWNERSHIP)
        finally:
            if data.value:
                security.SecKeychainItemFreeContent(None, data)

    @contextmanager
    def _owned_item(
        self,
        service: str,
        account: str,
        *,
        required: bool = True,
    ) -> Iterator[ctypes.c_void_p | None]:
        security, cf = self._require_security(), self._require_core_foundation()
        self._configure_owned_api()
        query, strings, result = ctypes.c_void_p(), [], ctypes.c_void_p()
        try:
            # All dictionary keys are native interned constants; values stay
            # alive explicitly until the query has returned. No callbacks retain
            # borrowed pointers, and no secret material enters this query.
            query = ctypes.c_void_p(cf.CFDictionaryCreateMutable(None, 0, None, None))
            if not query.value:
                raise SecretBackendUnavailable("secret backend is unavailable: os")
            pairs = {
                "kSecClass": self._constant("kSecClassGenericPassword"),
                "kSecMatchLimit": self._constant("kSecMatchLimitAll"),
                "kSecReturnRef": ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue"),
            }
            for name, text in (("kSecAttrService", service), ("kSecAttrAccount", account)):
                raw = text.encode("utf-8")
                string = ctypes.c_void_p(
                    cf.CFStringCreateWithBytes(
                        None,
                        raw,
                        len(raw),
                        0x08000100,
                        False,
                    )
                )
                if not string.value:
                    raise SecretBackendUnavailable("secret backend is unavailable: os")
                strings.append(string)
                pairs[name] = string
            for name, value in pairs.items():
                cf.CFDictionarySetValue(query, self._constant(name), value)
            status = security.SecItemCopyMatching(query, ctypes.byref(result))
            if status == ERR_SEC_ITEM_NOT_FOUND and not required:
                yield None
                return
            self._raise_for_status(status)
            if not result.value or cf.CFArrayGetCount(result) != 1:
                raise BootCredentialOwnershipError(_OWNERSHIP)
            item = ctypes.c_void_p(cf.CFArrayGetValueAtIndex(result, 0))
            if not item.value:
                raise BootCredentialOwnershipError(_OWNERSHIP)
            # The result array owns this exact item through read/validate/delete.
            yield item
        finally:
            self._release(result)
            self._release(query)
            for string in strings:
                self._release(string)

    def _constant(self, name: str) -> ctypes.c_void_p:
        return ctypes.c_void_p.in_dll(self._require_security(), name)

    def _configure_owned_api(self) -> None:
        security, cf = self._require_security(), self._require_core_foundation()
        p, z = ctypes.c_void_p, ctypes.c_long
        signatures = (
            (security, "SecItemCopyMatching", [p, ctypes.POINTER(p)], ctypes.c_int32),
            (
                security,
                "SecKeychainItemCopyContent",
                [p, p, p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(p)],
                ctypes.c_int32,
            ),
            (cf, "CFDictionaryCreateMutable", [p, z, p, p], p),
            (cf, "CFDictionarySetValue", [p, p, p], None),
            (cf, "CFStringCreateWithBytes", [p, p, z, ctypes.c_uint32, ctypes.c_bool], p),
            (cf, "CFArrayGetCount", [p], z),
            (cf, "CFArrayGetValueAtIndex", [p, z], p),
        )
        for library, name, args, result in signatures:
            function = getattr(library, name)
            function.argtypes, function.restype = args, result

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
