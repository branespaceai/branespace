"""Direct update backup/repair through native application custody and real SQLite.

Only the release-authentication coordinates and test app's interpreter are
synthetic. The candidate owns its real changed migration catalog; native file
exchange, database backup/admission and private registrations are exercised.
"""

import hashlib
import json
import os
import sys
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.custody import direct_update, personal_backup, storage
from branespace.app.runtime.desktop import bundles
from branespace.app.runtime.desktop.files import read_json
from branespace.app.runtime.desktop.selection import load
from branespace.app.runtime.storage import maintenance
from branespace.bootstrap.storage.history import HistoryAnchorLease
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.sqlite import test_personal_backup as backup_tests
from tests.unit.app.desktop.fixtures import NormalDirectUpdateFixture
from tests.unit.release.web_shell_delivery.posix.fixtures import NativeApplicationGuardFixture


def backup_record(attempt, installation_id):
    path = attempt / ("backup-" + installation_id + ".json")
    value = read_json(path)
    return path, value, attempt / ("backup-capture-" + value["capture_ids"][-1])


def retained_files(directory):
    result = {}
    for path in directory.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                result[str(path.relative_to(directory))] = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()
    return result


def exercise(home, binary, mode):
    class Fixture(NormalDirectUpdateFixture, unittest.TestCase):
        def initialize_home(self):
            return home

    fixture = Fixture()
    fixture.binary = binary
    try:
        fixture.setUp()
        original = bundles.fingerprint(fixture.app)
        before = capture_settled_binding(home)
        reviewed = fixture.inspect()["expected_update"]
        if mode in {"capture_ack_lost", "before_capture", "unretained_backup", "incomplete_backup"}:
            write = personal_backup.write_bytes

            def lose_receipt(path, raw, **kwargs):
                if path.name.startswith("backup-") and kwargs.get("replace"):
                    raise OSError("Disposable backup acknowledgement loss")
                return write(path, raw, **kwargs)

            def interrupt(*args, **kwargs):
                raise OSError("Disposable interrupted backup")

            owner, name, fault = {
                "capture_ack_lost": (personal_backup, "write_bytes", lose_receipt),
                "before_capture": (direct_update, "capture_update_backups", interrupt),
                "unretained_backup": (HistoryAnchorLease, "retain_backup", interrupt),
                "incomplete_backup": (personal_backup.personal, "publish_manifest", interrupt),
            }[mode]
            with (
                patch.object(owner, name, side_effect=fault),
                fixture.assertRaises(direct_update.DirectUpdateIncomplete) as failure,
            ):
                fixture.apply(reviewed)
            fixture.assertEqual(failure.exception.phase, "backing_up")
            fixture.assertEqual(bundles.fingerprint(fixture.app), original)
            fixture.assertEqual(capture_settled_binding(home), before)
            attempt = next(fixture.app.parent.glob(".branespace-app-updates/normal-*"))
            _, prior_record, archive = backup_record(attempt, fixture.selected.installation_id)
            fixture.assertEqual(archive.exists(), mode != "before_capture")
            fixture.assertIsNone(prior_record["manifest_digest"])
            original_files = retained_files(archive) if archive.exists() else None
            repair = fixture.inspect()
            fixture.assertEqual(repair["state"], "update_repair_ready")
            with patch.object(
                storage,
                "capture_selected_core_update_backup",
                wraps=storage.capture_selected_core_update_backup,
            ) as capture:
                result = fixture.apply(repair["expected_update"])
            fixture.assertEqual(capture.call_count, int(mode != "capture_ack_lost"))
            _, recovered_record, recovered_archive = backup_record(
                attempt, fixture.selected.installation_id
            )
            if mode in {"unretained_backup", "incomplete_backup"}:
                fixture.assertEqual(
                    recovered_record["capture_ids"][:-1], prior_record["capture_ids"]
                )
                fixture.assertNotEqual(recovered_archive, archive)
                fixture.assertEqual(retained_files(archive), original_files)
            else:
                fixture.assertEqual(recovered_record["capture_ids"], prior_record["capture_ids"])
        elif mode in {
            "before_exchange",
            "after_exchange",
            "corrupt_before_exchange",
            "after_admission",
        }:
            swap = bundles.swap

            def interrupt(*args):
                if mode == "after_exchange":
                    swap(*args)
                raise OSError("Disposable exchange interruption")

            with (
                patch.object(
                    maintenance if mode == "after_admission" else bundles,
                    "publish_maintained_binding" if mode == "after_admission" else "swap",
                    side_effect=interrupt,
                ),
                fixture.assertRaises(direct_update.DirectUpdateIncomplete),
            ):
                fixture.apply(reviewed)
            if mode != "after_admission":
                fixture.assertEqual(capture_settled_binding(home), before)
            if mode == "corrupt_before_exchange":
                attempt = next(fixture.app.parent.glob(".branespace-app-updates/normal-*"))
                _, _, archive = backup_record(attempt, fixture.selected.installation_id)
                with (archive / "core.dump").open("ab") as stream:
                    stream.write(b"damaged")
                repair = fixture.inspect()
                with (
                    patch.object(
                        bundles, "swap", side_effect=AssertionError("Changed application")
                    ),
                    fixture.assertRaises(direct_update.DirectUpdateIncomplete) as failure,
                ):
                    fixture.apply(repair["expected_update"])
                fixture.assertIsInstance(failure.exception.__cause__, CoreStorageUnavailable)
                fixture.assertEqual(bundles.fingerprint(fixture.app), original)
                fixture.assertEqual(capture_settled_binding(home), before)
                return
            repair = fixture.inspect()
            fixture.assertEqual(repair["state"], "update_repair_ready")
            with (
                patch.object(
                    storage,
                    "capture_selected_core_update_backup",
                    side_effect=AssertionError("Recapture"),
                ),
                patch.object(
                    storage,
                    "maintain_selected_core_under_maintenance",
                    side_effect=AssertionError("Repeated committed admission"),
                )
                if mode == "after_admission"
                else nullcontext(),
                patch.object(bundles, "swap", wraps=swap) as exchange,
            ):
                result = fixture.apply(repair["expected_update"])
            fixture.assertEqual(exchange.call_count, int(mode == "before_exchange"))
        else:
            fixture.assertEqual(mode, "success")
            result = fixture.apply(reviewed)
        fixture.assertEqual(result["state"], "updated")
        fixture.assertEqual(result["restarted_instances"], 0)
        attempt = fixture.app.parent / ".branespace-app-updates" / ("normal-" + result["update_id"])
        _, record, archive = backup_record(attempt, fixture.selected.installation_id)
        fixture.assertTrue(record["backup_required"] and record["manifest_digest"])
        after = capture_settled_binding(home)
        fixture.assertEqual(after.identity, before.identity)
        fixture.assertEqual(after.selection_revision, before.selection_revision + 1)
        fixture.assertEqual(
            load(fixture.paths).spec.expected_compatibility_record_sha256, "sha256:" + "b" * 64
        )
        fixture.assertEqual(
            bundles.fingerprint(fixture.app), bundles.fingerprint(fixture.candidate)
        )
        fixture.assertEqual(read_json(attempt / "state.json")["phase"], "completed")
        for path, expected in ((archive / "core.dump", False), (database_path(home), True)):
            with closing(connect_readonly_database(path)) as database:
                fixture.assertEqual(database.execute("PRAGMA quick_check").fetchone()[0], "ok")
                fixture.assertEqual(
                    database.execute(
                        "SELECT name FROM sqlite_schema WHERE name='maintenance_probe'"
                    ).fetchone()
                    is not None,
                    expected,
                )
    finally:
        fixture.doCleanups()


