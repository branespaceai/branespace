"""Real Windows sharing/custody checks, independent of a database server."""

import ctypes as c
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.native_files.sqlserver import SQLServerMediaLocation, shared_media
from branespace.data_layer.native_files.sqlserver_windows import _MediaSecurity
from branespace.data_layer.native_files.windows_api import WindowsDatabaseApi
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


@unittest.skipUnless(os.name == "nt", "requires native Windows NTFS custody")
class WindowsSQLServerMediaTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.directory = self.root / "shared"
        self.api = WindowsDatabaseApi()
        self.security = _MediaSecurity("S-1-5-19")  # Local Service, explicit fixture peer.
        with self.security.descriptor() as descriptor:
            handle = self.api.open(
                None,
                "\\??\\" + str(self.directory),
                directory=True,
                create=True,
                descriptor=descriptor,
            )
        self.api.close(handle)
        self.location = SQLServerMediaLocation(self.directory, str(self.directory), "S-1-5-19")

    def peer(self, path, data):
        """Exercise native read/write access with only FILE_SHARE_READ."""
        import msvcrt

        kernel = c.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [
            c.c_wchar_p,
            c.c_uint32,
            c.c_uint32,
            c.c_void_p,
            c.c_uint32,
            c.c_uint32,
            c.c_void_p,
        ]
        create.restype = c.c_void_p
        handle = create(str(path), 0xC0000000, 1, None, 3, 0, None)
        if handle == c.c_void_p(-1).value:
            raise OSError(c.get_last_error(), "Native fixture writer could not open media")
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY | os.O_NOINHERIT)
        with os.fdopen(descriptor, "r+b", buffering=0) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

    def test_server_writer_coexists_with_retained_identity_and_seal_blocks_new_writers(self):
        piece = bytes(range(256)) * 4096
        with shared_media(self.location) as shared, shared.create() as media:
            path = self.directory / media.name
            self.assertFalse(os.get_inheritable(media.stream.fileno()))
            # Proves the original read/write handle is incompatible with the peer.
            with self.assertRaises(OSError):
                self.peer(path, b"must not be written")
            media.prepare_server_write()
            with self.assertRaises(OSError):
                path.rename(self.directory / "redirected.bak")
            with self.assertRaises(OSError):
                self.directory.rename(self.root / "redirected-directory")
            self.peer(path, piece * 9)
            media.seal()
            for _ in range(9):
                self.assertEqual(media.stream.read(len(piece)), piece)
            self.assertEqual(media.stream.read(1), b"")
            with self.assertRaises(OSError):
                self.peer(path, b"must not overwrite sealed bytes")
            with self.assertRaises(CoreStorageUnavailable):
                media.prepare_server_write()
            media.remove()
            self.assertFalse(path.exists())
        with self.assertRaises(CoreStorageUnavailable):
            media.require_held()

    def test_failure_retains_exact_partial_server_output(self):
        with (
            self.assertRaisesRegex(RuntimeError, "interrupted"),
            shared_media(self.location) as shared,
            shared.create() as media,
        ):
            path = self.directory / media.name
            media.prepare_server_write()
            self.peer(path, b"partial native output")
            raise RuntimeError("interrupted")
        self.assertEqual(path.read_bytes(), b"partial native output")

    def test_staged_restore_media_is_sealed_read_only(self):
        with shared_media(self.location) as shared, shared.create() as media:
            media.stream.write(b"native restore input")
            media.seal()
            self.assertFalse(os.get_inheritable(media.stream.fileno()))
            self.assertEqual(Path(media.server_path).read_bytes(), b"native restore input")
            with self.assertRaises(OSError):
                Path(media.server_path).write_bytes(b"changed")
            media.remove()

    def test_unconfigured_directory_and_extra_stream_are_refused(self):
        ordinary = self.root / "ordinary"
        ordinary.mkdir()
        location = SQLServerMediaLocation(ordinary, str(ordinary), "S-1-5-19")
        with self.assertRaises(CoreStorageUnavailable), shared_media(location):
            self.fail("Ordinary inherited directory permissions were accepted")
        with shared_media(self.location) as shared, shared.create() as media:
            media.stream.write(b"native data")
            with open(str(self.directory / media.name) + ":untracked", "wb") as stream:
                stream.write(b"unexpected stream")
            with self.assertRaises(CoreStorageUnavailable):
                media.seal()
            with self.assertRaises(CoreStorageUnavailable):
                media.remove()
            self.assertTrue((self.directory / media.name).exists())

    def test_cleanup_rejects_replacement_during_delete_handle_transition(self):
        with shared_media(self.location) as shared, shared.create() as media:
            path = self.directory / media.name
            media.stream.write(b"original")
            media.seal()
            original = self.directory / "retained-original.bak"
            native_open = shared.api.open

            def changed(parent, name, **options):
                if options.get("delete_access"):
                    path.rename(original)
                    path.write_bytes(b"replacement")
                return native_open(parent, name, **options)

            with (
                patch.object(shared.api, "open", changed),
                self.assertRaises(CoreStorageUnavailable),
            ):
                media.remove()
            self.assertEqual(original.read_bytes(), b"original")
            self.assertEqual(path.read_bytes(), b"replacement")


if __name__ == "__main__":
    unittest.main()
