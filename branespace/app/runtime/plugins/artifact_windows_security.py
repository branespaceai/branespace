"""Native protected DACL custody for Windows runtime artifact stages.

No DLL is loaded at import. The filesystem adapter supplies its retained native
libraries and handles. SID strings are private, ephemeral implementation facts.
"""

from __future__ import annotations

import ctypes as c
from dataclasses import dataclass
from typing import Any

_DWORD = c.c_uint32
_BOOL = c.c_int32
_WORD = c.c_uint16
_POINTER = c.c_void_p
_ADMINISTRATORS_SID = "S-1-5-32-544"
_ACCESS = {"mutable": 0x1F01FF, "read": 0x120089, "execute": 0x1200A9}
_OWNER_INFORMATION = 0x00000001
_DACL_INFORMATION = 0x00000004
_PROTECTED_DACL_INFORMATION = 0x80000000
_SE_DACL_PRESENT = 0x0004
_SE_DACL_PROTECTED = 0x1000
_SE_FILE_OBJECT = 1
_MAX_TOKEN_BYTES = 65536


class _TokenUser(c.Structure):
    _fields_ = [("sid", _POINTER), ("attributes", _DWORD)]


class _Acl(c.Structure):
    _fields_ = [
        ("revision", c.c_uint8),
        ("reserved", c.c_uint8),
        ("size", _WORD),
        ("count", _WORD),
        ("reserved2", _WORD),
    ]


class _AllowAce(c.Structure):
    _fields_ = [
        ("kind", c.c_uint8),
        ("flags", c.c_uint8),
        ("size", _WORD),
        ("mask", _DWORD),
    ]


def _failure(code: int = 0) -> OSError:
    return OSError(code, "Windows runtime artifact security check failed.")


def _validated_access(
    *, owner: str, user: str, control: int, entries: tuple[tuple[str, int, int, int], ...]
) -> str:
    required_control = _SE_DACL_PRESENT | _SE_DACL_PROTECTED
    if (
        owner != user
        or user == _ADMINISTRATORS_SID
        or control & required_control != required_control
        or len(entries) != 2
        or {entry[0] for entry in entries} != {user, _ADMINISTRATORS_SID}
        or any(kind != 0 or flags != 0 for _, _, kind, flags in entries)
    ):
        raise _failure()
    masks = {entry[1] for entry in entries}
    for access, mask in _ACCESS.items():
        if masks == {mask}:
            return access
    raise _failure()


@dataclass(frozen=True)
class WindowsSecurityFacts:
    """Ephemeral native facts; each consumer applies its own custody policy."""

    owner: str
    control: int
    entries: tuple[tuple[str, int, int, int], ...]


