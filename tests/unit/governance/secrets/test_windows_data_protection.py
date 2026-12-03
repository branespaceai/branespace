"""DPAPI ABI and ownership checks. Only the Windows-only test uses real DPAPI."""

import ctypes as c
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch
from uuid import UUID

from branespace.bootstrap.windows import data_protection as dp


class WindowsDataProtectionTests(unittest.TestCase):
    def setUp(self):
        self.crypt = Mock()
        self.kernel = Mock()
        self.kernel.LocalFree.return_value = None
        self.kernel.LocalSize.side_effect = lambda pointer: c.sizeof(self.output)
        dlls = {"crypt32.dll": self.crypt, "kernel32.dll": self.kernel}
        self.load = self.enterContext(
            patch.object(c, "WinDLL", side_effect=lambda name, **_: dlls[name], create=True)
        )
        self.dpapi = dp.WindowsDataProtection()

    def native_result(self, value, *, size=None, ok=1):
        self.output = c.create_string_buffer(value)

        def finish(source, description, entropy, reserved, prompt, flags, target):
            def read(blob):
                blob = c.cast(blob, c.POINTER(dp._Blob)).contents
                return c.string_at(blob.data, blob.size)

            self.received = read(source), description, read(entropy), reserved, prompt, flags
            result = c.cast(target, c.POINTER(dp._Blob)).contents
            result.size = len(value) if size is None else size
            result.data = c.addressof(self.output)
            return ok

        return finish

    def test_exact_binary_inputs_user_only_flags_and_wiped_buffers(self):
        for name, operation in (
            ("CryptProtectData", self.dpapi.protect),
            ("CryptUnprotectData", self.dpapi.unprotect),
        ):
            with self.subTest(name=name):
                native = getattr(self.crypt, name)
                native.side_effect = self.native_result(b"returned\0bytes")
                with patch.object(c, "memset", wraps=c.memset) as wipe:
                    self.assertEqual(operation(b"in\0put", b"ref\0scope"), b"returned\0bytes")
                self.assertEqual(self.received, (b"in\0put", None, b"ref\0scope", None, None, 1))
                self.assertEqual(len(native.argtypes), 7)
                self.assertIs(native.restype, c.c_int32)
                arrays = [
                    args[0] for args, _ in wipe.call_args_list if isinstance(args[0], c.Array)
                ]
                self.assertCountEqual([c.sizeof(array) for array in arrays], [6, 9])
                self.assertTrue(all(not any(array) for array in arrays))
                self.assertEqual(self.output.raw, bytes(c.sizeof(self.output)))
                self.kernel.LocalFree.assert_called_with(c.addressof(self.output))
        self.assertEqual(
            self.load.call_args_list,
            [call("crypt32.dll", winmode=0x800), call("kernel32.dll", winmode=0x800)],
        )

    def test_invalid_inputs_are_rejected_before_native_use(self):
        for operation, data, purpose in (
            (self.dpapi.protect, b"x" * (2**20 + 1), b"scope"),
            (self.dpapi.unprotect, b"x" * (2**21 + 1), b"scope"),
            (self.dpapi.unprotect, b"", b"scope"),
            (self.dpapi.protect, b"value", b""),
            (self.dpapi.protect, b"value", b"x" * (2**20 + 1)),
            (self.dpapi.protect, bytearray(b"wrong type"), b"scope"),
        ):
            with self.assertRaises(OSError):
                operation(data, purpose)
        self.crypt.CryptProtectData.assert_not_called()
        self.crypt.CryptUnprotectData.assert_not_called()

    def test_native_length_and_success_are_verified_before_copying(self):
        for value, size, ok in (
            (b"partial", 7, 0),
            (b"short", 100, 1),
            (b"x" * (2**20 + 1), 2**20 + 1, 1),
        ):
            with self.subTest(size=size):
                self.crypt.CryptUnprotectData.side_effect = self.native_result(
                    value, size=size, ok=ok
                )
                with self.assertRaises(OSError):
                    self.dpapi.unprotect(b"ciphertext", b"purpose")
                self.kernel.LocalFree.assert_called_with(c.addressof(self.output))
                self.assertFalse(any(self.output.raw))
        self.crypt.CryptProtectData.return_value = 1  # Empty ciphertext is invalid.
        with self.assertRaises(OSError):
            self.dpapi.protect(b"", b"purpose")
        self.crypt.CryptUnprotectData.side_effect = self.native_result(b"")
        self.assertEqual(self.dpapi.unprotect(b"ciphertext", b"purpose"), b"")
        for operation, function, data_length, result_length in (
            (self.dpapi.protect, self.crypt.CryptProtectData, 2**20, 2**21),
            (self.dpapi.unprotect, self.crypt.CryptUnprotectData, 2**21, 2**20),
        ):
            expected = b"r" * result_length
            function.side_effect = self.native_result(expected)
            self.assertEqual(operation(bytes(data_length), b"scope"), expected)

    def test_native_failures_and_cleanup_exceptions_keep_no_secret_frames(self):
        secret, purpose = b"synthetic body", b"synthetic reference"
        allocated = self.native_result(secret)

        def broken(*args):
            allocated(*args)
            raise RuntimeError(secret, purpose)

        for fail_during_free in (False, True):
            self.crypt.CryptUnprotectData.side_effect = allocated if fail_during_free else broken
            self.kernel.LocalFree.side_effect = RuntimeError(secret) if fail_during_free else None
            try:
                self.dpapi.unprotect(secret, purpose)
            except OSError as error:
                self.assertEqual(error.args, (dp._UNAVAILABLE,))
                self.assertIsNone(error.__cause__)
                self.assertIsNone(error.__context__)
                trace = error.__traceback__
                while trace:
                    frame = trace.tb_frame
                    if frame.f_globals.get("__name__") == dp.__name__:
                        self.assertFalse(
                            any(v is secret or v is purpose for v in frame.f_locals.values())
                        )
                    trace = trace.tb_next
            else:
                self.fail("native and cleanup failures must both refuse the value")
            self.kernel.LocalFree.assert_called_with(c.addressof(self.output))
            self.assertFalse(any(self.output.raw))


