"""Bounded native token decoding and ordinary-user Windows host evidence."""

from __future__ import annotations

import ctypes as c
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.computer import host
from branespace.app.runtime.computer import windows_host as windows
from branespace.app.runtime.web_shell.runtime_support import host_architecture
from tests.support.computer.supervision.windows_machine import (
    executable_header,
    windows_machine_api,
)


def _sid_bytes(*subauthorities: int, authority: int = 5) -> bytes:
    return (
        bytes((1, len(subauthorities)))
        + authority.to_bytes(6, "big")
        + b"".join(value.to_bytes(4, "little") for value in subauthorities)
    )


def _sid_record(raw: bytes) -> c.Array:
    offset = c.sizeof(windows._SidAttributes)
    buffer = c.create_string_buffer(offset + len(raw))
    windows._SidAttributes.from_buffer(buffer).sid = c.addressof(buffer) + offset
    c.memmove(c.addressof(buffer) + offset, raw, len(raw))
    return buffer


def _group_records(values: tuple[tuple[bytes, int], ...]) -> c.Array:
    offset, size = windows._Groups.first.offset, c.sizeof(windows._SidAttributes)
    tail = offset + size * len(values)
    buffer = c.create_string_buffer(tail + sum(len(sid) for sid, _ in values))
    windows._DWORD.from_buffer(buffer).value = len(values)
    for index, (sid, attributes) in enumerate(values):
        entry = windows._SidAttributes.from_buffer(buffer, offset + size * index)
        entry.sid, entry.attributes = c.addressof(buffer) + tail, attributes
        c.memmove(entry.sid, sid, len(sid))
        tail += len(sid)
    return buffer


