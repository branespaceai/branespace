"""Real native application custody; disposable bytes are not release authentication."""

import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.desktop import bundles
from tests.unit.release.web_shell_delivery.posix.fixtures import (
    NativeApplicationGuardFixture,
    await_fixture_startup_line,
)
from tools.web_shell.distribution import desktop_app


@unittest.skipUnless(sys.platform == "darwin", "Native macOS package custody")
class NativeApplicationGuardClientTests(NativeApplicationGuardFixture, unittest.TestCase):
    def setUp(self):
        from branespace.app.runtime.custody.application_guard import ApplicationUpdateIntent

        super().setUp()
        self.intent = ApplicationUpdateIntent(
            **{
                key: Path(value) if key == "application" else value
                for key, value in self.request.items()
                if key not in ("schema", "mode")
            }
        )

    def client(self, **kwargs):
        from branespace.app.runtime.custody.application_guard import NativeApplicationGuard

        return NativeApplicationGuard(self.guard, self.intent, timeout=10, **kwargs)

    def test_consumer_inventory_refuses_user_owned_namespace_before_loading_python(self):
        command = self.binaries / "BranespaceCLI"
        registration = "ai.branespace.desktop." + "a" * 24
        for arguments in (("initialize",), ("observe", registration), ("unknown",)):
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    [str(command), "--branespace-package-consumers", *arguments],
                    input=b"",
                    capture_output=True,
                    timeout=5,
                    check=True,
                )
                self.assertEqual((result.stdout, result.stderr), (b"-1\n", b""))
        self.assertFalse((self.root / f".{self.app.name}.branespace-consumers").exists())

    def test_owner_inspection_uses_the_fixed_read_only_module_and_bundle(self):
        runtime = self.app / "Contents/Resources/runtime/bin/python3.14"
        runtime.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        command = self.binaries / "BranespaceCLI"
        for operation in ("inspect", "preflight"):
            option = "--branespace-package-owner-" + operation
            result = subprocess.run(
                [str(command), option],
                input=b"",
                capture_output=True,
                timeout=5,
                check=True,
            )
            self.assertEqual(result.stderr, b"")
            self.assertEqual(
                result.stdout.decode().splitlines(),
                [
                    "-I",
                    "-B",
                    "-m",
                    "branespace.app.runtime.custody.registrations",
                    "--package-owner-" + operation,
                    str(self.app),
                ],
            )
            for executable, extra in (
                (command, ["another-home"]),
                (command.with_name("Branespace"), []),
            ):
                denied = subprocess.run(
                    [str(executable), option, *extra],
                    input=b"",
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual((denied.returncode, denied.stdout), (126, b""))

    def test_native_posix_fingerprint_matches_the_macos_bundle(self):
        source = Path(desktop_app.__file__).resolve().parent.parent / "linux"
        harness = self.root / "fingerprint.c"
        harness.write_text(
            '#include "fingerprint.h"\n#include <stdio.h>\n'
            "int main(int argc, char **argv) { char hash[65]; "
            "if (argc != 2 || !branespace_linux_fingerprint(argv[1], hash)) return 75; "
            "puts(hash); return 0; }\n"
        )
        probe = self.root / "fingerprint"
        subprocess.run(
            [
                "/usr/bin/cc",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-I",
                str(source),
                str(source / "fingerprint.c"),
                str(harness),
                "-o",
                str(probe),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        contents = self.app / "Contents/Resources"
        (contents / 'quoted-"-žluťoučký.txt').write_bytes(b"disposable byte comparison")
        link = contents / "relative-link"
        link.symlink_to("runtime/bin/python3.14")
        result = subprocess.run(
            [str(probe), str(self.app)], check=True, capture_output=True, timeout=5
        )
        self.assertEqual(result.stdout.decode().strip(), bundles.fingerprint(self.app))
        link.unlink()
        link.symlink_to(harness)
        self.assertEqual(
            subprocess.run([str(probe), str(self.app)], capture_output=True, timeout=5).returncode,
            75,
        )

    def test_exact_replacement_and_completion_then_independent_readback(self):
        import hashlib

        with self.client() as client:
            self.assertEqual(client.state, "held")
            self.assertEqual(
                client.intent.selection_digest,
                hashlib.sha256(self.marker.read_bytes()).hexdigest(),
            )
            self.assert_entry_held()
            self.replace_candidate()
            client.verify_candidate()
            self.assertEqual(client.state, "candidate_bytes_verified")
            self.assert_entry_held()
            client.complete()
            self.assertEqual(client.state, "completed")
            self.assertFalse(self.marker.exists())
        with self.client(mode="resume") as readback:
            self.assertEqual(readback.state, "completed")
            self.assertEqual(
                json.loads(self.completion_receipt().read_bytes()), self.intent.payload()
            )

    def test_completion_requires_candidate_check_and_checks_bytes_again(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError

        with self.client() as client:
            with self.assertRaisesRegex(DesktopServiceError, "application_candidate_unverified"):
                client.complete()
            self.replace_candidate()
            client.verify_candidate()
            (self.app / "Contents/Resources/candidate-version.txt").write_text("changed")
            with self.assertRaises(DesktopServiceError):
                client.complete()
            self.assertEqual(client.state, "unconfirmed")
            with self.assertRaises(DesktopServiceError):
                client.complete()
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.completion_receipt().exists())
        self.assert_entry_held()

    def test_controller_loss_preserves_hold_and_requires_explicit_exact_resume(self):
        from dataclasses import replace

        from branespace.app.runtime.desktop.files import DesktopServiceError

        with self.client():
            self.replace_candidate()
        self.assertTrue(self.marker.exists())
        self.assert_entry_held()
        original = self.intent
        self.intent = replace(original, registrations_sha256="d" * 64)
        with self.assertRaises(DesktopServiceError), self.client(mode="resume"):
            self.fail("changed intent was accepted")
        self.intent = original
        with self.client(mode="resume") as client:
            client.verify_candidate()
            client.complete()
        self.assertFalse(self.marker.exists())

    def test_lost_completion_reply_never_repeats_mutation(self):
        from unittest.mock import patch

        from branespace.app.runtime.desktop.files import DesktopServiceError

        with self.client() as client:
            self.replace_candidate()
            client.verify_candidate()
            read = client._read_result

            def lose_reply(deadline):
                self.assertEqual(read(deadline), "completed")
                raise TimeoutError("disposable lost acknowledgement")

            with (
                patch.object(client, "_read_result", side_effect=lose_reply),
                self.assertRaises(DesktopServiceError),
            ):
                client.complete()
            self.assertEqual(client.state, "unconfirmed")
            with self.assertRaises(DesktopServiceError):
                client.complete()
        with self.client(mode="resume") as readback:
            self.assertEqual(readback.state, "completed")

    def test_resume_retains_custody_while_application_files_are_missing(self):
        from dataclasses import replace

        with self.client():
            self.app.rename(self.root / "Retained.app")
        # Reconstruct the persisted intent, as a new updater process would.
        self.intent = replace(self.intent)
        with self.client(mode="resume") as client:
            self.assertEqual(client.state, "held")
            self.assertFalse(self.app.exists())
            shutil.copytree(self.candidate, self.app)
            client.verify_candidate()
            client.complete()
        self.assertFalse(self.marker.exists())

    def test_dead_helper_cannot_authorize_completion(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError

        with self.client() as client:
            self.replace_candidate()
            client.verify_candidate()
            client._process.kill()
            client._process.wait(timeout=5)
            with self.assertRaises(DesktopServiceError):
                client.complete()
        self.assert_entry_held()
        self.assertFalse(self.completion_receipt().exists())

    def test_invalid_helper_is_rejected_before_execution(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError

        self.guard.chmod(0o700)
        with self.assertRaises(DesktopServiceError), self.client():
            self.fail("mutable helper was accepted")
        self.assertFalse(self.marker.exists())

    def test_response_validation_is_closed_and_bounded(self):
        import time
        from types import SimpleNamespace

        from branespace.app.runtime.desktop.files import DesktopServiceError

        valid = {
            "schema": "branespace.application_guard_result.v1",
            "update_id": self.intent.update_id,
            "state": "held",
            "resumed": False,
        }

        def encode(value):
            return json.dumps(value, sort_keys=True, separators=(",", ":")).encode() + b"\n"

        responses = [
            encode(valid | {"update_id": str(uuid4())}),
            encode(valid | {"resumed": 0}),
            encode(valid | {"extra": True}),
            encode(valid | {"state": {}}),
            b'{"state":"held","state":"completed"}\n',
            b"[]\n",
            b"x" * 4097,
            encode(valid) + encode(valid),
            b"",
        ]
        for raw in responses:
            with self.subTest(raw=raw[:60]):
                reader, writer = os.pipe()
                with os.fdopen(reader, "rb", buffering=0) as stream:
                    os.write(writer, raw)
                    os.close(writer)
                    client = self.client()
                    client._process = SimpleNamespace(stdout=stream)
                    with self.assertRaises((DesktopServiceError, ValueError)):
                        client._read_result(time.monotonic() + 1)


@unittest.skipUnless(sys.platform == "darwin", "Native macOS package custody")
class NativeApplicationGuardTests(NativeApplicationGuardFixture, unittest.TestCase):
    def test_live_native_consumers_postpone_before_creating_an_intent(self):
        for name in ("Branespace", "BranespaceCLI"):
            with self.subTest(image=name):
                process = subprocess.Popen(
                    [str(self.binaries / name)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                self.addCleanup(self.settle, process)
                ready, _, _ = select.select([process.stdout], [], [], 5)
                self.assertTrue(ready)
                self.assertEqual(process.stdout.readline(), b"RUNTIME_READY\n")
                result = self.reject_guard()
                self.assertIn(b"check -2", result.stderr)
                self.assertFalse(self.marker.exists())
                output, error = process.communicate(b"")
                self.assertEqual((process.returncode, output, error), (0, b"", b""))
        guard = self.start_guard()
        self.close_guard(guard)
        self.assert_entry_held()

    def test_both_images_and_pending_intent_remain_exclusively_owned(self):
        import fcntl

        guard = self.start_guard()
        for path in (self.binaries / "Branespace", self.binaries / "BranespaceCLI", self.marker):
            with path.open("rb") as stream, self.assertRaises(BlockingIOError):
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
        value = self.marker.stat()
        self.assertEqual(
            (value.st_uid, value.st_mode & 0o7777, value.st_nlink), (os.getuid(), 0o600, 1)
        )
        stored = json.loads(self.marker.read_bytes())
        expected = self.request | {"schema": "branespace.application_update_intent.v1"}
        expected.pop("mode")
        self.assertEqual(stored, expected)
        self.close_guard(guard)
        self.assert_entry_held()

    def test_native_candidate_fingerprint_matches_python_and_retains_hold(self):
        resources = self.candidate / "Contents/Resources"
        (resources / 'quote"backslash\\line\nŽluťoučký-🌀.txt').write_bytes(
            b"exact candidate bytes\x00"
        )
        (resources / "line\nbreak.txt").write_bytes(b"control-character path")
        (resources / "contained").symlink_to("candidate-version.txt")
        self.request["candidate_sha256"] = bundles.fingerprint(self.candidate)
        guard = self.start_guard()
        self.assertEqual(self.inspect_candidate(guard), "candidate_mismatch")
        self.app.rename(self.root / "Retained.app")
        shutil.copytree(self.candidate, self.app, symlinks=True)
        self.assertEqual(self.inspect_candidate(guard), "candidate_bytes_verified")
        self.assert_entry_held()
        self.assertTrue(self.marker.is_file())
        (self.app / "Contents/Resources/candidate-version.txt").write_text("changed after copy")
        self.assertEqual(self.inspect_candidate(guard), "candidate_mismatch")
        self.assert_entry_held()
        self.close_guard(guard)
        self.assert_entry_held()

    def test_native_candidate_rejects_escaping_links_and_writable_files(self):
        guard = self.start_guard()
        self.app.rename(self.root / "Retained.app")
        shutil.copytree(self.candidate, self.app)
        self.assertEqual(self.inspect_candidate(guard), "candidate_bytes_verified")
        path = self.app / "Contents/Resources/candidate-version.txt"
        content = path.read_bytes()
        path.unlink()
        path.symlink_to(self.root / "outside")
        self.assertEqual(self.inspect_candidate(guard), "candidate_mismatch")
        path.unlink()
        path.write_bytes(content)
        path.chmod(0o666)
        self.assertEqual(self.inspect_candidate(guard), "candidate_mismatch")
        self.close_guard(guard)
        self.assert_entry_held()

    def test_changed_original_bundle_never_reports_ready_or_clears_its_intent(self):
        runtime = self.app / "Contents/Resources/runtime/bin/python3.14"
        runtime.write_text(runtime.read_text() + "# changed after preflight\n")
        result = self.reject_guard()
        self.assertIn(b"Reconcile this update", result.stderr)
        self.assertTrue(self.marker.is_file())
        self.assertEqual(
            json.loads(self.marker.read_bytes())["previous_sha256"], self.request["previous_sha256"]
        )
        self.assert_entry_held()
        resumed = self.start_guard(mode="resume")
        self.assertEqual(self.inspect_candidate(resumed), "candidate_mismatch")
        self.close_guard(resumed)
        self.assert_entry_held()

    def test_candidate_inspection_refuses_a_replaced_guard_inode(self):
        guard = self.start_guard()
        self.app.rename(self.root / "Retained.app")
        shutil.copytree(self.candidate, self.app)
        self.assertEqual(self.inspect_candidate(guard), "candidate_bytes_verified")
        original = self.root / "original-intent"
        self.marker.rename(original)
        self.marker.write_bytes(original.read_bytes())
        self.marker.chmod(0o600)
        self.assertEqual(self.inspect_candidate(guard), "guard_changed")
        self.assertTrue(original.is_file())
        self.assert_entry_held()
        self.close_guard(guard)
        self.assertTrue(self.marker.is_file())

    def test_candidate_inspection_rejects_unbound_and_unknown_commands(self):
        for index, change in enumerate(
            (
                {"update_id": str(uuid4())},
                {"operation": "complete"},
                {"extra": True},
            )
        ):
            with self.subTest(change=change):
                guard = self.start_guard(**({"mode": "resume"} if index else {}))
                command = {
                    "schema": "branespace.application_guard_command.v1",
                    "operation": "verify_candidate",
                    "update_id": self.request["update_id"],
                } | change
                payload = json.dumps(command, sort_keys=True, separators=(",", ":")).encode()
                before = self.marker.read_bytes()
                guard.stdin.write(len(payload).to_bytes(4, "big") + payload)
                guard.stdin.flush()
                self.close_guard(guard)
                self.assertEqual(self.marker.read_bytes(), before)
                self.assert_entry_held()

    def test_verified_completion_releases_entry_and_has_exact_readback(self):
        guard = self.start_guard()
        intent = self.marker.read_bytes()
        self.replace_candidate()
        self.finish_guard(guard)
        self.assertFalse(self.marker.exists())
        receipt = self.completion_receipt()
        self.assertEqual(receipt.read_bytes(), intent)
        self.assertEqual(receipt.stat().st_mode & 0o7777, 0o600)
        result = subprocess.run(
            [str(self.binaries / "BranespaceCLI")], input=b"", capture_output=True, timeout=10
        )
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr), (0, b"RUNTIME_READY\n", b"")
        )
        before = receipt.stat()
        self.assert_completed_readback()
        self.assertEqual(receipt.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(receipt.stat().st_ino, before.st_ino)
        self.assertEqual(bundles.fingerprint(self.app), self.request["candidate_sha256"])

    def test_completion_rechecks_candidate_after_a_successful_inspection(self):
        guard = self.start_guard()
        self.assertEqual(self.inspect_candidate(guard, "complete_update"), "candidate_mismatch")
        self.replace_candidate()
        self.assertEqual(self.inspect_candidate(guard), "candidate_bytes_verified")
        (self.app / "Contents/Resources/candidate-version.txt").write_text("changed")
        self.assertEqual(self.inspect_candidate(guard, "complete_update"), "candidate_mismatch")
        self.assertFalse(self.completion_receipt().exists())
        self.assert_entry_held()
        self.close_guard(guard)

    def test_exact_resume_can_finish_after_guard_loss(self):
        guard = self.start_guard()
        self.replace_candidate()
        self.close_guard(guard)
        self.assert_entry_held()
        resumed = self.start_guard(mode="resume")
        self.finish_guard(resumed)
        self.assert_completed_readback()

    def test_lost_completion_acknowledgement_is_read_back_without_replacement(self):
        guard = self.start_guard()
        self.replace_candidate()
        command = {
            "schema": "branespace.application_guard_command.v1",
            "operation": "complete_update",
            "update_id": self.request["update_id"],
        }
        payload = json.dumps(command, sort_keys=True, separators=(",", ":")).encode()
        # Discard the acknowledgement, as when the installer loses its result.
        guard.communicate(len(payload).to_bytes(4, "big") + payload, timeout=10)
        self.assertEqual(guard.returncode, 0)
        self.assertFalse(self.marker.exists())
        before = self.app.stat()
        self.assert_completed_readback()
        self.assertEqual(self.app.stat().st_ino, before.st_ino)

    def test_incomplete_or_unsafe_receipts_do_not_clear_or_overwrite_the_hold(self):
        guard = self.start_guard()
        self.replace_candidate()
        intent = self.marker.read_bytes()
        receipt = self.completion_receipt()
        outside = self.root / "outside-receipt"
        outside.write_bytes(intent)
        outside.chmod(0o600)
        for index, variant in enumerate(("empty", "changed", "writable", "symlink", "hardlink")):
            with self.subTest(variant=variant):
                if index:
                    guard = self.start_guard(mode="resume")
                if variant == "symlink":
                    receipt.symlink_to(outside)
                elif variant == "hardlink":
                    os.link(outside, receipt)
                else:
                    receipt.write_bytes(
                        b"" if variant == "empty" else b"other" if variant == "changed" else intent
                    )
                    receipt.chmod(0o666 if variant == "writable" else 0o600)
                before = receipt.lstat()
                content = receipt.read_bytes()
                self.assertEqual(
                    self.inspect_candidate(guard, "complete_update"), "completion_unverified"
                )
                _, error = guard.communicate(timeout=5)
                self.assertEqual(guard.returncode, 75, error)
                self.assertEqual(receipt.lstat().st_ino, before.st_ino)
                self.assertEqual(receipt.read_bytes(), content)
                self.assertEqual(self.marker.read_bytes(), intent)
                self.assert_entry_held()
                receipt.unlink()  # Exact owned disposable fixture only.
        self.assertEqual(outside.read_bytes(), intent)

    def test_published_receipt_with_pending_intent_is_still_held_until_completion(self):
        guard = self.start_guard()
        self.replace_candidate()
        self.completion_receipt().write_bytes(self.marker.read_bytes())
        self.completion_receipt().chmod(0o600)
        self.close_guard(guard)
        self.assert_entry_held()
        resumed = self.start_guard(mode="resume")
        self.finish_guard(resumed)
        self.assert_completed_readback()

    def test_completed_receipt_does_not_admit_changed_intent_or_candidate(self):
        guard = self.start_guard()
        self.replace_candidate()
        self.finish_guard(guard)
        for change in (
            {"update_id": str(uuid4())},
            {"candidate_sha256": "d" * 64},
            {"previous_sha256": "e" * 64},
            {"registrations_sha256": "f" * 64},
            {"owner": "homebrew"},
        ):
            with self.subTest(change=change):
                self.reject_guard(mode="resume", **change)
                self.assertFalse(self.marker.exists())
        (self.app / "Contents/Resources/candidate-version.txt").write_text(
            "changed after completion"
        )
        self.reject_guard(mode="resume")
        self.assertFalse(self.marker.exists())

    def test_completed_receipt_cannot_hide_a_later_pending_update(self):
        guard = self.start_guard()
        self.replace_candidate()
        self.finish_guard(guard)
        original = self.request.copy()
        self.request |= {
            "update_id": str(uuid4()),
            "previous_sha256": original["candidate_sha256"],
            "candidate_sha256": "d" * 64,
        }
        later = self.start_guard()
        self.close_guard(later)
        intent = self.marker.read_bytes()
        self.request = original
        self.reject_guard(mode="resume")
        self.assertEqual(self.marker.read_bytes(), intent)
        self.assert_entry_held()

    def test_failed_completion_flush_distinguishes_retained_hold_from_unacknowledged_release(self):
        native = Path(desktop_app.__file__).resolve().parent.parent / "native"
        harness = self.root / "completion-flush.c"
        harness.write_text(
            '#include "application_guard.h"\n#include <errno.h>\n#include <string.h>\n'
            "#include <stdlib.h>\n#include <unistd.h>\n#undef fsync\n"
            "extern int fsync(int);\nstatic int calls, fail_at;\n"
            "int fixture_fsync(int fd) { if(++calls == fail_at) { errno=EIO; return -1; } "
            "return fsync(fd); }\n"
            "int main(int argc,char **argv) { if(argc!=5) return 2; int held[4]; "
            "fail_at=atoi(argv[4]); size_t size=strlen(argv[3]); "
            "if(branespace_application_update_guard(argv[1],argv[3],size,1,held)!=1) return 3; "
            "if(branespace_application_update_complete(argv[1],argv[2],argv[3],size,held)!=0) return 4; "
            "int observed=branespace_application_update_completed(argv[1],argv[2],argv[3],size); "
            "return observed == (fail_at == 5) ? 0 : 5; }\n"
        )
        executable = self.root / "completion-flush"
        subprocess.run(
            [
                "/usr/bin/xcrun",
                "clang",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Dfsync=fixture_fsync",
                "-I",
                str(native),
                str(native / "application_guard.c"),
                str(harness),
                "-o",
                str(executable),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
        guard = self.start_guard()
        intent = self.marker.read_text()
        self.replace_candidate()
        self.close_guard(guard)
        for fail_at in (3, 4, 5):
            with self.subTest(fsync_call=fail_at):
                result = subprocess.run(
                    [
                        str(executable),
                        str(self.app),
                        self.request["update_id"],
                        intent,
                        str(fail_at),
                    ],
                    capture_output=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.completion_receipt().read_text(), intent)
                self.assertEqual(self.marker.exists(), fail_at < 5)
                if fail_at < 5:
                    self.assert_entry_held()
        self.assert_completed_readback()

    def test_replacement_and_guard_loss_do_not_clear_the_hold(self):
        guard = self.start_guard()
        before = self.marker.read_bytes()
        old = self.root / "Retained.app"
        self.app.rename(old)
        shutil.copytree(self.candidate, self.app)
        self.assert_entry_held()
        self.close_guard(guard)
        self.assertEqual(self.marker.read_bytes(), before)
        self.assert_entry_held()
        self.reject_guard()
        for changed in (
            {"candidate_sha256": "d" * 64},
            {"previous_sha256": "e" * 64},
            {"registrations_sha256": "f" * 64},
            {"owner": "homebrew"},
            {"update_id": str(uuid4())},
        ):
            with self.subTest(changed=changed):
                self.reject_guard(mode="resume", **changed)
                self.assertEqual(self.marker.read_bytes(), before)
        resumed = self.start_guard(mode="resume")
        self.reject_guard(mode="resume")
        self.close_guard(resumed)
        self.assert_entry_held()

    def test_exact_resume_retains_hold_while_package_files_are_absent(self):
        guard = self.start_guard()
        self.close_guard(guard)
        self.app.rename(self.root / "Retained.app")
        resumed = self.start_guard(mode="resume")
        self.assertTrue(self.marker.is_file())
        self.close_guard(resumed)
        self.assertTrue(self.marker.is_file())

    def test_preexisting_or_malformed_intents_are_never_repaired_implicitly(self):
        for body in (b"", b"{", b"arbitrary legacy record"):
            with self.subTest(body=body):
                self.marker.write_bytes(body)
                self.marker.chmod(0o600)
                self.reject_guard()
                self.reject_guard(mode="resume")
                self.assertEqual(self.marker.read_bytes(), body)
                self.assert_entry_held()
                self.marker.unlink()  # Exact owned disposable fixture only.

    def test_indirect_or_writable_intent_cannot_authorize_resume(self):
        guard = self.start_guard()
        self.close_guard(guard)
        self.marker.chmod(0o666)
        self.reject_guard(mode="resume")
        self.marker.chmod(0o600)
        link = self.root / "intent-hardlink"
        os.link(self.marker, link)
        self.reject_guard(mode="resume")
        link.unlink()
        original = self.root / "original-intent"
        self.marker.rename(original)
        self.marker.symlink_to(original)
        self.reject_guard(mode="resume")
        self.assertTrue(self.marker.is_symlink())
        self.assert_entry_held()

    def test_changed_request_and_unsafe_application_fail_before_mutation(self):
        for changes in (
            {"owner": "arbitrary-command"},
            {"previous_sha256": "B" * 64},
            {"mode": "complete"},
            {"candidate_sha256": self.request["previous_sha256"]},
            {"update_id": str(uuid4()).upper()},
        ):
            with self.subTest(changes=changes):
                self.reject_guard(**changes)
                self.assertFalse(self.marker.exists())
        image = self.binaries / "Branespace"
        image.chmod(0o777)
        self.reject_guard()
        self.assertFalse(self.marker.exists())
        image.chmod(0o700)
        alias = self.root / "Alias.app"
        alias.symlink_to(self.app, target_is_directory=True)
        self.reject_guard(application=str(alias))
        self.assertFalse(self.marker.exists())

    def test_coordinated_core_handoffs_retain_custody_across_installer_exit(self):
        import fcntl
        import time

        from branespace.app.runtime.custody.handoff import InstanceUpdateGroup
        from branespace.app.runtime.custody.receiver import receive_native_update_custody
        from branespace.app.services.backups.personal import (
            create_personal_backup_under_maintenance,
        )
        from branespace.bootstrap.storage.runtime import (
            borrow_native_storage_maintenance,
            personal_storage_maintenance,
            personal_storage_runtime,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        homes = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="bng-", dir="/private/tmp"))
        )
        source = str(Path(desktop_app.__file__).resolve().parents[3])
        runtime = self.app / "Contents/Resources/runtime/bin/python3.14"
        runtime.write_text(
            f"#!{sys.executable}\nimport json,sys\n"
            f"sys.path.insert(0,{source!r})\n"
            "from tests.integration.onboarding.test_server_update_preparation import NativeUpdateShutdownTests\n"
            "case=NativeUpdateShutdownTests()\n"
            f"with case.installed_pair(start_waiter=False,parent={str(homes)!r}) as values:\n"
            " home,session,waiter,core,shell=values\n"
            " print(json.dumps({'home':str(home)}),flush=True)\n"
            " session.wait()\n"
        )
        self.request["previous_sha256"] = bundles.fingerprint(self.app)
        owners, running = [], []
        for _ in range(2):
            owner = subprocess.Popen(
                [str(self.binaries / "BranespaceCLI")],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.addCleanup(self.settle, owner)
            raw = await_fixture_startup_line(
                self,
                owner,
                timeout_seconds=35,
                timeout_label="Core fixture timed out before startup ready",
                early_exit_label="Core fixture exited before startup ready",
            )
            home = Path(json.loads(raw)["home"])
            self.assertTrue(home.is_relative_to(homes))
            owners.append(owner)
            running.append(home)
        self.reject_guard()  # Both live Cores retain application custody.
        self.assertFalse(self.marker.exists())
        group = InstanceUpdateGroup(
            tuple(running),
            update_id=self.request["update_id"],
            selection_digest=self.request["candidate_sha256"],
        )
        self.assertEqual(group.prepare(timeout_seconds=10), "ready")
        self.assertEqual(len(group.observations), 2)
        self.reject_guard()  # Prepared is not permission to replace running bytes.
        self.assertFalse(self.marker.exists())
        self.assertEqual(group.cancel(timeout_seconds=10), "postponed")
        self.assertTrue(all(owner.poll() is None for owner in owners))
        self.request["update_id"] = str(uuid4())
        group = InstanceUpdateGroup(
            tuple(running),
            update_id=self.request["update_id"],
            selection_digest=self.request["candidate_sha256"],
        )
        self.assertEqual(group.prepare(timeout_seconds=10), "ready")
        self.assertEqual(group.stop(timeout_seconds=15), "stopped")
        deadline = time.monotonic() + 15
        with (self.binaries / "BranespaceCLI").open("rb") as image:
            while True:
                self.assertTrue(all(owner.poll() is None for owner in owners))
                try:
                    fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
        while group.inspect(timeout_seconds=0.5) != "stopped":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        guard = self.start_guard()
        old = self.root / "Retained.app"
        self.app.rename(old)
        shutil.copytree(self.candidate, self.app)
        self.assert_entry_held()
        self.assertEqual(self.inspect_candidate(guard), "candidate_bytes_verified")
        self.close_guard(guard)
        self.assert_entry_held()
        self.assertEqual(group.inspect(), "stopped")
        for home, owner in zip(running, owners, strict=True):
            self.assertIsNone(owner.poll())
            for enter in (personal_storage_runtime, personal_storage_maintenance):
                with (
                    self.subTest(enter=enter.__name__),
                    self.assertRaises(CoreStorageUnavailable),
                    enter(home),
                ):
                    self.fail("installer loss released the instance's exclusive storage custody")
        resumed = self.start_guard(mode="resume")
        self.close_guard(resumed)
        self.assert_entry_held()
        # The actual old Core -> native holder path now supplies the receiving
        # updater's maintenance handles while retaining the original exclusion.
        received_custodies = []
        for observation in group.observations:
            home = observation.home
            received = self.enterContext(receive_native_update_custody(observation))
            received_custodies.append(received)
            directory, _, storage, _, _, _ = received.descriptors
            with borrow_native_storage_maintenance(
                home, directory=directory, descriptor=storage
            ) as custody:
                manifest = create_personal_backup_under_maintenance(
                    home=home,
                    custody=custody,
                    directory=home.parent / "backup",
                    admission_directory=home.parent / "recovery",
                )
                self.assertTrue(manifest.backup_id)
            with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(home):
                self.fail("receiver backup released the native holder")
        self.assertEqual(group.inspect(), "stopped")
        # This fixture has no changed storage adapter or startup registration.
        # Complete its exact replacement before retiring either native holder.
        resumed = self.start_guard(mode="resume")
        self.finish_guard(resumed)
        for observation, received, owner in zip(
            group.observations, received_custodies, owners, strict=True
        ):
            received.take_over(observation)
            self.assertEqual(owner.wait(timeout=5), 0)
            self.assertEqual(received.inspect_takeover(), "taken_over")
            with (
                self.assertRaises(CoreStorageUnavailable),
                personal_storage_runtime(observation.home),
            ):
                self.fail("native takeover released the receiver's storage custody")

    def test_native_parent_policy_reads_standard_applications_without_mutating_it(self):
        native = Path(desktop_app.__file__).resolve().parent.parent / "native"
        harness = self.root / "parent-policy.c"
        harness.write_text(
            '#include "application_guard.c"\n'
            "int main(int argc,char **argv) { if(argc!=2) return 2; "
            "int fd=open(argv[1],O_RDONLY|O_DIRECTORY|O_NOFOLLOW); "
            "if(fd<0) return 2; int accepted=safe_parent(fd); close(fd); "
            "return accepted ? 0 : 1; }\n"
        )
        executable = self.root / "parent-policy"
        subprocess.run(
            [
                "/usr/bin/xcrun",
                "clang",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(native),
                str(harness),
                "-o",
                str(executable),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
        for parent in (Path("/Applications"), self.root):
            with self.subTest(parent=parent):
                result = subprocess.run(
                    [str(executable), str(parent)], capture_output=True, timeout=5
                )
                self.assertEqual(result.returncode, 0, result.stderr)
        self.root.chmod(0o777)
        try:
            result = subprocess.run(
                [str(executable), str(self.root)], capture_output=True, timeout=5
            )
            self.assertEqual(result.returncode, 1)
            self.reject_guard()
            self.assertFalse(self.marker.exists())
        finally:
            self.root.chmod(0o700)

    def test_native_holder_requires_preexisting_exclusive_storage_without_upgrading(self):
        native = Path(desktop_app.__file__).resolve().parent.parent / "native"
        harness = self.root / "exclusive-custody.c"
        harness.write_text(
            '#include "update_custody.c"\n'
            "int main(int argc,char **argv) { if(argc!=2) return 2; "
            "int directory=open(argv[1],O_RDONLY|O_DIRECTORY|O_NOFOLLOW); "
            "if(directory<0) return 3; "
            'int fd=openat(directory,"core-runtime.lock",O_RDWR|O_CREAT|O_EXCL,0600); '
            "if(fd<0 || flock(fd,LOCK_SH|LOCK_NB)) return 4; "
            'if(exclusive_gate(directory,fd,"core-runtime.lock")) return 5; '
            'int probe=openat(directory,"core-runtime.lock",O_RDONLY|O_NOFOLLOW); '
            "if(probe<0 || flock(probe,LOCK_SH|LOCK_NB)) return 6; close(probe); "
            "if(flock(fd,LOCK_EX|LOCK_NB)) return 7; "
            'return exclusive_gate(directory,fd,"core-runtime.lock") ? 0 : 8; }\n'
        )
        executable = self.root / "exclusive-custody"
        subprocess.run(
            [
                "/usr/bin/xcrun",
                "clang",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(native),
                str(harness),
                "-o",
                str(executable),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
        result = subprocess.run([str(executable), str(self.root)], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_failed_durable_flush_leaves_an_attention_hold(self):
        native = Path(desktop_app.__file__).resolve().parent.parent / "native"
        harness = self.root / "flush-failure.c"
        harness.write_text(
            '#include "application_guard.h"\n#include <errno.h>\n#include <string.h>\n'
            "int fixture_fsync(int fd) { (void)fd; errno=EIO; return -1; }\n"
            "int main(int argc,char **argv) { if(argc!=2) return 2; int held[4]; "
            'const char *body="owned-disposable-intent"; '
            "int result=branespace_application_update_guard(argv[1],body,strlen(body),0,held); "
            "return result == -1 ? 0 : 3; }\n"
        )
        executable = self.root / "flush-failure"
        subprocess.run(
            [
                "/usr/bin/xcrun",
                "clang",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Dfsync=fixture_fsync",
                "-I",
                str(native),
                str(native / "application_guard.c"),
                str(harness),
                "-o",
                str(executable),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
        result = subprocess.run([str(executable), str(self.app)], capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.marker.read_bytes(), b"owned-disposable-intent")
        self.assert_entry_held()
        self.reject_guard()
        self.assertEqual(self.marker.read_bytes(), b"owned-disposable-intent")

    def test_internal_guard_mode_cannot_run_from_the_installed_application(self):
        payload = self.request_bytes()
        result = subprocess.run(
            [
                str(self.binaries / "BranespaceCLI"),
                "--branespace-application-guard",
                str(len(payload)),
            ],
            input=payload,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 126)
        self.assertFalse(self.marker.exists())