@unittest.skipUnless(
    sys.platform in {"darwin", "linux"} and os.geteuid() != 0, "native ordinary owner"
)
class DirectUpdateBackupTests(unittest.TestCase):
    setUpClass = classmethod(NativeApplicationGuardFixture.setUpClass.__func__)
    setUp = backup_tests.SQLitePreUpdateBackupTests.setUp
    candidate = backup_tests.SQLitePreUpdateBackupTests.candidate
    prepare_candidate = backup_tests.SQLitePreUpdateBackupTests.prepare_candidate

    def check(self, mode):
        self.prepare_candidate()
        repository = str(Path(__file__).resolve().parents[4])
        self.candidate(
            "sys.path.append(" + repr(repository) + ")\n"
            "from tests.system.substrate.migration_profiles.test_direct_update_backup import exercise\n"
            "exercise(home, Path(" + repr(str(self.binary)) + "), " + repr(mode) + ")\n"
            "print(" + repr(json.dumps({"mode": mode, "passed": True, "qualified": False})) + ")\n"
        )

    def test_direct_update_captures_old_database_before_schema_admission(self):
        self.check("success")

    def test_repair_before_exchange_uses_original_backup(self):
        self.check("before_exchange")

    def test_repair_after_exchange_never_repeats_swap_or_backup(self):
        self.check("after_exchange")

    def test_completed_backup_with_lost_acknowledgement_recovers_without_recapture(self):
        self.check("capture_ack_lost")

    def test_damaged_saved_backup_prevents_repair_from_replacing_files(self):
        self.check("corrupt_before_exchange")

    def test_repair_publishes_committed_schema_admission_without_replay(self):
        self.check("after_admission")

    def test_pre_capture_interruption_starts_the_original_backup_once(self):
        self.check("before_capture")

    def test_unretained_archive_is_preserved_while_explicit_repair_captures_separately(self):
        self.check("unretained_backup")

    def test_incomplete_backup_is_preserved_while_explicit_repair_captures_separately(self):
        self.check("incomplete_backup")
