"""Independent native Windows facts for the ordinary-current-user profile.

Reading host facts does not admit a provider or enable computer execution.
No DLL is loaded at import, and neither environment nor provider claims supply
principal, operating-system, or architecture evidence.
"""

from __future__ import annotations

import ctypes as c
import hashlib
import json
import sys
from contextlib import contextmanager

from .host import (
    COMPUTER_HOST_FACTS_UNAVAILABLE_REASON,
    ComputerHostFacts,
    ComputerHostFactsUnavailable,
)

_DWORD = c.c_uint32
_WORD = c.c_uint16
_HANDLE = c.c_void_p
_BOOL = c.c_int32
_MAX_TOKEN_BYTES = 65_536
_MAX_TOKEN_ENTRIES = 256
_ADMINISTRATORS = "S-1-5-32-544"
_INTERACTIVE = "S-1-5-4"
_NONINTERACTIVE_GROUPS = frozenset(("S-1-5-2", "S-1-5-3", "S-1-5-6"))
_GROUP_ENABLED = 0x04
_GROUP_DENY_ONLY = 0x10
_GROUP_MANDATORY = 0x01
# An ordinary desktop token may carry these ambient user privileges. Reject
# additional authority even when currently disabled: its holder can enable it.
_ORDINARY_PRIVILEGES = frozenset(
    (
        "SeChangeNotifyPrivilege",
        "SeShutdownPrivilege",
        "SeUndockPrivilege",
        "SeIncreaseWorkingSetPrivilege",
        "SeTimeZonePrivilege",
    )
)


class _Version(c.Structure):
    _fields_ = [
        ("size", _DWORD),
        ("major", _DWORD),
        ("minor", _DWORD),
        ("build", _DWORD),
        ("platform", _DWORD),
        ("service_pack", _WORD * 128),
        ("service_pack_major", _WORD),
        ("service_pack_minor", _WORD),
        ("suite", _WORD),
        ("product_type", c.c_uint8),
        ("reserved", c.c_uint8),
    ]


class _Luid(c.Structure):
    _fields_ = [("low", _DWORD), ("high", c.c_int32)]


class _TokenStatistics(c.Structure):
    _fields_ = [
        ("token_id", _Luid),
        ("authentication_id", _Luid),
        ("expiration", c.c_int64),
        ("token_type", c.c_int32),
        ("impersonation_level", c.c_int32),
        ("dynamic_charged", _DWORD),
        ("dynamic_available", _DWORD),
        ("group_count", _DWORD),
        ("privilege_count", _DWORD),
        ("modified_id", _Luid),
    ]


class _SidAttributes(c.Structure):
    _fields_ = [("sid", _HANDLE), ("attributes", _DWORD)]


class _Groups(c.Structure):
    _fields_ = [("count", _DWORD), ("first", _SidAttributes)]


class _Privilege(c.Structure):
    _fields_ = [("luid", _Luid), ("attributes", _DWORD)]


class _Privileges(c.Structure):
    _fields_ = [("count", _DWORD), ("first", _Privilege)]


def _unavailable() -> ComputerHostFactsUnavailable:
    return ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)


