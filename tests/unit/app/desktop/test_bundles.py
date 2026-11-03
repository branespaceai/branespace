import hashlib
import os
import platform as host_platform
import plistlib
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.desktop import bundles
from branespace.app.runtime.desktop.files import DesktopServiceError
from tests.unit.release.web_shell_delivery.posix.fixtures import NativeApplicationGuardFixture


class LocalBundleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.root / "App.app"
        self.app.mkdir(mode=0o700)
        self.file = self.app / "binary"
        self.file.write_bytes(b"local bundle")

    def test_fingerprint_survives_relocation_but_detects_bytes_modes_and_links(self):
        old = bundles.fingerprint(self.app)
        moved = self.root / "Moved.app"
        self.app.rename(moved)
        self.assertEqual(bundles.fingerprint(moved), old)
        path = moved / "binary"
        path.chmod(stat.S_IMODE(path.stat().st_mode) | 0o100)
        self.assertNotEqual(bundles.fingerprint(moved), old)
        (moved / "alias").symlink_to("binary")
        linked = bundles.fingerprint(moved)
        path.write_bytes(b"changed")
        self.assertNotEqual(bundles.fingerprint(moved), linked)

    def test_external_links_hardlinks_special_files_and_writable_input_refuse(self):
        link = self.app / "alias"
        link.symlink_to(self.file)
        with self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)
        link.unlink()
        os.link(self.file, link)
        with self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)
        link.unlink()
        os.mkfifo(link)
        with self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)
        link.unlink()
        self.file.chmod(0o666)
        with self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)

    def test_limits_are_checked_before_large_input_is_read(self):
        with patch.object(bundles, "MAX_BYTES", 1), self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)
        with patch.object(bundles, "MAX_ENTRIES", 1), self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.app)

    def test_shared_fingerprint_checks_real_bytes_and_root_custody_on_both_platforms(self):
        from types import SimpleNamespace

        expected = bundles.fingerprint(self.app)
        original_mode = stat.S_IMODE(self.file.stat().st_mode)
        original_lstat = Path.lstat

        def root_owned(path, *args, **kwargs):
            value = original_lstat(path, *args, **kwargs)
            if not path.is_relative_to(self.app):
                return value
            return SimpleNamespace(
                **{name: getattr(value, name) for name in dir(value) if name.startswith("st_")}
                | {"st_uid": 0}
            )

        for platform in ("linux", "darwin"):
            with self.subTest(platform=platform), patch.object(bundles.sys, "platform", platform):
                if os.getuid() != 0:
                    with self.assertRaises(DesktopServiceError):
                        bundles.shared_fingerprint(self.app)
                with patch.object(Path, "lstat", root_owned):
                    self.assertEqual(bundles.shared_fingerprint(self.app), expected)
                    self.file.write_bytes(b"changed package bytes")
                    self.assertNotEqual(bundles.shared_fingerprint(self.app), expected)
                    self.file.write_bytes(b"local bundle")
                    self.file.chmod(0o666)
                    with self.assertRaises(DesktopServiceError):
                        bundles.shared_fingerprint(self.app)
                    self.file.chmod(original_mode)
                    (self.app / "outside").symlink_to(self.root)
                    with self.assertRaises(DesktopServiceError):
                        bundles.shared_fingerprint(self.app)
                    (self.app / "outside").unlink()
        with (
            patch.object(bundles.sys, "platform", "win32"),
            patch.object(Path, "lstat", root_owned),
            self.assertRaises(DesktopServiceError),
        ):
            bundles.shared_fingerprint(self.app)

    def test_reinstall_intent_requires_the_platform_package_owner(self):
        from uuid import uuid4

        from branespace.app.runtime.custody.application_guard import ApplicationUpdateIntent

        for platform, owners in (("darwin", {"homebrew"}), ("linux", {"apt", "dnf"})):
            for owner in {"direct", "homebrew", "apt", "dnf"}:
                with self.subTest(platform=platform, owner=owner), patch("sys.platform", platform):
                    arguments = (self.app, owner, str(uuid4()), "a" * 64, "a" * 64, "b" * 64)
                    if owner in owners:
                        self.assertTrue(ApplicationUpdateIntent(*arguments).package_owned)
                    else:
                        with self.assertRaisesRegex(
                            DesktopServiceError, "invalid_application_update"
                        ):
                            ApplicationUpdateIntent(*arguments)

    @unittest.skipUnless(sys.platform == "linux", "Native Linux tree publication")
    def test_linux_copy_and_exchange_preserve_both_exact_trees(self):
        self.file.chmod(0o700)
        os.setxattr(self.file, "user.branespace_fixture", b"retained")
        (self.app / "relative-link").symlink_to("binary")
        previous = bundles.fingerprint(self.app)
        staged = self.root / "Staged"
        bundles.copy(self.app, staged, user_home=self.root)
        self.assertEqual(bundles.fingerprint(staged), previous)
        self.assertNotEqual(self.file.stat().st_ino, (staged / "binary").stat().st_ino)
        self.assertEqual(os.getxattr(staged / "binary", "user.branespace_fixture"), b"retained")
        (staged / "binary").write_bytes(b"next version")
        candidate = bundles.fingerprint(staged, flush=True)
        bundles.swap(self.app, staged)
        self.assertEqual(
            (bundles.fingerprint(self.app), bundles.fingerprint(staged)), (candidate, previous)
        )
        with self.assertRaisesRegex(DesktopServiceError, "replacement_unverified"):
            bundles.swap(self.app, self.root / "Missing")
        self.assertEqual(
            (bundles.fingerprint(self.app), bundles.fingerprint(staged)), (candidate, previous)
        )

    def test_process_observation_refuses_unknown_consumers_and_unavailable_inspection(self):
        from subprocess import CompletedProcess

        for response, reason in (
            (
                CompletedProcess(
                    [], 0, os.fsencode(str(self.app) + "/Contents/MacOS/Branespace\n")
                ),
                "app_in_use",
            ),
            (CompletedProcess([], 1, b""), "replacement_unverified"),
        ):
            with (
                patch.object(bundles.subprocess, "run", return_value=response),
                self.assertRaisesRegex(DesktopServiceError, reason),
            ):
                bundles.require_unused(self.app)

    @unittest.skipUnless(sys.platform == "darwin", "native macOS bundle operations")
    def test_native_copy_retains_quarantine_and_exchange_preserves_both_bundles(self):
        target = self.root / "Staged.app"

        def attribute(path, name, value=None):
            arguments = (
                ["/usr/bin/xattr", "-w", name, value, str(path)]
                if value is not None
                else [
                    "/usr/bin/xattr",
                    "-p",
                    name,
                    str(path),
                ]
            )
            return subprocess.run(arguments, capture_output=True, check=True, timeout=10).stdout

        attribute(self.app, "com.apple.quarantine", "0081;00000000;BranespaceTest;")
        attribute(self.file, "com.branespace.rehearsal", "retained metadata")
        original = bundles.fingerprint(self.app)
        bundles.copy(self.app, target, user_home=self.root)
        self.assertEqual(bundles.fingerprint(target, flush=True), original)
        # macOS may normalize the sending-agent field for this synthetic marker;
        # the quarantine flags and timestamp must survive the native copy.
        self.assertEqual(
            attribute(target, "com.apple.quarantine").split(b";")[:2],
            attribute(self.app, "com.apple.quarantine").split(b";")[:2],
        )
        self.assertEqual(
            attribute(target / "binary", "com.branespace.rehearsal").strip(), b"retained metadata"
        )
        (target / "binary").write_bytes(b"new release")
        candidate = bundles.fingerprint(target)
        bundles.swap(self.app, target)
        self.assertEqual(bundles.fingerprint(self.app), candidate)
        self.assertEqual(bundles.fingerprint(target), original)