class _OwnedDescriptor:
    def __init__(self, pointer: _POINTER, local_free: Any) -> None:
        self.pointer = pointer
        self._local_free = local_free

    def close(self) -> None:
        if self.pointer.value:
            pointer, self.pointer = self.pointer, _POINTER()
            if self._local_free(pointer):
                raise _failure()

    def __enter__(self) -> _OwnedDescriptor:
        if not self.pointer.value:
            raise _failure()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class WindowsArtifactSecurity:
    def __init__(self, kernel32: Any, advapi32: Any) -> None:
        self._kernel = kernel32
        self._api = advapi32
        self._bind()
        self._user = self._process_user()

    @property
    def process_user(self) -> str:
        """The native process SID; an impersonated thread cannot borrow it."""
        self._require_process_principal()
        return self._user

    def _bind(self) -> None:
        pointer_out = c.POINTER(_POINTER)
        dword_out = c.POINTER(_DWORD)
        bool_out = c.POINTER(_BOOL)
        signatures = (
            (self._kernel.GetCurrentProcess, [], _POINTER),
            (self._kernel.GetCurrentThread, [], _POINTER),
            (self._kernel.GetLastError, [], _DWORD),
            (self._kernel.CloseHandle, [_POINTER], _BOOL),
            (self._kernel.LocalFree, [_POINTER], _POINTER),
            (self._api.OpenProcessToken, [_POINTER, _DWORD, pointer_out], _BOOL),
            (self._api.OpenThreadToken, [_POINTER, _DWORD, _BOOL, pointer_out], _BOOL),
            (
                self._api.GetTokenInformation,
                [_POINTER, c.c_int32, _POINTER, _DWORD, dword_out],
                _BOOL,
            ),
            (self._api.IsValidSid, [_POINTER], _BOOL),
            (self._api.GetLengthSid, [_POINTER], _DWORD),
            (self._api.ConvertSidToStringSidW, [_POINTER, pointer_out], _BOOL),
            (
                self._api.ConvertStringSecurityDescriptorToSecurityDescriptorW,
                [c.c_wchar_p, _DWORD, pointer_out, dword_out],
                _BOOL,
            ),
            (
                self._api.GetSecurityInfo,
                [
                    _POINTER,
                    c.c_int32,
                    _DWORD,
                    pointer_out,
                    pointer_out,
                    pointer_out,
                    pointer_out,
                    pointer_out,
                ],
                _DWORD,
            ),
            (
                self._api.GetSecurityDescriptorControl,
                [_POINTER, c.POINTER(_WORD), dword_out],
                _BOOL,
            ),
            (self._api.GetAce, [_POINTER, _DWORD, pointer_out], _BOOL),
            (
                self._api.GetSecurityDescriptorDacl,
                [_POINTER, bool_out, pointer_out, bool_out],
                _BOOL,
            ),
            (
                self._api.SetSecurityInfo,
                [_POINTER, c.c_int32, _DWORD, _POINTER, _POINTER, _POINTER, _POINTER],
                _DWORD,
            ),
        )
        for function, arguments, result in signatures:
            function.argtypes = arguments
            function.restype = result

    def _process_user(self) -> str:
        self._require_process_principal()
        token = _POINTER()
        if not self._api.OpenProcessToken(self._kernel.GetCurrentProcess(), 0x0008, c.byref(token)):
            raise _failure()
        try:
            required = _DWORD()
            self._api.GetTokenInformation(token, 1, None, 0, c.byref(required))
            if not c.sizeof(_TokenUser) <= required.value <= _MAX_TOKEN_BYTES:
                raise _failure()
            buffer = c.create_string_buffer(required.value)
            if not self._api.GetTokenInformation(token, 1, buffer, len(buffer), c.byref(required)):
                raise _failure()
            if not c.sizeof(_TokenUser) <= required.value <= len(buffer):
                raise _failure()
            token_user = _TokenUser.from_buffer(buffer)
            lower = c.addressof(buffer)
            if not token_user.sid or not lower <= token_user.sid <= lower + required.value - 8:
                raise _failure()
            sid_size = self._sid_size(token_user.sid)
            if token_user.sid + sid_size > lower + required.value:
                raise _failure()
            return self._sid_text(token_user.sid)
        finally:
            if not self._kernel.CloseHandle(token):
                raise _failure()

    def _require_process_principal(self) -> None:
        # The supported owner is the process user, never an impersonated thread.
        token = _POINTER()
        if self._api.OpenThreadToken(self._kernel.GetCurrentThread(), 0x0008, True, c.byref(token)):
            try:
                raise _failure()
            finally:
                if not self._kernel.CloseHandle(token):
                    raise _failure()
        if self._kernel.GetLastError() != 1008:  # ERROR_NO_TOKEN
            raise _failure()

    def _sid_size(self, pointer: int | _POINTER) -> int:
        if not pointer or not self._api.IsValidSid(pointer):
            raise _failure()
        size = self._api.GetLengthSid(pointer)
        if not 8 <= size <= 68:
            raise _failure()
        return size

    def _sid_text(self, pointer: int | _POINTER) -> str:
        self._sid_size(pointer)
        text = _POINTER()
        if not self._api.ConvertSidToStringSidW(pointer, c.byref(text)) or not text.value:
            raise _failure()
        try:
            return c.wstring_at(text)
        finally:
            if self._kernel.LocalFree(text):
                raise _failure()

    def descriptor(self, access: str) -> _OwnedDescriptor:
        if access not in _ACCESS:
            raise _failure()
        mask = _ACCESS[access]
        sddl = f"O:{self._user}D:P(A;;0x{mask:x};;;{self._user})(A;;0x{mask:x};;;BA)"
        pointer = _POINTER()
        if (
            not self._api.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl, 1, c.byref(pointer), None
            )
            or not pointer.value
        ):
            raise _failure()
        return _OwnedDescriptor(pointer, self._kernel.LocalFree)

    def inspect(self, handle: int) -> str:
        return self.private_access(self.describe(handle))

    def private_access(self, facts: WindowsSecurityFacts) -> str:
        return _validated_access(
            owner=facts.owner, user=self._user, control=facts.control, entries=facts.entries
        )

    def describe(self, handle: int) -> WindowsSecurityFacts:
        """Read basic allow/deny ACEs without authorizing a private or shared use."""
        owner, dacl, descriptor = _POINTER(), _POINTER(), _POINTER()
        code = self._api.GetSecurityInfo(
            handle,
            _SE_FILE_OBJECT,
            _OWNER_INFORMATION | _DACL_INFORMATION,
            c.byref(owner),
            None,
            c.byref(dacl),
            None,
            c.byref(descriptor),
        )
        if code:
            raise _failure(code)
        try:
            if not descriptor.value or not owner.value or not dacl.value:
                raise _failure()
            control, revision = _WORD(), _DWORD()
            if (
                not self._api.GetSecurityDescriptorControl(
                    descriptor, c.byref(control), c.byref(revision)
                )
                or revision.value != 1
            ):
                raise _failure()
            acl = _Acl.from_address(dacl.value)
            if acl.revision != 2 or not 1 <= acl.count <= 64 or not 24 <= acl.size <= 65535:
                raise _failure()
            entries = []
            for index in range(acl.count):
                pointer = _POINTER()
                if not self._api.GetAce(dacl, index, c.byref(pointer)) or not pointer.value:
                    raise _failure()
                if not dacl.value + 8 <= pointer.value <= dacl.value + acl.size - 16:
                    raise _failure()
                ace = _AllowAce.from_address(pointer.value)
                if ace.kind not in {0, 1} or ace.flags & ~0x1F or ace.size < 16:
                    raise _failure()
                if pointer.value + ace.size > dacl.value + acl.size:
                    raise _failure()
                sid_pointer = pointer.value + c.sizeof(_AllowAce)
                if ace.size != c.sizeof(_AllowAce) + self._sid_size(sid_pointer):
                    raise _failure()
                entries.append((self._sid_text(sid_pointer), ace.mask, ace.kind, ace.flags))
            return WindowsSecurityFacts(
                owner=self._sid_text(owner), control=control.value, entries=tuple(entries)
            )
        finally:
            if descriptor.value and self._kernel.LocalFree(descriptor):
                raise _failure()

    def seal(self, handle: int, access: str) -> None:
        if access not in {"read", "execute"}:
            raise _failure()
        with self.descriptor(access) as descriptor:
            present, defaulted, dacl = _BOOL(), _BOOL(), _POINTER()
            if (
                not self._api.GetSecurityDescriptorDacl(
                    descriptor.pointer, c.byref(present), c.byref(dacl), c.byref(defaulted)
                )
                or not present.value
                or not dacl.value
                or defaulted.value
            ):
                raise _failure()
            code = self._api.SetSecurityInfo(
                handle,
                _SE_FILE_OBJECT,
                _DACL_INFORMATION | _PROTECTED_DACL_INFORMATION,
                None,
                None,
                dacl,
                None,
            )
            if code:
                raise _failure(code)
        if self.inspect(handle) != access:
            raise _failure()
