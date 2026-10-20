"""Exercise the actual Linux updater helper, without release/package authority."""

import hashlib
import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.custody.application_guard import (
    ApplicationUpdateIntent,
    NativeApplicationGuard,
)
from branespace.app.runtime.desktop import bundles
from branespace.app.runtime.desktop.files import DesktopServiceError
from tools.web_shell.linux.launcher import install_launcher


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


@unittest.skipUnless(sys.platform == "linux", "Real Linux native updater protocol")
class LinuxNativeGuardClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = tempfile.TemporaryDirectory(prefix="brane-linux-client-")
        cls.addClassCleanup(build.cleanup)
        root = Path(build.name).resolve()
        app = root / "build"
        app.mkdir(mode=0o700)
        install_launcher(app, workspace=root)
        cls.binary = app / "bin/branespace"
        linux = Path(__file__).resolve().parents[4] / "tools/web_shell/linux"
        source = root / "fingerprint_probe.c"
        source.write_text(
            '#include "fingerprint.h"\n#include "sha256.h"\n#include <stdio.h>\n'
            "int main(int argc, char **argv) { char output[65];\n"
            "if (argc == 2) { if (!branespace_linux_fingerprint(argv[1], output)) return 2; }\n"
            "else { brane_sha256 hash; brane_sha256_init(&hash); unsigned char bytes[17]; size_t n;\n"
            "while ((n = fread(bytes, 1, sizeof(bytes), stdin))) brane_sha256_update(&hash, bytes, n);\n"
            "if (ferror(stdin)) return 2;\nbrane_sha256_hex(&hash, output); }\n"
            "puts(output); return 0; }\n"
        )
        cls.probe = root / "fingerprint_probe"
        compiled = subprocess.run(
            [
                "/usr/bin/cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-I",
                str(linux),
                str(source),
                str(linux / "fingerprint.c"),
                "-o",
                str(cls.probe),
            ],
            capture_output=True,
            timeout=30,
        )
        if compiled.returncode:
            raise AssertionError(compiled.stderr.decode())

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.root / 'Branespace user’s "应用" 🛰 \\ app'
        (self.app / "bin").mkdir(parents=True)
        for name in ("branespace", "branespace-desktop"):
            path = self.app / "bin" / name
            shutil.copyfile(self.binary, path)
            path.chmod(0o700)
        python = self.app / "runtime/bin/python3.14"
        python.parent.mkdir(parents=True)
        python.write_text('#!/bin/sh\nprintf "RUNTIME\\n"\nexec /bin/cat\n')
        python.chmod(0o700)
        desktop = self.app / "desktop/desktop_ui.py"
        desktop.parent.mkdir()
        desktop.write_text("# Native entry fixture; no real Python runtime is loaded.\n")
        (self.app / "version").write_text("old")
        for length in (0, 1, 55, 56, 63, 64, 65, 127, 128, 129, 65537):
            (self.app / f"bytes-{length}").write_bytes((bytes(range(256)) * 257)[:length])
        (self.app / 'quote"-newline\n-tab\t-ü-🛰').write_text("Unicode and JSON escaping")
        (self.app / "version-link").symlink_to("version")
        self.candidate = self.root / "candidate"
        shutil.copytree(self.app, self.candidate, symlinks=True)
        (self.candidate / "version").write_text("new")
        staging = self.root / "staging"
        staging.mkdir(mode=0o700)
        self.helper = staging / "BranespacePackageGuard"
        shutil.copyfile(self.binary, self.helper)
        self.helper.chmod(0o500)
        self.intent = ApplicationUpdateIntent(
            self.app,
            "direct",
            str(uuid4()),
            bundles.fingerprint(self.app),
            bundles.fingerprint(self.candidate),
            "a" * 64,
        )
        self.marker = self.root / f".{self.app.name}.branespace-update-pending"
        self.receipt = (
            self.root / f".{self.app.name}.branespace-update-completed-{self.intent.update_id}"
        )

    def client(self, *, mode="begin", intent=None):
        return NativeApplicationGuard(self.helper, intent or self.intent, mode=mode, timeout=10)

    def replace_application(self):
        self.app.rename(self.root / "old")
        self.candidate.rename(self.app)

    def assert_entries_held(self):
        for name in ("branespace", "branespace-desktop"):
            with self.subTest(entry=name):
                result = subprocess.run(
                    [str(self.app / "bin" / name)], input=b"", capture_output=True, timeout=5
                )
                self.assertEqual((result.returncode, result.stdout), (126, b""))
                self.assertIn(b"update is unfinished", result.stderr)

    def test_replacement_completion_and_readback_without_loading_python(self):
        with self.client() as client:
            self.assertEqual(client.state, "held")
            self.assertEqual(self.marker.read_bytes(), canonical(self.intent.payload()))
            self.assert_entries_held()
            self.replace_application()
            client.verify_candidate()
            self.assertEqual(client.state, "candidate_bytes_verified")
            self.assert_entries_held()
            client.complete()
            client.require_completed()
        self.assertFalse(self.marker.exists())
        self.assertEqual(json.loads(self.receipt.read_bytes()), self.intent.payload())
        result = subprocess.run(
            [str(self.app / "bin/branespace")], input=b"", capture_output=True, timeout=5
        )
        self.assertEqual((result.returncode, result.stdout), (0, b"RUNTIME\n"))

    def test_complete_rechecks_bytes_and_never_releases_changed_candidate(self):
        with self.client() as client:
            with self.assertRaisesRegex(DesktopServiceError, "application_candidate_unverified"):
                client.complete()
            self.replace_application()
            client.verify_candidate()
            (self.app / "version").write_text("changed after verification")
            with self.assertRaises(DesktopServiceError):
                client.complete()
            self.assertEqual(client.state, "unconfirmed")
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.receipt.exists())
        self.assert_entries_held()

    def test_controller_loss_and_absent_application_require_exact_resume(self):
        with self.client():
            self.app.rename(self.root / "old")
        original = self.marker.read_bytes()
        with (
            self.assertRaises(DesktopServiceError),
            self.client(mode="resume", intent=replace(self.intent, registrations_sha256="b" * 64)),
        ):
            self.fail("different consumer inventory acquired the pending update")
        self.assertEqual(self.marker.read_bytes(), original)
        with self.client(mode="resume") as client:
            self.candidate.rename(self.app)
            self.assert_entries_held()
            client.verify_candidate()
            client.complete()
        with self.client(mode="resume") as readback:
            self.assertEqual(readback.state, "completed")

    def test_previous_digest_mismatch_preserves_attention_hold(self):
        with (
            self.assertRaises(DesktopServiceError),
            self.client(intent=replace(self.intent, previous_sha256="b" * 64)),
        ):
            self.fail("changed previous bytes were admitted")
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.receipt.exists())
        self.assert_entries_held()

    def test_completed_receipt_does_not_admit_later_tampering(self):
        with self.client() as client:
            self.replace_application()
            client.verify_candidate()
            client.complete()
        (self.app / "version").write_text("changed after completion")
        with self.assertRaises(DesktopServiceError), self.client(mode="resume"):
            self.fail("completion receipt was accepted without checking bytes")
        self.assertFalse(self.marker.exists())

    def request_bytes(self):
        return canonical(
            self.intent.payload()
            | {
                "schema": "branespace.application_guard_request.v1",
                "mode": "begin",
            }
        )

    def test_raw_entry_rejects_malformed_requests_and_mutable_helper(self):
        valid = self.request_bytes()
        requests = [
            valid + b" ",
            valid.replace(b'"owner":"direct"', b'"owner":"homebrew"'),
            valid.replace(b'"mode":"begin"', b'"mode":"begin","mode":"resume"'),
            valid.replace(b'"application":', b'"unexpected":'),
            valid.replace(b"Branespace", b"Brane\xc0\xafspace", 1),
            valid.replace(b'"owner":"direct"', b'"owner":"direct"\x00'),
            valid.replace(
                self.intent.candidate_sha256.encode(), self.intent.previous_sha256.encode()
            ),
        ]
        for raw in requests:
            with self.subTest(raw_length=len(raw)):
                result = subprocess.run(
                    [str(self.helper), "--branespace-application-guard", str(len(raw))],
                    input=raw,
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual((result.returncode, result.stdout), (75, b""))
                self.assertFalse(self.marker.exists())
        self.helper.chmod(0o700)
        result = subprocess.run(
            [str(self.helper), "--branespace-application-guard", str(len(valid))],
            input=valid,
            capture_output=True,
            timeout=5,
        )
        self.assertEqual((result.returncode, result.stdout), (75, b""))
        self.assertFalse(self.marker.exists())

    def test_identical_digest_intents_are_only_valid_for_native_package_owners(self):
        with self.assertRaisesRegex(DesktopServiceError, "invalid_application_update"):
            replace(self.intent, candidate_sha256=self.intent.previous_sha256)
        for owner in ("apt", "dnf"):
            intent = replace(self.intent, owner=owner, candidate_sha256=self.intent.previous_sha256)
            self.assertEqual(intent.previous_sha256, intent.candidate_sha256)
            self.assertNotEqual(intent.selection_digest, self.intent.selection_digest)

    def test_lost_completion_reply_can_only_be_read_back(self):
        with self.client() as client:
            self.replace_application()
            client.verify_candidate()
            command = canonical(
                {
                    "operation": "complete_update",
                    "schema": "branespace.application_guard_command.v1",
                    "update_id": self.intent.update_id,
                }
            )
            # The helper finishes its durable write but its caller discards the
            # reply. No automatic retry or second completion command follows.
            client._process.stdin.write(len(command).to_bytes(4, "big") + command)
            self.assertTrue(select.select([client._process.stdout], [], [], 5)[0])
            client._process.wait(timeout=5)
        with self.client(mode="resume") as readback:
            self.assertEqual(readback.state, "completed")

    def test_native_command_rejects_wrong_identity_and_extra_fields_without_releasing_hold(self):
        valid = {
            "operation": "complete_update",
            "schema": "branespace.application_guard_command.v1",
            "update_id": self.intent.update_id,
        }
        commands = [
            canonical(valid | {"update_id": str(uuid4())}),
            canonical(valid | {"unexpected": True}),
            canonical(valid).replace(b'"complete_update"', b'"cancel_update"'),
            b"x" * 4097,
        ]
        for index, command in enumerate(commands):
            with (
                self.subTest(index=index),
                self.client(mode="resume" if index else "begin") as client,
            ):
                client._process.stdin.write(len(command).to_bytes(4, "big") + command)
                self.assertEqual(client._process.wait(timeout=5), 75)
            self.assertEqual(self.marker.read_bytes(), canonical(self.intent.payload()))
            self.assertFalse(self.receipt.exists())
            self.assert_entries_held()

    def test_native_helper_rejects_application_copy_hardlink_and_writable_ancestor(self):
        raw = self.request_bytes()
        inside = self.app / "staging"
        inside.mkdir(mode=0o700)
        redirected = self.root / "mutable-ancestor"
        redirected.mkdir(mode=0o777)
        redirected.chmod(0o777)
        (redirected / "private").mkdir(mode=0o700)
        hardlink = self.helper.with_name("extra-link")
        for parent in (inside, redirected / "private", self.helper.parent):
            with self.subTest(parent=parent.name):
                target = parent / "BranespacePackageGuard"
                if target == self.helper:
                    os.link(self.helper, hardlink)
                else:
                    shutil.copyfile(self.helper, target)
                    target.chmod(0o500)
                result = subprocess.run(
                    [str(target), "--branespace-application-guard", str(len(raw))],
                    input=raw,
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual((result.returncode, result.stdout), (75, b""))
                self.assertFalse(self.marker.exists())

    def test_sha256_known_answers_and_stream_boundaries(self):
        vectors = [
            b"",
            b"abc",
            b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
            b"a" * 1_000_000,
            bytes(range(256)) * 257,
            *(b"x" * length for length in (1, 55, 56, 63, 64, 65, 127, 128, 129)),
        ]
        for raw in vectors:
            with self.subTest(length=len(raw)):
                result = subprocess.run(
                    [str(self.probe)], input=raw, capture_output=True, timeout=5
                )
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout.strip().decode(), hashlib.sha256(raw).hexdigest())

    def test_fingerprint_matches_python_and_rejects_unsafe_nodes(self):
        result = subprocess.run([str(self.probe), str(self.app)], capture_output=True, timeout=5)
        self.assertEqual(
            (result.returncode, result.stdout.strip().decode()), (0, self.intent.previous_sha256)
        )
        node = self.app / "invalid"
        for kind in ("escape", "hardlink", "fifo", "writable", "invalid_utf8"):
            with self.subTest(kind=kind):
                if kind == "escape":
                    node.symlink_to("../staging")
                elif kind == "hardlink":
                    os.link(self.app / "version", node)
                elif kind == "fifo":
                    os.mkfifo(node)
                elif kind == "writable":
                    node.touch(mode=0o666)
                    node.chmod(0o666)
                else:
                    node = self.app / os.fsdecode(b"invalid\xff")
                    node.touch()
                result = subprocess.run(
                    [str(self.probe), str(self.app)], capture_output=True, timeout=5
                )
                self.assertEqual((result.returncode, result.stdout), (2, b""))
                node.unlink()
