"""Native image checks; optional disposable mounts, never an app installation."""

import hashlib
import os
import platform
import plistlib
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.unit.release.web_shell_delivery.posix.fixtures import NativeApplicationGuardFixture


@unittest.skipUnless(sys.platform == "darwin", "native macOS image capture")
class ImageCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        NativeApplicationGuardFixture.setUpClass.__func__(cls)
        root = Path(cls.build.name)
        source = root / "image-probe.cpp"
        source.write_text(r"""
#include "homebrew/native/authentication.cpp"
#include <iostream>
int main(int argc, char **argv) {
    namespace image = branespace::package_macos;
    try {
        const std::string mode = argc > 1 ? argv[1] : "";
        if (argc == 4 && mode == "mount-result") {
            std::cout << image::mounted_device(image::read_file(argv[2], 65536), argv[3]);
            return 0;
        }
        if (argc == 13 && mode == "prepare") {
            const image::ReleasePins release{argv[4], argv[5], argv[6], argv[7], argv[8], argv[9], argv[10]};
            const image::ImagePins pins{argv[4], argv[11], std::stoull(argv[12])};
            std::cout << image::stage_authenticated_image(argv[2], argv[3], pins, release);
            return 0;
        }
        if (argc == 4 && mode == "capture-tree") {
            image::capture_image_tree(argv[2], argv[3]);
            return 0;
        }
        if (argc == 5 && mode == "mount-copy") {
            image::MountedImage mounted(argv[2], argv[3]);
            try {
                mounted.current();
                const auto source = std::filesystem::path(argv[3]) / "Branespace.app";
                const int attempted = open((source / "must-not-write").c_str(), O_WRONLY | O_CREAT | O_EXCL, 0600);
                const int error = errno;
                if (attempted >= 0) close(attempted);
                image::require(attempted == -1 && error == EROFS, "Fixture mount accepted a write");
                image::capture_image_tree(source, argv[4]);
                mounted.current();
                image::require(!image::inspect_tree(argv[4]).empty(), "Fixture copy changed");
            } catch (...) { mounted.detach(); throw; }
            mounted.detach();
            return 0;
        }
        if (argc != 7) return 126;
        const image::ImagePins pins{argv[4], argv[5], std::stoull(argv[6])};
        if (std::string(argv[1]) == "capture") image::capture_image_bytes(argv[2], argv[3], pins);
        else if (std::string(argv[1]) == "authenticate") image::capture_authenticated_image(argv[2], argv[3], pins);
        else if (std::string(argv[1]) == "verify") image::verify_captured_image(argv[3], pins);
        else return 126;
        return 0;
    } catch (const std::exception &error) {
        if (argc > 1 && std::string(argv[1]) == "mount-copy") std::cerr << error.what() << '\n';
        return 75;
    }
}
""")
        cls.probe = root / "image-probe"
        subprocess.run(
            [
                "/usr/bin/xcrun",
                "clang++",
                "-std=c++20",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-framework",
                "CoreFoundation",
                "-I",
                str(Path(__file__).resolve().parents[2]),
                str(source),
                str(root / "files.o"),
                str(root / "fingerprint.o"),
                "-o",
                str(cls.probe),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(delete=False)
        self.root = Path(self.directory.name).resolve()
        self.mounts = []
        self.addCleanup(self.cleanup_root)
        self.source = self.root / "download.dmg"
        with self.source.open("wb") as stream:
            for _ in range(16):
                stream.write(bytes(range(256)) * 4096)
            stream.write(b"capture boundary!")
        self.source.chmod(0o600)
        parent = self.root / "retained"
        parent.mkdir(mode=0o700)
        self.target = parent / "release.dmg"
        self.size = self.source.stat().st_size
        self.sha = self.digest(self.source)

    def cleanup_root(self):
        # A lost detach acknowledgment must not turn test cleanup into recursive
        # removal through an OS mount. Retain this disposable root instead.
        for mount in self.mounts:
            try:
                if mount.stat().st_dev != mount.parent.stat().st_dev:
                    return
            except FileNotFoundError:
                continue
            except OSError:
                return
        self.directory.cleanup()

    @staticmethod
    def digest(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    def arguments(self, mode="capture", *, source=None, sha=None, size=None, team="5CB3KJH4XF"):
        return [
            str(self.probe),
            mode,
            str(source or self.source),
            str(self.target),
            team,
            sha if sha is not None else self.sha,
            str(size if size is not None else self.size),
        ]

    def run_capture(self, mode="capture", *, success=True, **coordinates):
        result = subprocess.run(
            self.arguments(mode, **coordinates),
            capture_output=True,
            timeout=20,
            env={"PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr), (0 if success else 75, b"", b"")
        )

    def test_captures_complete_stream_as_a_new_read_only_file(self):
        self.run_capture()
        self.assertEqual(self.target.stat().st_size, self.size)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o400)
        self.assertEqual(self.target.stat().st_uid, os.getuid())
        self.assertEqual(self.digest(self.target), self.sha)
        self.assertEqual(self.digest(self.source), self.sha)
        self.run_capture("verify")
        self.assertEqual(
            sorted(path.name for path in self.target.parent.iterdir()), ["release.dmg"]
        )

    def test_invalid_pins_and_wrong_size_fail_before_creating_output(self):
        for values in (
            {"size": 0},
            {"size": 2 * 1024**3 + 1},
            {"size": self.size + 1},
            {"sha": self.sha.upper()},
            {"sha": "invalid"},
            {"team": "invalid"},
        ):
            with self.subTest(values=values):
                self.run_capture(success=False, **values)
                self.assertFalse(self.target.exists())

    def test_digest_mismatch_retains_private_output_without_reuse(self):
        self.run_capture(success=False, sha="0" * 64)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        self.assertEqual(self.digest(self.target), self.sha)
        before = self.target.stat()
        self.run_capture(success=False)
        self.assertEqual(self.target.stat().st_ino, before.st_ino)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)

    def test_existing_output_entries_are_never_replaced(self):
        for kind in ("directory", "file", "dangling_link"):
            with self.subTest(kind=kind):
                if kind == "directory":
                    self.target.mkdir()
                elif kind == "file":
                    self.target.write_bytes(b"retained")
                else:
                    self.target.symlink_to("missing")
                inode = self.target.lstat().st_ino
                self.run_capture(success=False)
                self.assertEqual(self.target.lstat().st_ino, inode)
                if kind == "directory":
                    self.target.rmdir()
                else:
                    self.target.unlink()

    def test_links_and_special_source_files_are_not_captured(self):
        source = self.root / "other"
        for kind in ("link", "hardlink", "fifo", "directory"):
            with self.subTest(kind=kind):
                if kind == "link":
                    source.symlink_to(self.source)
                elif kind == "hardlink":
                    os.link(self.source, source)
                elif kind == "fifo":
                    os.mkfifo(source)
                else:
                    source.mkdir()
                self.run_capture(source=source, success=False)
                self.assertFalse(self.target.exists())
                if kind == "directory":
                    source.rmdir()
                else:
                    source.unlink()

    def test_writable_or_acl_bearing_output_parent_is_refused(self):
        self.target.parent.chmod(0o777)
        try:
            self.run_capture(success=False)
            self.assertFalse(self.target.exists())
        finally:
            self.target.parent.chmod(0o700)
        subprocess.run(
            ["/bin/chmod", "+a", "everyone allow write", str(self.target.parent)],
            check=True,
            timeout=5,
        )
        try:
            self.run_capture(success=False)
            self.assertFalse(self.target.exists())
        finally:
            subprocess.run(["/bin/chmod", "-N", str(self.target.parent)], check=True, timeout=5)

    def test_unsigned_image_is_retained_but_cannot_pass_authentication(self):
        self.run_capture("authenticate", success=False)
        self.assertEqual(self.digest(self.target), self.sha)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o400)
        self.assertEqual(self.digest(self.source), self.sha)

    def test_modified_captured_bytes_or_permissions_fail_reverification(self):
        self.run_capture()
        self.target.chmod(0o600)
        self.run_capture("verify", success=False)
        with self.target.open("r+b") as stream:
            stream.write(b"changed")
        self.target.chmod(0o400)
        self.run_capture("verify", success=False)

    def test_competing_captures_keep_one_complete_output(self):
        def settle(process):
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

        processes = []
        for _ in range(2):
            process = subprocess.Popen(
                self.arguments(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={"PATH": "/usr/bin:/bin"},
            )
            self.addCleanup(settle, process)
            processes.append(process)
        outcomes = [process.communicate(timeout=20) for process in processes]
        self.assertEqual(sorted(process.returncode for process in processes), [0, 75], outcomes)
        self.assertEqual(self.digest(self.target), self.sha)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o400)
        self.assertEqual(self.digest(self.source), self.sha)

    def test_mount_result_requires_one_exact_typed_volume_and_device(self):
        point = str(self.target.parent / "mounted")
        valid = {"mount-point": point, "dev-entry": "/dev/disk12s1"}
        cases = [
            ([{"dev-entry": "/dev/disk12"}, valid], True),
            ([{**valid, "dev-entry": "/dev/disk12s1s2"}], True),
            ([], False),
            ([{"dev-entry": "/dev/disk12s1"}], False),
            ([valid, valid], False),
            ([{**valid, "mount-point": point + "-other"}], False),
            ([{**valid, "mount-point": [point]}], False),
            ([{**valid, "dev-entry": "/dev/disk"}], False),
            ([{**valid, "dev-entry": "/dev/disks1"}], False),
            ([{**valid, "dev-entry": "/dev/disk12s"}], False),
            ([{**valid, "dev-entry": "/dev/disk12;echo"}], False),
            ([{**valid, "dev-entry": "/dev/disk12/../disk13"}], False),
            ([{**valid, "dev-entry": "/dev/disk12\x00extra"}], False),
            ([{**valid, "dev-entry": 12}], False),
            ([valid, "unexpected"], False),
            ([{}] * 16 + [valid], False),
            ({"mount-point": point}, False),
        ]
        response = self.root / "mount.plist"
        for entities, accepted in cases:
            with self.subTest(entities=entities):
                response.write_bytes(
                    plistlib.dumps({"system-entities": entities}, fmt=plistlib.FMT_BINARY)
                )
                result = subprocess.run(
                    [str(self.probe), "mount-result", str(response), point],
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, 0 if accepted else 75, result.stderr)
                self.assertEqual(result.stderr, b"")
                if accepted:
                    self.assertEqual(result.stdout.decode(), entities[-1]["dev-entry"])
                else:
                    self.assertEqual(result.stdout, b"")

    def test_unauthenticated_image_cannot_create_a_mount_or_candidate(self):
        self.run_capture()
        result = subprocess.run(
            [
                str(self.probe),
                "prepare",
                str(self.target),
                str(self.target.parent / "application"),
                "5CB3KJH4XF",
                "0.0.0a0",
                "9999",
                platform.machine(),
                platform.mac_ver()[0],
                "",
                "0" * 64,
                self.sha,
                str(self.size),
            ],
            capture_output=True,
            timeout=20,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (75, b"", b""))
        self.assertEqual(
            sorted(path.name for path in self.target.parent.iterdir()), ["release.dmg"]
        )

    def test_image_capture_never_adopts_a_mutable_local_tree(self):
        source = self.root / "Branespace.app"
        source.mkdir()
        (source / "data").write_bytes(b"mutable local input")
        candidate = self.target.parent / "application"
        result = subprocess.run(
            [str(self.probe), "capture-tree", str(source), str(candidate)],
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertEqual(list(self.target.parent.iterdir()), [])

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_TEST_MACOS_IMAGE") == "1", "opt-in disposable OS mounts"
    )
    def test_real_read_only_mount_copy_detach_and_existing_output_refusal(self):
        # Data-only fixture. No image signature bypass exists in the product
        # entry; this directly tests its private native mounting/copy mechanism.
        payload = self.root / "payload"
        app = payload / "Branespace.app"
        app.mkdir(parents=True)
        contents = app / "Contents"
        contents.mkdir()
        (contents / "fixture.txt").write_bytes(b"disposable native mount fixture")
        (app / "link").symlink_to("Contents/fixture.txt")
        image = self.root / "fixture.dmg"
        created = subprocess.run(
            [
                "/usr/bin/hdiutil",
                "create",
                "-srcfolder",
                str(payload),
                "-format",
                "UDZO",
                "-fs",
                "HFS+",
                "-volname",
                "Branespace inert mount test",
                str(image),
            ],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(created.returncode, 0, created.stderr)
        for name, existing, accepted in (("success", False, True), ("copy-refused", True, False)):
            with self.subTest(name=name):
                parent = self.root / name
                parent.mkdir(mode=0o700)
                mount = parent / "mounted"
                self.mounts.append(mount)
                candidate = parent / "application"
                if existing:
                    candidate.write_bytes(b"retain this output")
                    identity = candidate.stat().st_ino
                try:
                    result = subprocess.run(
                        [str(self.probe), "mount-copy", str(image), str(mount), str(candidate)],
                        capture_output=True,
                        timeout=60,
                    )
                    self.assertEqual(result.returncode, 0 if accepted else 75, result.stderr)
                    self.assertEqual(result.stdout, b"")
                    self.assertEqual(
                        result.stderr, b"" if accepted else b"Replacement output must be new\n"
                    )
                    self.assertTrue(mount.is_dir())
                    self.assertEqual(mount.stat().st_dev, parent.stat().st_dev)
                    self.assertEqual(stat.S_IMODE(mount.stat().st_mode), 0o700)
                    self.assertEqual(list(mount.iterdir()), [])
                    if accepted:
                        self.assertEqual(
                            (candidate / "Contents/fixture.txt").read_bytes(),
                            (contents / "fixture.txt").read_bytes(),
                        )
                        self.assertEqual(os.readlink(candidate / "link"), "Contents/fixture.txt")
                        self.assertEqual(candidate.stat().st_uid, os.getuid())
                    else:
                        self.assertEqual(candidate.stat().st_ino, identity)
                        self.assertEqual(candidate.read_bytes(), b"retain this output")
                finally:
                    # Never let TemporaryDirectory recursively clean a mounted
                    # filesystem, even when a failing assertion exposes a bug.
                    if mount.exists() and mount.stat().st_dev != parent.stat().st_dev:
                        detached = subprocess.run(
                            ["/usr/bin/hdiutil", "detach", str(mount), "-quiet"],
                            capture_output=True,
                            timeout=30,
                        )
                        if detached.returncode:
                            self.fail(f"Disposable mount retained for inspection: {mount}")

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_TEST_MACOS_IMAGE") == "1", "opt-in disposable OS mounts"
    )
    def test_mount_cannot_reuse_a_directory_or_guess_after_attach_failure(self):
        mount = self.target.parent / "mounted"
        self.mounts.append(mount)
        candidate = self.target.parent / "application"
        mount.mkdir(mode=0o700)
        marker = mount / "keep"
        marker.write_bytes(b"unrelated existing coordinate")
        inode = mount.stat().st_ino
        result = subprocess.run(
            [str(self.probe), "mount-copy", str(self.source), str(mount), str(candidate)],
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 75)
        self.assertEqual(mount.stat().st_ino, inode)
        self.assertEqual(marker.read_bytes(), b"unrelated existing coordinate")
        marker.unlink()
        mount.rmdir()
        result = subprocess.run(
            [str(self.probe), "mount-copy", str(self.source), str(mount), str(candidate)],
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 75)
        self.assertTrue(mount.is_dir())
        self.assertEqual(mount.stat().st_dev, mount.parent.stat().st_dev)
        self.assertEqual(list(mount.iterdir()), [])
        self.assertFalse(candidate.exists())