@unittest.skipUnless(sys.platform == "darwin" and os.getuid() != 0, "ordinary macOS native peer")
class PackageOwnerPeerTests(NativeApplicationGuardFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        source = Path(cls.build.name) / "package-files-probe.cpp"
        source.write_text(r"""
#include "homebrew/native/files.hpp"
#include <iostream>
int main(int argc, char **argv) {
    namespace files = branespace::package_macos;
    try {
        if (argc == 3 && std::string(argv[1]) == "inspect")
            std::cout << files::inspect_tree(argv[2]);
        else if (argc == 5 && std::string(argv[1]) == "layout")
            files::validate_update_paths(argv[2], argv[3], argv[4]);
        else if (argc == 5 && std::string(argv[1]) == "initial-layout")
            files::validate_install_paths(argv[2], argv[3], argv[4]);
        else if (argc == 5 && std::string(argv[1]) == "publish")
            files::publish_new(argv[2], argv[3], argv[4]);
        else if (argc == 5 && std::string(argv[1]) == "copy")
            files::copy_tree(argv[2], argv[3], argv[4]);
        else if (argc == 6 && std::string(argv[1]) == "exchange")
            files::exchange(argv[2], argv[3], argv[4], argv[5]);
        else return 126;
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what();
        return 75;
    }
}
""")
        cls.file_probe = Path(cls.build.name) / "package-files-probe"
        subprocess.run(
            [
                "/usr/bin/c++",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-std=c++20",
                "-I",
                str(Path(__file__).resolve().parents[4] / "tools/web_shell"),
                str(source),
                str(Path(cls.build.name) / "files.o"),
                str(Path(cls.build.name) / "fingerprint.o"),
                "-o",
                str(cls.file_probe),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )

    def file_operation(self, *arguments, success=True, environment=None):
        result = subprocess.run(
            [str(self.file_probe), *map(str, arguments)],
            capture_output=True,
            timeout=15,
            env=environment,
        )
        self.assertEqual(result.returncode, 0 if success else 75, result.stderr.decode())
        return result

    @staticmethod
    def attribute(path, name, value=None):
        arguments = ["-w", name, value] if value is not None else ["-p", name]
        return subprocess.run(
            ["/usr/bin/xattr", *arguments, str(path)],
            capture_output=True,
            check=True,
            timeout=5,
        ).stdout.strip()

    def test_native_package_copy_and_exchange_retain_candidate_previous_and_metadata(self):
        # A real contained symlink, quarantine and an ordinary extended attribute
        # exercise native copying, not a mock of the platform's copy API.
        (self.candidate / "cli-link").symlink_to("Contents/MacOS/BranespaceCLI")
        self.attribute(self.candidate, "com.apple.quarantine", "0081;00000000;BranespaceTest;")
        self.attribute(
            self.candidate / "Contents/MacOS/BranespaceCLI", "com.branespace.rehearsal", "retained"
        )
        previous, candidate = bundles.fingerprint(self.app), bundles.fingerprint(self.candidate)
        # Use a separate staging parent, as the native installer requires.
        staged = self.root / "staging"
        staged.mkdir(mode=0o700)
        self.candidate = self.candidate.rename(staged / "application")
        replacement = staged / "replacement.app"
        self.file_operation("layout", self.app, self.candidate, replacement)
        self.file_operation("copy", self.candidate, replacement, candidate)
        self.assertNotEqual(self.candidate.stat().st_ino, replacement.stat().st_ino)
        self.assertEqual(os.readlink(replacement / "cli-link"), "Contents/MacOS/BranespaceCLI")
        self.assertEqual(
            self.attribute(replacement, "com.apple.quarantine").split(b";")[:2],
            self.attribute(self.candidate, "com.apple.quarantine").split(b";")[:2],
        )
        self.assertEqual(
            self.attribute(
                replacement / "Contents/MacOS/BranespaceCLI", "com.branespace.rehearsal"
            ),
            b"retained",
        )
        self.file_operation("exchange", self.app, replacement, previous, candidate)
        self.assertEqual(
            tuple(bundles.fingerprint(path) for path in (self.app, replacement, self.candidate)),
            (candidate, previous, candidate),
        )
        # Reissuing the original exchange cannot swap the old application back.
        self.file_operation("exchange", self.app, replacement, previous, candidate, success=False)
        self.assertEqual(bundles.fingerprint(self.app), candidate)

    def test_native_initial_publication_retains_candidate_and_quarantine(self):
        installed = self.root / "Fresh.app"
        staging = self.root / "staging"
        staging.mkdir(mode=0o700)
        replacement = staging / "replacement.app"
        self.attribute(self.candidate, "com.apple.quarantine", "0081;00000000;BranespaceTest;")
        expected = bundles.fingerprint(self.candidate)
        self.file_operation("initial-layout", installed, self.candidate, replacement)
        self.file_operation("copy", self.candidate, replacement, expected)
        self.file_operation("publish", installed, replacement, expected)
        self.assertFalse(replacement.exists())
        self.assertEqual(bundles.fingerprint(installed), expected)
        self.assertEqual(bundles.fingerprint(self.candidate), expected)
        self.assertEqual(
            self.attribute(installed, "com.apple.quarantine").split(b";")[:2],
            self.attribute(self.candidate, "com.apple.quarantine").split(b";")[:2],
        )

    def test_native_initial_publication_never_overwrites_existing_entries(self):
        installed = self.root / "Fresh.app"
        expected = bundles.fingerprint(self.candidate)
        for existing in ("directory", "dangling_link", "file"):
            with self.subTest(existing=existing):
                if existing == "directory":
                    installed.mkdir()
                elif existing == "dangling_link":
                    installed.symlink_to("missing")
                else:
                    installed.write_bytes(b"preserve")
                inode = installed.lstat().st_ino
                self.file_operation("publish", installed, self.candidate, expected, success=False)
                self.assertEqual(installed.lstat().st_ino, inode)
                self.assertEqual(bundles.fingerprint(self.candidate), expected)
                if existing == "directory":
                    installed.rmdir()
                else:
                    installed.unlink()
        self.file_operation("publish", installed, self.candidate, "0" * 64, success=False)
        self.assertFalse(installed.exists())
        self.assertEqual(bundles.fingerprint(self.candidate), expected)

    def test_native_initial_layout_rejects_existing_or_overlapping_application(self):
        staging = self.root / "staging"
        staging.mkdir(mode=0o700)
        self.file_operation(
            "initial-layout", self.app, self.candidate, staging / "replacement.app", success=False
        )
        nested = self.candidate / "nested.app"
        self.file_operation(
            "initial-layout",
            nested,
            self.candidate,
            self.candidate / "replacement.app",
            success=False,
        )
        self.assertFalse(nested.exists())

    def test_competing_native_initial_publications_preserve_the_winner_and_loser(self):
        installed = self.root / "Fresh.app"
        sources = (self.app, self.candidate)
        expected = tuple(bundles.fingerprint(path) for path in sources)

        def settle(process):
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

        processes = []
        for path, digest in zip(sources, expected, strict=True):
            process = subprocess.Popen(
                [str(self.file_probe), "publish", str(installed), str(path), digest],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.addCleanup(settle, process)
            processes.append(process)
        results = [process.communicate(timeout=15) for process in processes]
        codes = [process.returncode for process in processes]
        self.assertEqual(sorted(codes), [0, 75], results)
        winner = codes.index(0)
        self.assertEqual(bundles.fingerprint(installed), expected[winner])
        self.assertFalse(sources[winner].exists())
        self.assertEqual(bundles.fingerprint(sources[1 - winner]), expected[1 - winner])

    def test_native_package_copy_refuses_existing_wrong_digest_and_disabled_metadata(self):
        replacement = self.root / "replacement.app"
        candidate = bundles.fingerprint(self.candidate)
        self.file_operation("copy", self.candidate, replacement, "0" * 64, success=False)
        self.assertFalse(replacement.exists())
        self.file_operation(
            "copy",
            self.candidate,
            replacement,
            candidate,
            success=False,
            environment=dict(os.environ, COPYFILE_DISABLE="1"),
        )
        self.assertFalse(replacement.exists())
        for existing in ("directory", "dangling_link"):
            with self.subTest(existing=existing):
                if existing == "directory":
                    replacement.mkdir()
                else:
                    replacement.symlink_to("missing")
                self.file_operation("copy", self.candidate, replacement, candidate, success=False)
                if existing == "directory":
                    replacement.rmdir()
                else:
                    replacement.unlink()

    def test_native_package_inspection_refuses_hardlinks_external_links_modes_and_acls(self):
        payload = self.candidate / "Contents/MacOS/BranespaceCLI"
        link = self.candidate / "alias"
        os.link(payload, link)
        self.file_operation("inspect", self.candidate, success=False)
        link.unlink()
        link.symlink_to(self.guard)
        self.file_operation("inspect", self.candidate, success=False)
        link.unlink()
        for mode in (0o777, 0o1700):
            payload.chmod(mode)
            self.assertEqual(stat.S_IMODE(payload.stat().st_mode), mode)
            self.file_operation("inspect", self.candidate, success=False)
        payload.chmod(0o700)
        subprocess.run(
            ["/bin/chmod", "+a", "everyone allow write", str(payload)], check=True, timeout=5
        )
        try:
            self.file_operation("inspect", self.candidate, success=False)
        finally:
            subprocess.run(["/bin/chmod", "-N", str(payload)], check=True, timeout=5)
        self.file_operation("inspect", self.candidate)

    def test_native_package_paths_reject_staging_inside_the_installed_application(self):
        staging = self.app / "staging"
        staging.mkdir(mode=0o700)
        candidate = staging / "application"
        candidate.mkdir(mode=0o700)
        previous = bundles.fingerprint(self.app)
        self.file_operation(
            "layout", self.app, candidate, staging / "replacement.app", success=False
        )
        self.assertEqual(bundles.fingerprint(self.app), previous)
        self.assertFalse((staging / "replacement.app").exists())

    def test_native_package_exchange_rejects_changed_bytes_before_any_replacement(self):
        replacement = self.root / "replacement.app"
        previous, candidate = bundles.fingerprint(self.app), bundles.fingerprint(self.candidate)
        self.file_operation("copy", self.candidate, replacement, candidate)
        (replacement / "changed").write_bytes(b"not the selected candidate")
        self.file_operation("exchange", self.app, replacement, previous, candidate, success=False)
        self.assertEqual(bundles.fingerprint(self.app), previous)
        self.assertTrue((replacement / "changed").exists())

    def test_native_package_replacement_entries_refuse_ordinary_authority(self):
        before = sorted(path.name for path in self.root.iterdir())
        for operation in (
            "image",
            "prepare-image",
            "stage",
            "apply",
            "install",
            "update",
            "repair",
        ):
            result = subprocess.run(
                [str(self.guard), "--branespace-macos-package-" + operation],
                capture_output=True,
                timeout=5,
            )
            self.assertEqual(result.returncode, 126)
            self.assertEqual(result.stdout, b"")
            self.assertIn(b"administrator authority", result.stderr)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), before)
        self.assertFalse(self.marker.exists())

    def test_installer_client_refuses_ordinary_authority_before_path_or_child_effects(self):
        from tests.system.package_lifecycle.fixtures import compile_manager_client

        executable = compile_manager_client(self.root)
        before = sorted(path.name for path in self.root.iterdir())
        for operation in ("pending", "prepare"):
            for owner in ("homebrew", "apt", "dnf", "direct"):
                result = subprocess.run(
                    [
                        str(executable),
                        operation,
                        str(self.app),
                        str(self.candidate),
                        owner,
                        self.request["update_id"],
                        self.request["candidate_sha256"],
                    ],
                    input=b"complete\n",
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual((result.returncode, result.stdout, result.stderr), (75, b"", b""))
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), before)
        self.assertFalse((self.root / "control").exists())
        self.assertFalse(self.marker.exists())

    def test_macos_installer_channel_closes_on_exec_and_handles_peer_departure(self):
        source = self.root / "channel-probe.cpp"
        source.write_text(r"""
#include "package_linux/manager_session.cpp"
int main() {
    int pair[2];
    if (branespace::package_linux::coordinator_channel(pair)) return 1;
    for (int fd : pair) if (!(fcntl(fd, F_GETFD) & FD_CLOEXEC)) return 2;
    ::close(pair[1]);
    errno = 0;
    auto sent = send(pair[0], "x", 1, 0);
    auto reason = errno;
    ::close(pair[0]);
    return sent == -1 && reason == EPIPE ? 0 : 3;
}
""")
        executable = self.root / "channel-probe"
        subprocess.run(
            [
                "/usr/bin/c++",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-std=c++20",
                "-I",
                str(Path(__file__).resolve().parents[4] / "tools/web_shell"),
                str(source),
                str(Path(self.build.name) / "fingerprint.o"),
                "-o",
                str(executable),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
        result = subprocess.run([str(executable)], capture_output=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))

    def test_macos_journal_flush_is_atomic_and_retains_prior_state_on_write_failure(self):
        source = self.root / "journal-probe.c"
        source.write_text(r"""
#include "package_linux/transaction.c"
int main(int argc, char **argv) {
    if (argc != 2) return 1;
    struct brane_package_transaction transaction = {
        .journal = open(argv[1], O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    };
    if (transaction.journal < 0 || !phase(&transaction, "prepared")) return 2;
    if (chmod(argv[1], 0500)) return 3;
    int changed = phase(&transaction, "stopping");
    int restored = chmod(argv[1], 0700);
    close(transaction.journal);
    return changed || restored || transaction.phase != BRANE_PACKAGE_UNKNOWN ? 4 : 0;
}
""")
        executable = self.root / "journal-probe"
        objects = [path for path in self.c_objects if Path(path).stem != "transaction"]
        subprocess.run(
            [
                "/usr/bin/cc",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-I",
                str(Path(__file__).resolve().parents[4] / "tools/web_shell"),
                str(source),
                *map(str, objects),
                "-o",
                str(executable),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
        journal = self.root / "journal"
        journal.mkdir(mode=0o700)
        try:
            result = subprocess.run(
                [str(executable), str(journal)], capture_output=True, timeout=10
            )
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))
            self.assertEqual([path.name for path in journal.iterdir()], ["state"])
            self.assertEqual((journal / "state").read_bytes(), b"prepared\n")
            self.assertEqual((journal / "state").stat().st_mode & 0o777, 0o600)
        finally:
            journal.chmod(0o700)

    def test_shared_transaction_entry_requires_its_private_root_helper(self):
        for operation in ("transaction", "repair", "restore"):
            arguments = [
                "--branespace-package-" + operation,
                str(self.app),
                str(self.candidate),
                "homebrew",
                self.request["update_id"],
                self.request["previous_sha256"],
                self.request["candidate_sha256"],
            ]
            for executable in (self.guard, self.binaries / "BranespaceCLI"):
                result = subprocess.run(
                    [str(executable), *arguments], input=b"", capture_output=True, timeout=5
                )
                self.assertEqual((result.returncode, result.stdout, result.stderr), (75, b"", b""))
        self.assertFalse(self.marker.exists())
        self.assertFalse((self.root / f".{self.app.name}.branespace-package-updates").exists())

    def test_shared_retirement_entry_requires_its_private_root_helper(self):
        arguments = ["--branespace-package-retire", str(self.app), self.request["update_id"]]
        for executable in (self.guard, self.binaries / "BranespaceCLI"):
            result = subprocess.run(
                [str(executable), *arguments], input=b"", capture_output=True, timeout=5
            )
            self.assertEqual((result.returncode, result.stdout, result.stderr), (75, b"", b""))
        self.assertFalse(self.marker.exists())

    def test_native_removal_refuses_ordinary_authority_before_loading_python(self):
        marker = self.root / "unexpected-python"
        runtime = self.resources / "runtime/bin/python3.14"
        runtime.write_text("#!/bin/sh\nprintf called > " + shlex.quote(str(marker)) + "\n")
        for arguments in (
            ["--branespace-package-remove", str(self.app), "1.0", self.request["update_id"]],
            ["--branespace-finish-package-removal"],
        ):
            for executable in (self.guard, self.binaries / "BranespaceCLI"):
                with self.subTest(arguments=arguments, executable=executable):
                    result = subprocess.run(
                        [str(executable), *arguments], capture_output=True, timeout=5
                    )
                    self.assertEqual((result.returncode, result.stdout), (126, b""))
                    self.assertIn(b"administrator authority", result.stderr)
                    self.assertFalse(marker.exists())
                    self.assertTrue(self.app.is_dir())
                    self.assertFalse(self.marker.exists())
                    self.assertFalse(
                        (self.app.parent / f".{self.app.name}.branespace-removal-recovery").exists()
                    )

    def test_package_guard_does_not_grant_replacement_authority_to_an_ordinary_owner(self):
        for mode in ("begin", "resume"):
            raw = self.request_bytes(owner="homebrew", mode=mode)
            result = subprocess.run(
                [str(self.guard), "--branespace-application-guard", str(len(raw))],
                input=raw,
                capture_output=True,
                timeout=5,
            )
            self.assertEqual((result.returncode, result.stdout), (126, b""))
            self.assertIn(b"installation owner", result.stderr)
            self.assertFalse(self.marker.exists())

    def test_unprivileged_requests_cannot_load_package_update_python(self):
        marker = self.root / "unexpected-python"
        runtime = self.resources / "runtime/bin/python3.14"
        runtime.write_text("#!/bin/sh\nprintf called > " + shlex.quote(str(marker)) + "\n")
        for option in (
            "--branespace-package-owner-update",
            "--branespace-package-owner-repair",
            "--branespace-package-owner-retirement",
            "--branespace-homebrew-owner",
        ):
            for name in ("BranespaceCLI", "Branespace"):
                for extra in ([], ["unexpected"]):
                    arguments = [str(self.binaries / name), option, *extra]
                    with self.subTest(arguments=arguments):
                        result = subprocess.run(
                            arguments, input=b"", capture_output=True, timeout=5
                        )
                        self.assertNotEqual(result.returncode, 0)
                        parent, child = socket.socketpair()
                        with parent, child:
                            result = subprocess.run(
                                arguments,
                                stdin=child,
                                stdout=child,
                                stderr=subprocess.PIPE,
                                timeout=5,
                            )
                        self.assertNotEqual(result.returncode, 0)
                        self.assertFalse(marker.exists())

    def test_python_entry_independently_refuses_an_ordinary_socket_parent(self):
        source = Path(__file__).resolve().parents[4]
        for module, function, arguments in (
            ("direct_update", "_package_owner_update_main", "['--package-owner-update']"),
            ("updates", "_package_owner_retirement_main", "['--package-owner-retirement']"),
            ("homebrew.worker", "main", "[]"),
        ):
            script = (
                f"import sys;sys.path.insert(0,{str(source)!r});"
                f"from branespace.app.runtime.custody.{module} import {function};"
                f"sys.argv=['fixture',*{arguments},sys.argv[1]];"
                f"raise SystemExit({function}())"
            )
            parent, child = socket.socketpair()
            with parent, child:
                result = subprocess.run(
                    [sys.executable, "-I", "-B", "-c", script, str(self.app)],
                    stdin=child,
                    stdout=child,
                    stderr=subprocess.PIPE,
                    timeout=10,
                )
            self.assertEqual((result.returncode, result.stderr), (1, b""))


@unittest.skipUnless(sys.platform == "darwin" and os.getuid() != 0, "native macOS authentication")
class PackageAuthenticationTests(NativeApplicationGuardFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        source = Path(cls.build.name) / "authentication-probe.cpp"
        source.write_text(r"""
#include "homebrew/native/authentication.cpp"
#include <iostream>
int main(int argc, char **argv) {
    using namespace branespace::package_macos;
    try {
        if (argc >= 3 && (std::string(argv[1]) == "command" || std::string(argv[1]) == "timeout")) {
            std::vector<std::string> args(argv + 2, argv + argc);
            std::cout << command(args, std::string(argv[1]) == "timeout" ? 200 : 2000);
        } else if (argc == 3 && std::string(argv[1]) == "assessment") {
            notarized_result(read_file(argv[2], 65536));
        } else if (argc == 10) {
            ReleasePins pins{argv[3], argv[4], argv[5], argv[6], argv[7], argv[8], argv[9]};
            if (std::string(argv[1]) == "labels") { validate_pins(pins); coordinates(argv[2], pins); }
            else if (std::string(argv[1]) == "host") { validate_pins(pins); host_support(pins); }
            else if (std::string(argv[1]) == "authenticate") std::cout << authenticate_application(argv[2], pins);
            else return 126;
        } else return 126;
        return 0;
    } catch (const std::exception &error) { std::cerr << error.what(); return 75; }
}
""")
        cls.auth_probe = Path(cls.build.name) / "authentication-probe"
        subprocess.run(
            [
                "/usr/bin/c++",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-std=c++20",
                "-framework",
                "CoreFoundation",
                "-I",
                str(Path(__file__).resolve().parents[4] / "tools/web_shell"),
                str(source),
                str(Path(cls.build.name) / "files.o"),
                str(Path(cls.build.name) / "fingerprint.o"),
                "-o",
                str(cls.auth_probe),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )

    def setUp(self):
        super().setUp()
        self.record = b'{"fixture":"inert authentication labels, not a qualified release"}'
        release = self.resources / "release"
        release.mkdir()
        (release / "shell-compatibility.json").write_bytes(self.record)
        self.info = {
            "CFBundleIdentifier": "ai.branespace.desktop",
            "CFBundleExecutable": "Branespace",
            "CFBundlePackageType": "APPL",
            "BranespaceReleaseVersion": "0.1.0rc1",
            "CFBundleVersion": "1",
            "BranespaceArchitecture": host_platform.machine(),
            "BranespaceTargetOSVersion": host_platform.mac_ver()[0],
            "LSMinimumSystemVersion": host_platform.mac_ver()[0],
            "BranespaceCompatibilitySHA256": "sha256:" + hashlib.sha256(self.record).hexdigest(),
        }
        self.info_path = self.app / "Contents/Info.plist"
        self.info_path.write_bytes(plistlib.dumps(self.info))
        self.pins = [
            "5CB3KJH4XF",
            "0.1.0rc1",
            "1",
            host_platform.machine(),
            host_platform.mac_ver()[0],
            "",
            hashlib.sha256(self.record).hexdigest(),
        ]

    def probe(self, mode, *, pins=None, success=True):
        result = subprocess.run(
            [str(self.auth_probe), mode, str(self.app), *(self.pins if pins is None else pins)],
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0 if success else 75, result.stderr.decode())
        return result

    def test_exact_coordinate_labels_and_record_bytes_are_required(self):
        self.probe("labels")
        for field, wrong in (
            ("CFBundleIdentifier", "another.app"),
            ("CFBundleVersion", 1),
            ("BranespaceArchitecture", "other"),
            ("BranespaceReleaseVersion", "0.2.0"),
        ):
            with self.subTest(field=field):
                self.info_path.write_bytes(plistlib.dumps(self.info | {field: wrong}))
                self.probe("labels", success=False)
        self.info_path.write_bytes(plistlib.dumps(self.info))
        (self.resources / "release/shell-compatibility.json").write_bytes(self.record + b" ")
        self.probe("labels", success=False)

    def test_runtime_interval_and_legacy_exact_host_rules_remain_distinct(self):
        self.probe("host")
        pins = self.pins.copy()
        pins[4], pins[5] = "1.0", "99.0"
        self.info.update(
            BranespaceTargetOSVersion="1.0",
            LSMinimumSystemVersion="1.0",
            BranespaceRuntimeAdmission="bounded-v2",
            BranespaceOSMaximumExclusive="99.0",
        )
        self.info_path.write_bytes(plistlib.dumps(self.info))
        self.probe("labels", pins=pins)
        self.probe("host", pins=pins)
        pins[4] = self.pins[4]
        self.probe("host", pins=pins)  # The lower bound is inclusive.
        self.info.update(
            BranespaceTargetOSVersion=self.pins[4], LSMinimumSystemVersion=self.pins[4]
        )
        self.info_path.write_bytes(plistlib.dumps(self.info))
        self.probe("labels", success=False)
        for lower, upper in (
            ("01.0", "99.0"),
            ("99.0", "99.0"),
            ("1.0", "2.0"),
            ("1.0", self.pins[4]),
            ("99.0", ""),
        ):
            with self.subTest(lower=lower, upper=upper):
                pins[4], pins[5] = lower, upper
                self.probe("host", pins=pins, success=False)
        pins = self.pins.copy()
        pins[3] = "x86_64" if self.pins[3] == "arm64" else "arm64"
        self.probe("host", pins=pins, success=False)

    def test_unsigned_or_adhoc_code_cannot_borrow_valid_labels(self):
        result = self.probe("authenticate", success=False)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"Platform verification rejected", result.stderr)

    def test_notarization_requires_boolean_verdict_and_named_authority(self):
        expected = {
            "assessment:verdict": True,
            "assessment:authority": {"assessment:authority:source": "Notarized Developer ID"},
        }
        evidence = self.root / "assessment.plist"
        for verdict, authority, success in (
            (True, "Notarized Developer ID", True),
            (False, "Notarized Developer ID", False),
            ("true", "Notarized Developer ID", False),
            (True, "Developer ID", False),
        ):
            with self.subTest(verdict=verdict, authority=authority):
                value = expected | {
                    "assessment:verdict": verdict,
                    "assessment:authority": {"assessment:authority:source": authority},
                }
                evidence.write_bytes(plistlib.dumps(value))
                result = subprocess.run(
                    [str(self.auth_probe), "assessment", str(evidence)],
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, 0 if success else 75, result.stderr.decode())

    def test_native_verifier_clears_environment_and_rejects_failed_or_excessive_output(self):
        import fcntl

        result = subprocess.run(
            [str(self.auth_probe), "command", "/usr/bin/env"],
            capture_output=True,
            timeout=5,
            env=dict(os.environ, BRANE_AUTH_FIXTURE="must-not-reach-child"),
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(
            set(result.stdout.splitlines()), {b"PATH=/usr/bin:/bin:/usr/sbin:/sbin", b"LC_ALL=C"}
        )
        with self.info_path.open("rb") as metadata:
            descriptor = fcntl.fcntl(metadata.fileno(), fcntl.F_DUPFD, 100)
            try:
                result = subprocess.run(
                    [
                        str(self.auth_probe),
                        "command",
                        "/bin/sh",
                        "-c",
                        'test ! -e "/dev/fd/$1"',
                        "fixture",
                        str(descriptor),
                    ],
                    capture_output=True,
                    pass_fds=(descriptor,),
                    timeout=5,
                )
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                os.fstat(descriptor)  # The verifier cannot close its caller's descriptor.
            finally:
                os.close(descriptor)
        for command in (("/usr/bin/false",), ("/usr/bin/head", "-c", "65537", "/dev/zero")):
            result = subprocess.run(
                [str(self.auth_probe), "command", *command], capture_output=True, timeout=5
            )
            self.assertEqual(result.returncode, 75)
            self.assertEqual(result.stdout, b"")

    def test_timed_out_verifier_is_reaped_when_its_output_closed_early(self):
        pid_path = self.root / "verifier-pid"
        result = subprocess.run(
            [
                str(self.auth_probe),
                "timeout",
                "/bin/sh",
                "-c",
                'echo $$ > "$1"; exec 1>&-; /bin/sleep 10',
                "fixture",
                str(pid_path),
            ],
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 75)
        self.assertIn(b"timed out", result.stderr)
        pid = int(pid_path.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)


if __name__ == "__main__":
    unittest.main()