def resolve_local_windows_computer_host_facts() -> ComputerHostFacts:
    """Snapshot one stable, non-elevated process token and native OS identity."""
    try:
        if sys.platform != "win32":
            raise _unavailable()
        api = _WindowsHostApi()
        before = api.principal()
        release, build, architecture = api.platform()
        if before != api.principal():
            raise _unavailable()
        canonical = json.dumps(
            {"domain": "computer.host.windows.principal.v1", **before[1]},
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii")
        return ComputerHostFacts(
            platform_family="windows",
            platform_release=release,
            platform_build=build,
            architecture=architecture,
            host_principal_revision="sha256:" + hashlib.sha256(canonical).hexdigest(),
        )
    except Exception:
        pass
    # Discard native exception context, including potentially private OS text.
    raise _unavailable() from None


def is_local_windows_filtered_administrator() -> bool:
    """Observe the interactive filtered role for onboarding's optional Basic profile."""
    if sys.platform != "win32":
        return False
    try:
        api = _WindowsHostApi()
        observed = api._filtered_administrator_snapshot()
        api.platform()
        return observed == api._filtered_administrator_snapshot()
    except Exception:
        return False


def _sid(buffer: c.Array, pointer: int | None) -> str:
    """Decode only a SID fully contained in the returned bounded token buffer."""
    lower = c.addressof(buffer)
    upper = lower + len(buffer)
    if not pointer or not lower <= pointer <= upper - 8:
        raise _unavailable()
    header = c.string_at(pointer, 8)
    revision, count = header[0], header[1]
    if revision != 1 or count > 15 or pointer + 8 + 4 * count > upper:
        raise _unavailable()
    authority = int.from_bytes(header[2:8], "big")
    values = c.string_at(pointer + 8, 4 * count)
    subauthorities = [
        str(int.from_bytes(values[i : i + 4], "little")) for i in range(0, len(values), 4)
    ]
    return "-".join(("S", str(revision), str(authority), *subauthorities))


def _entry_count(buffer: c.Array, offset: int, entry_size: int) -> int:
    if len(buffer) < c.sizeof(_DWORD):
        raise _unavailable()
    count = _DWORD.from_buffer(buffer).value
    if count == 0:
        return 0
    if count > _MAX_TOKEN_ENTRIES or offset + count * entry_size > len(buffer):
        raise _unavailable()
    return count


def _groups(buffer: c.Array) -> tuple[tuple[str, int], ...]:
    offset, size = _Groups.first.offset, c.sizeof(_SidAttributes)
    count = _entry_count(buffer, offset, size)
    values = []
    for index in range(count):
        entry = _SidAttributes.from_buffer(buffer, offset + index * size)
        values.append((_sid(buffer, entry.sid), entry.attributes))
    if len({sid for sid, _ in values}) != len(values):
        raise _unavailable()
    return tuple(sorted(values))


def _privileges(buffer: c.Array) -> tuple[tuple[int, int, int], ...]:
    offset, size = _Privileges.first.offset, c.sizeof(_Privilege)
    count = _entry_count(buffer, offset, size)
    values = []
    for index in range(count):
        entry = _Privilege.from_buffer(buffer, offset + index * size)
        values.append((entry.luid.high, entry.luid.low, entry.attributes))
    if len({(high, low) for high, low, _ in values}) != len(values):
        raise _unavailable()
    return tuple(sorted(values))


class _WindowsHostApi:
    def __init__(self) -> None:
        if sys.platform != "win32" or c.sizeof(_HANDLE) != 8:
            raise _unavailable()
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        self.security = c.WinDLL("advapi32", use_last_error=True)
        self.nt = c.WinDLL("ntdll", use_last_error=True)
        signatures = (
            (self.kernel.GetCurrentProcess, [], _HANDLE),
            (self.kernel.GetCurrentThread, [], _HANDLE),
            (self.kernel.CloseHandle, [_HANDLE], _BOOL),
            (self.kernel.GetLastError, [], _DWORD),
            (self.kernel.IsWow64Process2, [_HANDLE, c.POINTER(_WORD), c.POINTER(_WORD)], _BOOL),
            (self.security.OpenProcessToken, [_HANDLE, _DWORD, c.POINTER(_HANDLE)], _BOOL),
            (self.security.OpenThreadToken, [_HANDLE, _DWORD, _BOOL, c.POINTER(_HANDLE)], _BOOL),
            (
                self.security.GetTokenInformation,
                [_HANDLE, c.c_int32, _HANDLE, _DWORD, c.POINTER(_DWORD)],
                _BOOL,
            ),
            (
                self.security.LookupPrivilegeNameW,
                [c.c_wchar_p, c.POINTER(_Luid), c.c_wchar_p, c.POINTER(_DWORD)],
                _BOOL,
            ),
            (self.nt.RtlGetVersion, [c.POINTER(_Version)], c.c_int32),
        )
        for function, arguments, result in signatures:
            function.argtypes, function.restype = arguments, result

    def platform(self) -> tuple[str, str, str]:
        version = _Version(size=c.sizeof(_Version))
        if self.nt.RtlGetVersion(c.byref(version)) != 0:
            raise _unavailable()
        process_machine, native_machine = _WORD(), _WORD()
        if not self.kernel.IsWow64Process2(
            self.kernel.GetCurrentProcess(), c.byref(process_machine), c.byref(native_machine)
        ):
            raise _unavailable()
        architecture = {0x8664: "x86_64", 0xAA64: "arm64"}.get(native_machine.value)
        if (
            version.platform != 2
            or version.major < 10
            or version.product_type not in (1, 3)
            or process_machine.value != 0
            or architecture is None
        ):
            raise _unavailable()
        return (
            f"{version.major}.{version.minor}.{version.build}",
            f"nt.{version.build}.product.{version.product_type}",
            architecture,
        )

    def _no_impersonation(self) -> None:
        token = _HANDLE()
        if self.security.OpenThreadToken(self.kernel.GetCurrentThread(), 0x0008, 1, c.byref(token)):
            self.kernel.CloseHandle(token)
            raise _unavailable()
        if self.kernel.GetLastError() != 1008:  # ERROR_NO_TOKEN is the only proof.
            raise _unavailable()

    @contextmanager
    def _token(self):
        self._no_impersonation()
        token = _HANDLE()
        if not self.security.OpenProcessToken(
            self.kernel.GetCurrentProcess(), 0x0008, c.byref(token)
        ):
            raise _unavailable()
        try:
            yield token
            self._no_impersonation()
        finally:
            if not self.kernel.CloseHandle(token):
                raise _unavailable()

    def _information(self, token: _HANDLE, kind: int) -> c.Array:
        required = _DWORD()
        if self.security.GetTokenInformation(token, kind, None, 0, c.byref(required)):
            raise _unavailable()
        if self.kernel.GetLastError() != 122 or not 4 <= required.value <= _MAX_TOKEN_BYTES:
            raise _unavailable()
        buffer = c.create_string_buffer(required.value)
        if not self.security.GetTokenInformation(
            token, kind, buffer, len(buffer), c.byref(required)
        ):
            raise _unavailable()
        if required.value != len(buffer):
            raise _unavailable()
        return buffer

    def _number(self, token: _HANDLE, kind: int) -> int:
        # These information classes return exactly one DWORD. TokenElevation
        # rejects a zero-length size probe with ERROR_BAD_LENGTH on native NT;
        # query the known fixed layout directly and verify its returned size.
        value, returned = _DWORD(), _DWORD()
        if not self.security.GetTokenInformation(
            token, kind, c.byref(value), c.sizeof(value), c.byref(returned)
        ) or returned.value != c.sizeof(value):
            raise _unavailable()
        return value.value

    def _privilege_names(self, values: tuple[tuple[int, int, int], ...]):
        result = []
        for high, low, attributes in values:
            luid, length = _Luid(low=low, high=high), _DWORD(128)
            name = c.create_unicode_buffer(length.value)
            if (
                not self.security.LookupPrivilegeNameW(None, c.byref(luid), name, c.byref(length))
                or not 0 < length.value < len(name)
                or len(name.value) != length.value
                or name.value not in _ORDINARY_PRIVILEGES
            ):
                raise _unavailable()
            result.append((name.value, attributes))
        if len({name for name, _ in result}) != len(result):
            raise _unavailable()
        return tuple(sorted(result))

    def principal(self) -> tuple[bytes, dict[str, object]]:
        snapshot = self._principal_snapshot()
        elevation_type, statistics, principal = snapshot
        if elevation_type == 1 and _ADMINISTRATORS not in dict(principal["groups"]):
            return statistics, principal
        return self._require_filtered_administrator(snapshot)

    def _filtered_administrator_snapshot(self) -> tuple[bytes, dict[str, object]]:
        return self._require_filtered_administrator(self._principal_snapshot())

    @staticmethod
    def _require_filtered_administrator(snapshot) -> tuple[bytes, dict[str, object]]:
        elevation_type, statistics, principal = snapshot
        groups = dict(principal["groups"])
        interactive = groups.get(_INTERACTIVE, 0)
        if (
            elevation_type != 3  # TokenElevationTypeLimited
            or groups.get(_ADMINISTRATORS)
            not in (_GROUP_DENY_ONLY, _GROUP_DENY_ONLY | _GROUP_MANDATORY)
            or not interactive & _GROUP_ENABLED
            or interactive & _GROUP_DENY_ONLY
            or _NONINTERACTIVE_GROUPS.intersection(groups)
            or principal["session"] in (0, 0xFFFFFFFF)
            or principal["user"].startswith(("S-1-5-80-", "S-1-5-82-"))
        ):
            raise _unavailable()
        # TOKEN_STATISTICS binds the token ID and modification ID across both observations.
        return statistics, principal

    def _principal_snapshot(self) -> tuple[int, bytes, dict[str, object]]:
        with self._token() as token:
            before = bytes(self._information(token, 10))  # TOKEN_STATISTICS
            if len(before) != c.sizeof(_TokenStatistics):
                raise _unavailable()
            stats = _TokenStatistics.from_buffer_copy(before)
            user = self._information(token, 1)
            integrity = self._information(token, 25)
            if min(len(user), len(integrity)) < c.sizeof(_SidAttributes):
                raise _unavailable()
            user_sid = _sid(user, _SidAttributes.from_buffer(user).sid)
            integrity_sid = _sid(integrity, _SidAttributes.from_buffer(integrity).sid)
            groups = _groups(self._information(token, 2))
            privileges = self._privilege_names(_privileges(self._information(token, 3)))
            elevation_type = self._number(token, 18)
            if (
                self._number(token, 8) != 1
                or self._number(token, 20) != 0
                or self._number(token, 29) != 0
                or integrity_sid != "S-1-16-8192"
                or user_sid in ("S-1-5-18", "S-1-5-19", "S-1-5-20", _ADMINISTRATORS)
                or _groups(self._information(token, 11))
                or stats.token_type != 1
                or stats.group_count != len(groups)
                or stats.privilege_count != len(privileges)
            ):
                raise _unavailable()
            session = self._number(token, 12)
            if before != bytes(self._information(token, 10)):
                raise _unavailable()
            return (
                elevation_type,
                before,
                {
                    "user": user_sid,
                    "integrity": integrity_sid,
                    "groups": groups,
                    "privileges": privileges,
                    "session": session,
                },
            )
