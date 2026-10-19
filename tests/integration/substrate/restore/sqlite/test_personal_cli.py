"""Personal native backup/recovery through the public process entrypoint."""

import hashlib
import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.backups import personal, personal_restore
from branespace.bootstrap.storage.runtime import personal_storage_runtime
from tests.integration.substrate.restore.sqlite.test_personal_backup import (
    SQLitePersonalBackupTests,
)
from tests.integration.substrate.restore.sqlite.test_personal_restore import (
    SQLitePersonalRestoreTests,
)


@unittest.skipUnless(os.name in {"posix", "nt"}, "personal archive custody requires a native host")
class PersonalBackupCLITests(unittest.TestCase):
    setUp = SQLitePersonalBackupTests.setUp
    artifact = SQLitePersonalBackupTests.artifact
    later_message = SQLitePersonalRestoreTests.later_message

    def cli(self, *arguments, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "branespace", "backup", *map(str, arguments)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout) if expected == 0 else result

    def create(self):
        return self.cli(
            "create",
            "--home",
            self.home,
            "--destination",
            self.directory,
            "--admission-directory",
            self.external,
        )

    def inventory(self):
        return {
            str(path.relative_to(self.directory)): (
                path.stat().st_ino,
                path.stat().st_mtime_ns,
                hashlib.sha256(path.read_bytes()).hexdigest(),
            )
            for path in self.directory.rglob("*")
            if path.is_file()
        }

    def test_public_round_trip_preserves_files_and_identity_with_explicit_review(self):
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.kernel.domain.substrate.objects import ObjectId

        content = b"Synthetic physical file\0" * 70_000
        artifact = self.artifact(content)
        captured = self.create()
        self.assertEqual(captured["status"], "retained")
        self.assertEqual(captured["object_bytes"], len(content))
        self.assertIn("external plugin databases", captured["separate_custody"])
        before = self.inventory()
        verified = self.cli("verify", "--home", self.home, "--snapshot", self.directory)
        self.assertEqual(verified["status"], "verified")
        self.assertEqual(verified["backup_id"], captured["backup_id"])
        self.assertEqual(self.inventory(), before)
        later = self.later_message()
        prepared = self.cli(
            "restore",
            "prepare",
            "--home",
            self.home,
            "--snapshot",
            self.directory,
            "--safety-directory",
            self.root / "safety",
        )
        self.assertEqual(prepared["phase"], "prepared")
        listing = self.cli("restore", "inspect", "--home", self.home)
        self.assertEqual(
            listing["entries"], [{"restore_id": prepared["restore_id"], "phase": "prepared"}]
        )
        common = ("--home", self.home, "--intent", prepared["restore_id"])
        review = self.cli("restore", "inspect", *common, "--limit", 1)
        self.assertTrue(review["admission_matches"])
        self.assertGreater(review["event_count"], 0)
        self.cli("restore", "apply", *common, "--review-digest", "0" * 64, expected=1)
        self.assertEqual(self.cli("restore", "inspect", *common)["phase"], "prepared")
        objects = LocalObjectStore(root=self.home / "objects")
        objects.delete(ObjectId(artifact.content_object_id))
        finished = self.cli("restore", "apply", *common, "--review-digest", review["review_digest"])
        self.assertEqual(finished["phase"], "settled")
        self.assertNotEqual(finished["new_history_id"], captured["history_id"])
        selected = select_core_storage(self.home)
        self.assertEqual(selected.binding.identity.store_id, captured["store_id"])
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        self.assertEqual(objects.get(ObjectId(artifact.content_object_id)), content)
        self.assertEqual(self.cli("restore", "reconcile", *common), finished)
        self.cli(
            "restore", "apply", *common, "--review-digest", review["review_digest"], expected=1
        )

    def test_active_instance_blocks_capture_before_publication(self):
        with personal_storage_runtime(self.home):
            result = self.cli(
                "create",
                "--home",
                self.home,
                "--destination",
                self.directory,
                "--admission-directory",
                self.external,
                expected=1,
            )
        self.assertIn("Stop this instance", result.stderr)
        self.assertFalse(self.directory.exists())
        self.assertFalse(self.external.exists())
        self.assertEqual(self.create()["status"], "retained")

    def test_verification_rejects_damaged_archive_without_replacement(self):
        self.create()
        archive = self.directory / "core.dump"
        with archive.open("r+b") as stream:
            stream.write(b"damaged")
        before = self.inventory()
        result = self.cli("verify", "--home", self.home, "--snapshot", self.directory, expected=1)
        self.assertIn("verification failed", result.stderr)
        self.assertEqual(self.inventory(), before)
        selected = select_core_storage(self.home)
        with selected.conversation_storage().session(readonly=True) as session:
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))

    def test_verification_refuses_another_instance_without_creating_recovery_custody(self):
        self.create()
        other = self.root / "other"
        initialize_selected_core(other)
        before = {path.relative_to(other) for path in other.rglob("*")}
        self.cli("verify", "--home", other, "--snapshot", self.directory, expected=1)
        self.assertEqual({path.relative_to(other) for path in other.rglob("*")}, before)
        select_core_storage(other)

    def test_damaged_retained_review_blocks_verification_and_prepare(self):
        self.create()
        review = next(self.directory.glob("review-*.part"))
        with review.open("r+b") as stream:
            stream.write(b"damaged")
        before = self.inventory()
        self.cli("verify", "--home", self.home, "--snapshot", self.directory, expected=1)
        self.cli(
            "restore",
            "prepare",
            "--home",
            self.home,
            "--snapshot",
            self.directory,
            "--safety-directory",
            self.root / "safety",
            expected=1,
        )
        self.assertFalse((self.root / "safety").exists())
        self.assertEqual(self.inventory(), before)
        self.assertEqual(self.cli("restore", "inspect", "--home", self.home)["total"], 0)
        select_core_storage(self.home)

    def test_provider_errors_do_not_expose_private_details(self):
        cases = (
            (personal, "create_personal_backup", ("create", "--destination", self.directory)),
            (personal_restore, "verify_personal_backup", ("verify", "--snapshot", self.directory)),
            (
                personal_restore,
                "reconcile_personal_restore",
                ("restore", "reconcile", "--intent", "fixture"),
            ),
        )
        for owner, method, arguments in cases:
            with self.subTest(method=method):
                output, errors = io.StringIO(), io.StringIO()
                with (
                    patch.object(
                        owner, method, side_effect=RuntimeError("synthetic-private-detail")
                    ),
                    redirect_stdout(output),
                    redirect_stderr(errors),
                ):
                    result = main(["backup", *map(str, arguments), "--home", str(self.home)])
                self.assertEqual(result, 1)
                self.assertEqual(output.getvalue(), "")
                self.assertNotIn("synthetic-private-detail", errors.getvalue())
                self.assertNotIn("Traceback", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
