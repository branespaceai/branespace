"""Native API contract doubles; these are not Windows ACL conformance evidence."""

import ctypes as c
import struct
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.plugins import artifact_windows_security as security

_USER = "S-1-5-21-1001"
_ADMIN = "S-1-5-32-544"


class WindowsArtifactSecurityTests(unittest.TestCase):
    def setUp(self):
        names = [
            "OpenProcessToken",
            "OpenThreadToken",
            "GetTokenInformation",
            "IsValidSid",
            "GetLengthSid",
            "ConvertSidToStringSidW",
            "ConvertStringSecurityDescriptorToSecurityDescriptorW",
            "GetSecurityInfo",
            "GetSecurityDescriptorControl",
            "GetAce",
            "GetSecurityDescriptorDacl",
            "SetSecurityInfo",
        ]
        self.api = SimpleNamespace(**{name: Mock() for name in names})
        self.kernel = SimpleNamespace(
            GetCurrentProcess=Mock(return_value=-1),
            GetCurrentThread=Mock(return_value=-2),
            GetLastError=Mock(return_value=1008),
            CloseHandle=Mock(return_value=1),
            LocalFree=Mock(return_value=None),
        )
        with patch.object(security.WindowsArtifactSecurity, "_process_user", return_value=_USER):
            self.security = security.WindowsArtifactSecurity(self.kernel, self.api)
        self.api.OpenThreadToken.return_value = 0

    def test_closed_protected_access_and_tampered_dacls(self):
        for access, mask in security._ACCESS.items():
            entries = ((_USER, mask, 0, 0), (_ADMIN, mask, 0, 0))
            self.assertEqual(
                security._validated_access(
                    owner=_USER, user=_USER, control=0x1004, entries=entries
                ),
                access,
            )
            corruptions = (
                {"owner": _ADMIN},
                {"control": 4},
                {"control": 0x1000},
                {"entries": ()},
                {"entries": entries[:1]},
                {"entries": entries + ((_USER, mask, 0, 0),)},
                {"entries": ((_USER, mask, 0, 0), (_USER, mask, 0, 0))},
                {"entries": ((_USER, mask, 0, 0), ("S-1-1-0", mask, 0, 0))},
                {"entries": ((_USER, mask, 0, 0), (_ADMIN, mask, 0, 16))},
                {"entries": ((_USER, mask, 0, 0), (_ADMIN, mask, 1, 0))},
                {"entries": ((_USER, mask, 0, 0), (_ADMIN, mask | 2, 0, 0))},
            )
            for changes in corruptions:
                if access == "mutable" and changes == corruptions[-1]:
                    continue  # Mutable already includes the write-data bit.
                arguments = dict(owner=_USER, user=_USER, control=0x1004, entries=entries)
                arguments.update(changes)
                with self.subTest(access=access, changes=changes), self.assertRaises(OSError):
                    security._validated_access(**arguments)

    def test_fixed_width_native_types_and_owned_descriptor_cleanup(self):
        self.assertEqual(c.sizeof(security._DWORD), 4)
        self.assertEqual(c.sizeof(security._BOOL), 4)
        self.assertEqual(c.sizeof(security._Acl), 8)
        self.assertEqual(c.sizeof(security._AllowAce), 8)
        self.assertEqual(self.api.GetSecurityInfo.restype, c.c_uint32)
        descriptor = c.create_string_buffer(64)

        def convert(sddl, revision, pointer, size):
            self.assertEqual(sddl, f"O:{_USER}D:P(A;;0x120089;;;{_USER})(A;;0x120089;;;BA)")
            self.assertEqual(revision, 1)
            pointer._obj.value = c.addressof(descriptor)
            return 1

        self.api.ConvertStringSecurityDescriptorToSecurityDescriptorW.side_effect = convert
        with (
            self.assertRaisesRegex(RuntimeError, "fixture"),
            self.security.descriptor("read") as owned,
        ):
            self.assertEqual(owned.pointer.value, c.addressof(descriptor))
            raise RuntimeError("fixture")
        self.assertIsNone(owned.pointer.value)
        owned.close()
        self.kernel.LocalFree.assert_called_once()
        with self.assertRaises(OSError):
            self.security.descriptor("unknown")

    def test_handle_inspection_bounds_aces_and_frees_on_rejection(self):
        user_sid = struct.pack("BB6sII", 1, 2, b"\0\0\0\0\0\5", 21, 1001)
        admin_sid = struct.pack("BB6sII", 1, 2, b"\0\0\0\0\0\5", 32, 544)
        owner = c.create_string_buffer(user_sid)
        descriptor = c.create_string_buffer(64)
        acl_bytes = struct.pack("BBHHH", 2, 0, 56, 2, 0)
        for sid in (user_sid, admin_sid):
            acl_bytes += struct.pack("BBHI", 0, 0, 24, security._ACCESS["read"]) + sid
        acl = c.create_string_buffer(acl_bytes)
        strings = []

        def info(handle, kind, flags, owner_out, group, dacl_out, sacl, descriptor_out):
            self.assertEqual(handle, 77)
            self.assertEqual((kind, flags), (1, 5))
            owner_out._obj.value = c.addressof(owner)
            dacl_out._obj.value = c.addressof(acl)
            descriptor_out._obj.value = c.addressof(descriptor)
            return 0

        def control(pointer, control_out, revision_out):
            control_out._obj.value = 0x1004
            revision_out._obj.value = 1
            return 1

        def ace(pointer, index, result):
            result._obj.value = c.addressof(acl) + 8 + index * 24
            return 1

        def sid_text(pointer, result):
            sid = c.string_at(pointer, 16)
            value = c.create_unicode_buffer(_USER if sid == user_sid else _ADMIN)
            strings.append(value)
            result._obj.value = c.addressof(value)
            return 1

        self.api.GetSecurityInfo.side_effect = info
        self.api.GetSecurityDescriptorControl.side_effect = control
        self.api.GetAce.side_effect = ace
        self.api.IsValidSid.return_value = 1
        self.api.GetLengthSid.return_value = 16
        self.api.ConvertSidToStringSidW.side_effect = sid_text
        self.assertEqual(self.security.inspect(77), "read")
        # Mutation through the supplied native buffer must be rejected and freed.
        acl[9] = b"\x10"  # inherited first ACE
        self.kernel.LocalFree.reset_mock()
        with self.assertRaises(OSError):
            self.security.inspect(77)
        # The fact reader owns three SID strings before the private policy
        # rejects inheritance. Every allocation, including the descriptor, dies.
        self.assertEqual(
            [call.args[0].value for call in self.kernel.LocalFree.call_args_list],
            [c.addressof(value) for value in strings[-3:]] + [c.addressof(descriptor)],
        )
        acl[4:6] = struct.pack("H", 65)  # reject unbounded native ACE traversal
        self.kernel.LocalFree.reset_mock()
        with self.assertRaises(OSError):
            self.security.describe(77)
        self.kernel.LocalFree.assert_called_once()
        self.assertEqual(self.kernel.LocalFree.call_args.args[0].value, c.addressof(descriptor))

    def test_token_query_failure_is_sanitized_and_handle_closed(self):
        def opened(process, access, pointer):
            pointer._obj.value = 42
            return 1

        self.api.OpenProcessToken.side_effect = opened
        self.api.GetTokenInformation.return_value = 0
        with self.assertRaises(OSError) as caught:
            self.security._process_user()
        self.assertNotIn(_USER, str(caught.exception))
        self.assertEqual(self.kernel.CloseHandle.call_args.args[0].value, 42)

    def test_impersonation_and_indeterminate_thread_identity_are_rejected(self):
        self.security._require_process_principal()
        self.kernel.GetLastError.return_value = 5
        with self.assertRaises(OSError):
            self.security._require_process_principal()

        def impersonated(thread, access, as_self, pointer):
            self.assertEqual((thread, access, as_self), (-2, 8, True))
            pointer._obj.value = 81
            return 1

        self.api.OpenThreadToken.side_effect = impersonated
        with self.assertRaises(OSError):
            self.security._require_process_principal()
        self.api.OpenProcessToken.assert_not_called()
        self.assertEqual(self.kernel.CloseHandle.call_args.args[0].value, 81)

    def test_sealing_requires_protected_non_null_dacl_and_readback(self):
        pointer = c.c_void_p(123)
        owned = security._OwnedDescriptor(pointer, self.kernel.LocalFree)

        def dacl(descriptor, present, acl, defaulted):
            present._obj.value = 1
            acl._obj.value = 456
            defaulted._obj.value = 0
            return 1

        self.api.GetSecurityDescriptorDacl.side_effect = dacl
        self.api.SetSecurityInfo.return_value = 0
        with (
            patch.object(self.security, "descriptor", return_value=owned),
            patch.object(self.security, "inspect", return_value="mutable") as readback,
            self.assertRaises(OSError),
        ):
            self.security.seal(77, "read")
        self.assertEqual(self.api.SetSecurityInfo.call_args.args[:3], (77, 1, 0x80000004))
        readback.assert_called_once_with(77)
        self.assertIsNone(owned.pointer.value)
        with self.assertRaises(OSError):
            self.security.seal(77, "mutable")

    @unittest.skipUnless(sys.platform == "win32", "requires native Windows security APIs")
    def test_native_token_and_descriptor_abi(self):
        kernel = c.WinDLL("kernel32", use_last_error=True)
        api = c.WinDLL("advapi32", use_last_error=True)
        native = security.WindowsArtifactSecurity(kernel, api)
        for access in ("mutable", "read", "execute"):
            with native.descriptor(access) as descriptor:
                control, revision = c.c_uint16(), c.c_uint32()
                self.assertTrue(
                    api.GetSecurityDescriptorControl(
                        descriptor.pointer, c.byref(control), c.byref(revision)
                    )
                )
                self.assertEqual(revision.value, 1)
                self.assertEqual(control.value & 0x1004, 0x1004)


if __name__ == "__main__":
    unittest.main()