class WindowsComputerHostFactsTests(unittest.TestCase):
    def test_fixed_width_abi_and_empty_restricted_sid_array(self):
        self.assertEqual(c.sizeof(windows._Version), 284)
        self.assertEqual(c.sizeof(windows._TokenStatistics), 56)
        self.assertEqual(c.sizeof(windows._Privilege), 12)
        self.assertEqual(windows._groups(c.create_string_buffer(4)), ())
        if c.sizeof(c.c_void_p) == 8:
            self.assertEqual(c.sizeof(windows._SidAttributes), 16)
            self.assertEqual(windows._Groups.first.offset, 8)

    def test_sid_pointer_and_count_must_remain_inside_the_native_buffer(self):
        buffer = _sid_record(_sid_bytes(21, 111, 1001))
        pointer = windows._SidAttributes.from_buffer(buffer).sid
        self.assertEqual(windows._sid(buffer, pointer), "S-1-5-21-111-1001")
        for invalid in (None, c.addressof(buffer) - 1, c.addressof(buffer) + len(buffer) - 7):
            with (
                self.subTest(pointer=invalid),
                self.assertRaises(host.ComputerHostFactsUnavailable),
            ):
                windows._sid(buffer, invalid)
        c.c_uint8.from_address(pointer + 1).value = 16
        with self.assertRaises(host.ComputerHostFactsUnavailable):
            windows._sid(buffer, pointer)

    def test_group_sorting_duplicates_and_array_overflow(self):
        a, b = (_sid_bytes(32, 545), 7), (_sid_bytes(11), 7)
        self.assertEqual(
            windows._groups(_group_records((a, b))), windows._groups(_group_records((b, a)))
        )
        with self.assertRaises(host.ComputerHostFactsUnavailable):
            windows._groups(_group_records((a, a)))
        for count in (1, 257, 0xFFFFFFFF):
            short = c.create_string_buffer(4)
            windows._DWORD.from_buffer(short).value = count
            with self.subTest(count=count), self.assertRaises(host.ComputerHostFactsUnavailable):
                windows._groups(short)

    def test_dispatch_binds_principal_without_exposing_its_native_fields(self):
        api = Mock()
        principal = {"user": "private-user", "groups": (("group", 7),)}
        api.principal.side_effect = [(token, principal) for token in (b"A", b"A", b"B", b"B")]
        api.platform.return_value = ("10.0.26100", "nt.26100.product.3", "x86_64")
        with (
            patch.object(host, "sys", SimpleNamespace(platform="win32")),
            patch.object(windows, "sys", SimpleNamespace(platform="win32")),
            patch.object(windows, "_WindowsHostApi", return_value=api),
        ):
            first = host.resolve_local_computer_host_facts()
            second = host.resolve_local_computer_host_facts()
        self.assertEqual(first.platform_family, "windows")
        self.assertEqual(first.platform_release, "10.0.26100")
        self.assertEqual(first.host_principal_revision, second.host_principal_revision)
        self.assertRegex(first.host_principal_revision, r"^sha256:[a-f0-9]{64}$")
        self.assertEqual(repr(first), "<trusted computer host facts>")

    def test_drift_and_native_errors_have_content_free_diagnostics(self):
        for principals in (
            ((b"A", {"user": "one"}), (b"A", {"user": "two"})),
            ((b"A", {"user": "same"}), (b"B", {"user": "same"})),
            OSError("private SID/path"),
        ):
            api = Mock()
            api.principal.side_effect = principals
            api.platform.return_value = ("10.0.26100", "nt.26100.product.3", "x86_64")
            with (
                patch.object(windows, "sys", SimpleNamespace(platform="win32")),
                patch.object(windows, "_WindowsHostApi", return_value=api),
                self.assertRaises(host.ComputerHostFactsUnavailable) as caught,
            ):
                windows.resolve_local_windows_computer_host_facts()
            self.assertEqual(str(caught.exception), host.COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
            self.assertIsNone(caught.exception.__context__)

    def test_platform_uses_native_version_and_rejects_emulation(self):
        api = windows._WindowsHostApi.__new__(windows._WindowsHostApi)
        facts = {"product": 3, "machine": 0x8664, "emulated": 0}

        def version(target):
            target._obj.major, target._obj.minor, target._obj.build = 10, 0, 26100
            target._obj.platform, target._obj.product_type = 2, facts["product"]
            return 0

        api.nt = SimpleNamespace(RtlGetVersion=Mock(side_effect=version))
        api.kernel = windows_machine_api()
        with patch("sysconfig.get_platform", return_value="win-amd64"):
            self.assertEqual(api.platform(), ("10.0.26100", "nt.26100.product.3", "x86_64"))
        facts["machine"] = 0xAA64
        api.kernel = windows_machine_api(native=0xAA64)
        with patch("sysconfig.get_platform", return_value="win-arm64"):
            self.assertEqual(api.platform()[-1], "arm64")
            for field, value in (("machine", 0), ("emulated", 0x8664), ("product", 2)):
                previous = facts[field]
                facts[field] = value
                api.kernel = windows_machine_api(native=facts["machine"], process=facts["emulated"])
                with (
                    self.subTest(field=field),
                    self.assertRaises(host.ComputerHostFactsUnavailable),
                ):
                    api.platform()
                facts[field] = previous

    def test_shell_and_computer_require_native_executable_and_interpreter(self):
        api = windows._WindowsHostApi.__new__(windows._WindowsHostApi)

        def version(result):
            value = result._obj
            value.platform, value.product_type, value.major, value.build = 2, 1, 10, 26300
            return 0

        api.nt = SimpleNamespace(RtlGetVersion=Mock(side_effect=version))
        arm, x64 = 0xAA64, 0x8664
        for native, image, abi, shell, computer in (
            (arm, arm, "win-arm64", "ARM64", "arm64"),
            (x64, x64, "win-amd64", "AMD64", "x86_64"),
            (arm, x64, "win-amd64", "", None),  # Observed zero WOW machine under x64 emulation.
            (arm, x64, "win-arm64", "", None),
            (arm, arm, "win-amd64", "", None),
            (x64, arm, "win-amd64", "", None),
            (x64, x64, "win32", "", None),
            (arm, 0xA641, "win-arm64", "", None),  # ARM64EC hybrid.
        ):
            api.kernel = windows_machine_api(native=native, image=executable_header(image))
            with (
                self.subTest(native=native, image=image, abi=abi),
                patch("sys.platform", "win32"),
                patch("ctypes.WinDLL", return_value=api.kernel, create=True),
                patch("sysconfig.get_platform", return_value=abi),
            ):
                self.assertEqual(host_architecture(), shell)
                if computer:
                    self.assertEqual(api.platform()[2], computer)
                else:
                    with self.assertRaises(host.ComputerHostFactsUnavailable):
                        api.platform()
                filtered, _, _ = self._filtered_api()
                del filtered.platform  # Exercise the real check after inspecting the limited token.
                filtered.kernel, filtered.nt = api.kernel, api.nt
                self.assertIs(self._observe_filtered(filtered), bool(computer))

    def test_native_architecture_requires_complete_mapped_executable_headers(self):
        image = executable_header(0xAA64)
        invalid = [image[:63], image[:154]]
        for offset, replacement in (
            (0, b"XX"),
            (60, b"\xff" * 4),
            (60, bytes(4)),
            (128, b"COFF"),
            (134, bytes(2)),
            (148, b"\xe0\0"),
            (150, bytes(2)),
            (150, b"\x02\x20"),
            (152, b"\x0b\x01"),
        ):
            damaged = image.copy()
            damaged[offset : offset + len(replacement)] = replacement
            invalid.append(damaged)
        for index, damaged in enumerate(invalid):
            with (
                self.subTest(case=index),
                patch("sys.platform", "win32"),
                patch("sysconfig.get_platform", return_value="win-arm64"),
                patch(
                    "ctypes.WinDLL",
                    return_value=windows_machine_api(native=0xAA64, image=damaged),
                    create=True,
                ),
            ):
                self.assertEqual(host_architecture(), "")
        for operation in (
            "GetCurrentProcess",
            "GetModuleHandleW",
            "K32GetModuleInformation",
            "ReadProcessMemory",
        ):
            api = windows_machine_api(native=0xAA64)
            getattr(api, operation).side_effect = None
            getattr(api, operation).return_value = 0
            with (
                self.subTest(operation=operation),
                patch("sys.platform", "win32"),
                patch("sysconfig.get_platform", return_value="win-arm64"),
                patch("ctypes.WinDLL", return_value=api, create=True),
            ):
                self.assertEqual(host_architecture(), "")

    def _principal_api(self):
        api = windows._WindowsHostApi.__new__(windows._WindowsHostApi)
        numbers = {8: 1, 18: 1, 20: 0, 29: 0, 12: 1}
        stats = windows._TokenStatistics(token_type=1, group_count=1)
        buffers = {
            1: _sid_record(_sid_bytes(21, 111, 1001)),
            25: _sid_record(_sid_bytes(8192, authority=16)),
            2: _group_records(((_sid_bytes(32, 545), 7),)),
            3: c.create_string_buffer(4),
            11: c.create_string_buffer(4),
            10: c.create_string_buffer(bytes(stats), c.sizeof(stats)),
        }
        api._token = lambda: nullcontext(77)
        api._number = lambda token, kind: numbers[kind]
        api._information = lambda token, kind: buffers[kind]
        return api, numbers, buffers

    def _filtered_api(self, groups=None):
        api, numbers, buffers = self._principal_api()
        if groups is None:
            groups = ((_sid_bytes(32, 544), 0x10), (_sid_bytes(4), 7))
        numbers[18] = 3
        buffers[2] = _group_records(groups)
        windows._TokenStatistics.from_buffer(buffers[10]).group_count = len(groups)
        api.platform = Mock(return_value=("10.0.22631", "nt.22631.product.1", "x86_64"))
        return api, numbers, buffers

    def _observe_filtered(self, api):
        with (
            patch.object(windows, "sys", SimpleNamespace(platform="win32")),
            patch.object(windows, "_WindowsHostApi", return_value=api),
        ):
            return windows.is_local_windows_filtered_administrator()

    def test_interactive_filtered_administrator_is_admitted_as_the_ordinary_user(self):
        for attributes in (0x10, 0x11):
            with self.subTest(attributes=attributes):
                api, _, _ = self._filtered_api(
                    ((_sid_bytes(32, 544), attributes), (_sid_bytes(4), 7))
                )
                self.assertIs(self._observe_filtered(api), True)
                self.assertEqual(api.principal()[1]["user"], "S-1-5-21-111-1001")
        ordinary, _, _ = self._principal_api()
        self.assertIn("user", ordinary.principal()[1])
        self.assertIs(self._observe_filtered(ordinary), False)

    def test_filtered_role_needs_deny_only_membership_and_an_interactive_user(self):
        admin, interactive = _sid_bytes(32, 544), _sid_bytes(4)
        for groups in (
            ((interactive, 7),),
            ((admin, 7), (interactive, 7)),
            ((admin, 0), (interactive, 7)),
            ((admin, 0x14), (interactive, 7)),
            ((admin, 0x18), (interactive, 7)),
            ((admin, 0x10),),
            ((admin, 0x10), (interactive, 0x10)),
            ((admin, 0x10), (interactive, 7), (_sid_bytes(6), 7)),
            ((admin, 0x10), (interactive, 7), (_sid_bytes(3), 7)),
            ((admin, 0x10), (interactive, 7), (_sid_bytes(2), 7)),
        ):
            with self.subTest(groups=groups):
                api, _, _ = self._filtered_api(groups)
                self.assertIs(self._observe_filtered(api), False)
                with self.assertRaises(host.ComputerHostFactsUnavailable):
                    api.principal()

    def test_filtered_role_refuses_elevation_non_ordinary_and_incomplete_tokens(self):
        for kind, value in (
            (18, 1),
            (18, 2),
            (18, 0),
            (20, 1),
            (8, 2),
            (29, 1),
            (12, 0),
            (12, 0xFFFFFFFF),
        ):
            api, numbers, _ = self._filtered_api()
            numbers[kind] = value
            with self.subTest(kind=kind, value=value):
                self.assertIs(self._observe_filtered(api), False)
                with self.assertRaises(host.ComputerHostFactsUnavailable):
                    api.principal()
        for kind, value in (
            (1, _sid_record(_sid_bytes(18))),
            (1, _sid_record(_sid_bytes(19))),
            (1, _sid_record(_sid_bytes(20))),
            (1, _sid_record(_sid_bytes(80, 1))),
            (1, _sid_record(_sid_bytes(82, 1))),
            (25, _sid_record(_sid_bytes(12288, authority=16))),
            (11, _group_records(((_sid_bytes(12), 7),))),
            (10, c.create_string_buffer(4)),
        ):
            api, _, buffers = self._filtered_api()
            buffers[kind] = value
            with self.subTest(kind=kind):
                self.assertIs(self._observe_filtered(api), False)
                with self.assertRaises(host.ComputerHostFactsUnavailable):
                    api.principal()
        api, _, _ = self._filtered_api()
        api._privilege_names = Mock(side_effect=host.ComputerHostFactsUnavailable("uninspectable"))
        self.assertIs(self._observe_filtered(api), False)

    def test_filtered_role_refuses_token_drift_unreadable_platform_and_other_os(self):
        api, _, buffers = self._filtered_api()
        api.platform.side_effect = lambda: setattr(
            windows._TokenStatistics.from_buffer(buffers[10]).modified_id, "low", 1
        )
        self.assertIs(self._observe_filtered(api), False)
        api.platform.side_effect = OSError("private native diagnostic")
        self.assertIs(self._observe_filtered(api), False)
        with (
            patch.object(windows, "sys", SimpleNamespace(platform="linux")),
            patch.object(windows, "_WindowsHostApi") as native,
        ):
            self.assertIs(windows.is_local_windows_filtered_administrator(), False)
            native.assert_not_called()

    def test_primary_medium_token_required_without_elevation_or_app_container(self):
        api, numbers, _ = self._principal_api()
        self.assertEqual(api.principal()[1]["user"], "S-1-5-21-111-1001")
        for kind, value in ((8, 2), (18, 2), (18, 3), (20, 1), (29, 1)):
            original = numbers[kind]
            numbers[kind] = value
            with (
                self.subTest(kind=kind, value=value),
                self.assertRaises(host.ComputerHostFactsUnavailable),
            ):
                api.principal()
            numbers[kind] = original

    def test_admin_service_restricted_and_high_integrity_tokens_are_rejected(self):
        api, _, buffers = self._principal_api()
        for kind, buffer in (
            (1, _sid_record(_sid_bytes(18))),
            (25, _sid_record(_sid_bytes(12288, authority=16))),
            (2, _group_records(((_sid_bytes(32, 544), 0x10),))),
            (11, _group_records(((_sid_bytes(12), 7),))),
            (10, c.create_string_buffer(4)),
        ):
            previous = buffers[kind]
            buffers[kind] = buffer
            with self.subTest(kind=kind), self.assertRaises(host.ComputerHostFactsUnavailable):
                api.principal()
            buffers[kind] = previous

    def test_only_error_no_token_proves_no_thread_impersonation(self):
        api = windows._WindowsHostApi.__new__(windows._WindowsHostApi)
        api.kernel = Mock()
        api.security = Mock()
        api.security.OpenThreadToken.return_value = False
        api.kernel.GetLastError.return_value = 1008
        api._no_impersonation()
        api.kernel.GetLastError.return_value = 5
        with self.assertRaises(host.ComputerHostFactsUnavailable):
            api._no_impersonation()
        api.security.OpenThreadToken.return_value = True
        with self.assertRaises(host.ComputerHostFactsUnavailable):
            api._no_impersonation()
        api.kernel.CloseHandle.assert_called_once()

    def test_privileged_token_cannot_be_admitted_by_disabling_its_privileges(self):
        api = windows._WindowsHostApi.__new__(windows._WindowsHostApi)
        privilege = {"name": "SeChangeNotifyPrivilege"}

        def lookup(system, luid, name, length):
            self.assertIsNone(system)
            name.value = privilege["name"]
            length._obj.value = len(name.value)
            return True

        api.security = SimpleNamespace(LookupPrivilegeNameW=Mock(side_effect=lookup))
        self.assertEqual(api._privilege_names(((0, 23, 3),)), (("SeChangeNotifyPrivilege", 3),))
        for name in ("SeDebugPrivilege", "SeImpersonatePrivilege", "UnknownPrivilege"):
            privilege["name"] = name
            for attributes in (0, 2):
                with (
                    self.subTest(name=name, attributes=attributes),
                    self.assertRaises(host.ComputerHostFactsUnavailable),
                ):
                    api._privilege_names(((0, 23, attributes),))

    def test_native_buffer_size_is_bounded_and_cannot_change_between_queries(self):
        api = windows._WindowsHostApi.__new__(windows._WindowsHostApi)
        config = {"initial": 16, "returned": 16}

        def query(token, kind, buffer, size, required):
            required._obj.value = config["initial"] if buffer is None else config["returned"]
            return buffer is not None

        api.security = SimpleNamespace(GetTokenInformation=Mock(side_effect=query))
        api.kernel = SimpleNamespace(GetLastError=Mock(return_value=122))
        self.assertEqual(len(api._information(77, 1)), 16)
        for field, value in (("initial", 3), ("initial", 65537), ("returned", 17)):
            original = config[field]
            config[field] = value
            with self.subTest(field=field), self.assertRaises(host.ComputerHostFactsUnavailable):
                api._information(77, 1)
            config[field] = original

    def test_token_is_closed_when_reading_fails(self):
        api = windows._WindowsHostApi.__new__(windows._WindowsHostApi)
        api._no_impersonation = Mock()
        api.kernel, api.security = Mock(), Mock()
        with self.assertRaisesRegex(RuntimeError, "read failed"), api._token():
            raise RuntimeError("read failed")
        api.kernel.CloseHandle.assert_called_once()

    def test_fixed_size_token_fields_do_not_probe_with_an_empty_buffer(self):
        api = windows._WindowsHostApi.__new__(windows._WindowsHostApi)
        config = {"success": True, "returned": 4}

        def query(token, kind, buffer, size, returned):
            self.assertEqual((token, kind, size), (77, 20, 4))
            self.assertIsNotNone(buffer)
            buffer._obj.value = 0
            returned._obj.value = config["returned"]
            return config["success"]

        api.security = SimpleNamespace(GetTokenInformation=Mock(side_effect=query))
        self.assertEqual(api._number(77, 20), 0)
        api.security.GetTokenInformation.assert_called_once()
        for field, value in (("success", False), ("returned", 0), ("returned", 8)):
            previous = config[field]
            config[field] = value
            with self.subTest(field=field), self.assertRaises(host.ComputerHostFactsUnavailable):
                api._number(77, 20)
            config[field] = previous


@unittest.skipUnless(sys.platform == "win32", "requires an ordinary-user native Windows process")
class NativeWindowsComputerHostFactsTests(unittest.TestCase):
    def test_native_token_is_consistent_in_worker_thread(self):
        first = host.resolve_local_computer_host_facts()
        with ThreadPoolExecutor(max_workers=1) as executor:
            second = executor.submit(host.resolve_local_computer_host_facts).result(timeout=5)
        self.assertEqual(first.platform_family, "windows")
        self.assertEqual(first.host_principal_revision, second.host_principal_revision)
        self.assertRegex(first.platform_release, r"^10\.0\.\d+$")
        self.assertIn(first.architecture, ("x86_64", "arm64"))


if __name__ == "__main__":
    unittest.main()
