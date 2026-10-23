"""Native installed-release I/O; synthetic bytes do not qualify a release."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.web_shell.installed_core import (
    WebShellReleaseError,
    _capture_regular_file,
    capture_release_file,
    require_distinct_roles,
    windows_release_directory,
)
from branespace.app.runtime.web_shell.release_custody import (
    WEB_SHELL_ARCHIVE_ROOT,
    VerifiedWebShellRelease,
    create_runtime_parent,
    materialize_verified_web_shell,
)
from branespace.bootstrap.windows.files import WindowsBootstrapApi


@unittest.skipUnless(os.name == "nt", "native local NTFS is required")
class WindowsReleaseCustodyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temporary).resolve()
        self.input = self.root / "input.bin"
        self.input.write_bytes(b"exact bytes")
        self.captured = capture_release_file(self.input, role="fixture")
        self.parent = create_runtime_parent()
        self.addCleanup(self.parent.rmdir)

    def release(self, payloads=None):
        return VerifiedWebShellRelease(
            *(self.captured,) * 5,
            archive_payloads={
                f"{WEB_SHELL_ARCHIVE_ROOT}/{name}": raw
                for name, raw in (
                    payloads
                    or {
                        "server.py": b"fixture",
                        "dist/index.html": b"<p>fixture</p>",
                        "dist/empty.css": b"",
                    }
                ).items()
            },
            manifest={},
            core_version="synthetic",
        )

    def test_exact_capture_is_stable_bounded_and_distinguishes_roles(self):
        self.assertEqual(self.captured.contents, b"exact bytes")
        self.assertEqual(capture_release_file(self.input, role="fixture"), self.captured)
        self.input.write_bytes(b"changed bytes")
        self.assertNotEqual(capture_release_file(self.input, role="fixture"), self.captured)
        with (
            patch("branespace.app.runtime.web_shell.installed_core.MAX_RELEASE_INPUT_BYTES", 4),
            self.assertRaises(WebShellReleaseError),
        ):
            capture_release_file(self.input, role="fixture")
        with self.assertRaises(WebShellReleaseError):
            require_distinct_roles({"a": self.captured, "b": self.captured})
        second = self.root / "second.bin"
        second.write_bytes(b"exact bytes")
        require_distinct_roles({"a": self.captured, "b": capture_release_file(second, role="b")})

    def test_verbatim_dos_path_retains_exact_file_identity_and_ancestor_custody(self):
        extended = Path("\\\\?\\" + str(self.input))
        captured = capture_release_file(extended, role="fixture")
        self.assertEqual(captured.path, extended)
        self.assertEqual(captured.contents, self.captured.contents)
        self.assertEqual(
            (captured.device, captured.inode), (self.captured.device, self.captured.inode)
        )
        with self.assertRaises(WebShellReleaseError):
            require_distinct_roles({"normal": self.captured, "verbatim": captured})
        moved = self.root.with_name(self.root.name + "-moved")
        with windows_release_directory(extended.parent), self.assertRaises(OSError):
            self.root.rename(moved)
        with self.input.open("r+b"), self.assertRaises(WebShellReleaseError):
            capture_release_file(extended, role="fixture")

    def test_verbatim_dos_file_beyond_max_path_keeps_native_capture_checks(self):
        extended_root = Path("\\\\?\\" + str(self.root)) / "long"
        extended_root.mkdir()
        self.addCleanup(shutil.rmtree, extended_root)
        parent = extended_root
        while len(str(parent)) < 280:
            parent = parent / ("component-" + "x" * 65)
        parent.mkdir(parents=True)
        target = parent / "installed.py"
        target.write_bytes(b"long-path package bytes")
        self.assertGreater(len(str(target)), 260)
        self.assertEqual(
            capture_release_file(target, role="fixture").contents, b"long-path package bytes"
        )
        alias = parent / "hardlink.py"
        os.link(target, alias)
        with self.assertRaises(WebShellReleaseError):
            capture_release_file(target, role="fixture")
        alias.unlink()
        alternate = Path(str(target) + ":hidden")
        alternate.write_bytes(b"unexpected")
        try:
            with self.assertRaises(WebShellReleaseError):
                capture_release_file(target, role="fixture")
        finally:
            alternate.unlink()

    def test_unc_and_device_roots_are_refused_before_opening_a_directory(self):
        for value in (
            r"\\server\share\release",
            r"\\?\UNC\server\share\release",
            r"\\.\C:\release",
            r"\\?\GLOBALROOT\Device\HarddiskVolume1\release",
        ):
            with (
                self.subTest(path=value),
                patch.object(WindowsBootstrapApi, "open") as opened,
                self.assertRaises(WebShellReleaseError),
                windows_release_directory(Path(value)),
            ):
                self.fail("Unsupported root was accepted")
            opened.assert_not_called()

    def test_empty_package_file_is_allowed_but_empty_release_input_is_not(self):
        self.input.write_bytes(b"")
        with self.assertRaises(WebShellReleaseError):
            capture_release_file(self.input, role="fixture")
        self.assertEqual(
            _capture_regular_file(self.input, role="package", allow_empty=True).contents, b""
        )

    def test_hardlinks_and_alternate_streams_are_rejected(self):
        alias = self.root / "alias.bin"
        os.link(self.input, alias)
        with self.assertRaises(WebShellReleaseError):
            capture_release_file(self.input, role="fixture")
        alias.unlink()
        alternate = Path(str(self.input) + ":hidden")
        alternate.write_bytes(b"unexpected")
        try:
            with self.assertRaises(WebShellReleaseError):
                capture_release_file(self.input, role="fixture")
        finally:
            alternate.unlink()

    def test_ancestor_is_pinned_and_active_writer_prevents_capture(self):
        moved = self.root.with_name(self.root.name + "-moved")
        with windows_release_directory(self.root), self.assertRaises(OSError):
            self.root.rename(moved)
        with self.input.open("r+b"), self.assertRaises(WebShellReleaseError):
            capture_release_file(self.input, role="fixture")

    def test_junction_ancestor_is_rejected_without_changing_target(self):
        target = self.root / "target"
        target.mkdir()
        (target / "input.bin").write_bytes(b"untouched")
        alias = self.root / "junction"
        result = subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(alias), str(target)],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        try:
            with self.assertRaises(WebShellReleaseError):
                capture_release_file(alias / "input.bin", role="fixture")
            self.assertEqual((target / "input.bin").read_bytes(), b"untouched")
        finally:
            alias.rmdir()

    def test_materialization_is_private_readonly_exact_and_cleaned(self):
        release = self.release()
        with materialize_verified_web_shell(release, parent=self.parent) as result:
            root = result.root
            for path in (root, *root.rglob("*")):
                with windows_release_directory(path if path.is_dir() else path.parent) as (
                    api,
                    parent,
                ):
                    if path.is_dir():
                        self.assertEqual(api.security.inspect(parent), "mutable")
                    else:
                        with api.opened(parent, path.name, directory=False) as handle:
                            self.assertEqual(api.security.inspect(handle), "mutable")
                        self.assertFalse(path.stat().st_mode & 0o200)
                        expected = release.archive_payloads[
                            f"{WEB_SHELL_ARCHIVE_ROOT}/{path.relative_to(root).as_posix()}"
                        ]
                        self.assertEqual(path.read_bytes(), expected)
                        with self.assertRaises(PermissionError):
                            path.write_bytes(b"changed")
        self.assertFalse(root.exists())
        result.close()

    def test_unsafe_aliases_are_rejected_before_any_file_is_created(self):
        for payloads in (
            {"dist/A.js": b"a", "dist/a.js": b"b"},
            {"DIST/a.js": b"a", "dist/b.js": b"b"},
            {"dist/CON.txt": b"a"},
            {"dist/a.js:stream": b"a"},
            {"dist/trailing.": b"a"},
            {"dist/../escape": b"a"},
        ):
            with self.subTest(names=list(payloads)), self.assertRaises(WebShellReleaseError):
                materialize_verified_web_shell(self.release(payloads), parent=self.parent)
            self.assertEqual(list(self.parent.iterdir()), [])

    def test_nonprivate_parent_is_rejected_without_modification(self):
        before = set(self.root.iterdir())
        with self.assertRaises(WebShellReleaseError):
            materialize_verified_web_shell(self.release(), parent=self.root)
        self.assertEqual(set(self.root.iterdir()), before)

    def test_root_collision_never_cleans_an_existing_materialization(self):
        with materialize_verified_web_shell(self.release(), parent=self.parent) as existing:
            suffix = existing.root.name.removeprefix("web-shell-")
            with (
                patch(
                    "branespace.app.runtime.web_shell.release_custody.secrets.token_hex",
                    return_value=suffix,
                ),
                self.assertRaises(WebShellReleaseError),
            ):
                materialize_verified_web_shell(self.release(), parent=self.parent)
            self.assertEqual(existing.server_path.read_bytes(), b"fixture")
            self.assertFalse(existing.server_path.stat().st_mode & 0o200)

    def test_interrupted_materialization_removes_only_its_disposable_tree(self):
        sentinel = self.parent / "unrelated.txt"
        sentinel.write_bytes(b"retained")
        self.addCleanup(sentinel.unlink)
        original = WindowsBootstrapApi.write
        calls = 0

        def write(api, handle, content):
            nonlocal calls
            calls += 1
            original(api, handle, content)
            if calls == 2:
                raise OSError("injected partial write")

        with (
            patch.object(WindowsBootstrapApi, "write", write),
            self.assertRaises(WebShellReleaseError),
        ):
            materialize_verified_web_shell(self.release(), parent=self.parent)
        self.assertEqual(list(self.parent.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"retained")


if __name__ == "__main__":
    unittest.main()