class WindowsLocalAppDataTests(unittest.TestCase):
    def test_only_local_known_folder_and_os_owned_storage_are_used(self):
        shell, ole = Mock(), Mock()
        libraries = {"shell32.dll": shell, "ole32.dll": ole}
        self.enterContext(patch.object(dp, "_system_dll", side_effect=libraries.__getitem__))
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": r"C:\wrong"}))
        for text, status, valid in (
            (r"C:\Users\fixture\AppData\Local", 0, True),
            (r"C:\Users\fixture\AppData\Local", -1, False),
            (r"relative\folder", 0, False),
            (r"\\server\share\folder", 0, False),
            ("C:\\" + "x" * 32768, 0, False),
        ):
            output = c.create_unicode_buffer(text)

            def known_folder(guid, flags, token, result, *, output=output, status=status):
                self.assertEqual(
                    UUID(bytes_le=c.string_at(guid, 16)),
                    UUID("f1b32785-6fba-4fcf-9d55-7b8e7f157091"),
                )
                self.assertEqual((flags, token), (0, None))
                c.cast(result, c.POINTER(c.c_void_p))[0] = c.addressof(output)
                return status

            shell.SHGetKnownFolderPath.side_effect = known_folder
            with self.subTest(text=text, status=status):
                if valid:
                    self.assertEqual(dp.local_app_data(), Path(text))
                else:
                    with self.assertRaises(OSError):
                        dp.local_app_data()
                self.assertEqual(ole.CoTaskMemFree.call_args.args[0].value, c.addressof(output))


@unittest.skipUnless(sys.platform == "win32", "requires native current-user Windows DPAPI")
class WindowsDataProtectionNativeTests(unittest.TestCase):
    def test_current_user_roundtrip_and_purpose_rejection(self):
        native = dp.WindowsDataProtection()
        plaintext, purpose = b"synthetic\0value", b"fixture\0reference"
        sealed = native.protect(plaintext, purpose)
        self.assertNotEqual(sealed, plaintext)
        self.assertEqual(native.unprotect(sealed, purpose), plaintext)
        with self.assertRaises(OSError):
            native.unprotect(sealed, b"fixture\0other")
        self.assertTrue(dp.local_app_data().is_absolute())
