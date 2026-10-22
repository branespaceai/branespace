"""Private completion repair on the native Windows stopped-update fixture.

The file replacement, receipt, selected SQLite admission, account and task are
real. We deliberately seed the exact private phase left by a lost completion
write after native/public completion; this is not a process-crash rehearsal.
"""

import faulthandler
import hashlib
import sys
import time
from unittest.mock import patch

from branespace.app.runtime.custody import direct_repair, registration_update, storage
from branespace.app.runtime.desktop import application, windows
from branespace.app.runtime.desktop.files import json_bytes, read_bytes, write_bytes
from branespace.app.runtime.inspection import windows_update
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.data_layer.sqlite.database.manager import database_path


def exercise_completed_repair(paths, plan, attempt):
    started = time.monotonic()

    def phase(value):
        faulthandler.cancel_dump_traceback_later()
        print(
            f"fixture-private-repair phase={value} elapsed_ms={int((time.monotonic() - started) * 1000)}",
            file=sys.stderr,
            flush=True,
        )
        print("native-private-repair-" + value, flush=True)
        faulthandler.dump_traceback_later(20, file=sys.stderr)

    try:
        _exercise_completed_repair(paths, plan, attempt, phase)
    finally:
        faulthandler.cancel_dump_traceback_later()


def _exercise_completed_repair(paths, plan, attempt, phase):
    def release(**arguments):
        assert hashlib.sha256(arguments["compatibility_record_path"].read_bytes()).hexdigest() == (
            arguments["expected_compatibility_record_sha256"].removeprefix("sha256:")
        )

    def forbidden(*args, **kwargs):
        raise AssertionError("Private completion repair attempted admission or task start")

    # The surrounding native fixture intentionally contains synthetic release
    # metadata. Substitute only that assembly; native custody remains real.
    with (
        patch.object(application, "app_spec", return_value=plan.after.spec),
        patch.object(windows_update, "verify_web_shell_release", side_effect=release),
        patch.object(storage, "admit_selected_core_update", side_effect=forbidden),
        patch.object(windows.WindowsUserTask, "start", side_effect=forbidden),
    ):
        phase("initial-state")
        before = (
            hashlib.sha256(database_path(paths.home).read_bytes()).digest(),
            capture_settled_binding(paths.home),
            read_bytes(paths.selection),
            read_bytes(paths.state),
        )
        phase("completed-inspection")
        inspect = direct_repair.repair_completed_package_update(paths, plan.after.spec)
        assert inspect["state"] == "updated" and inspect["update_id"] == plan.update_id
        # Native files and public selection have completed, while the private
        # selected journal still excludes startup after an interrupted write.
        write_bytes(
            paths.directory / "registration-update.json",
            json_bytes({**plan.evidence(), "phase": "selected"}),
            replace=True,
        )
        write_bytes(
            attempt / "state.json",
            json_bytes(
                {"schema": "branespace.package_owner_update_state.v1", "phase": "completing"}
            ),
            replace=True,
        )
        phase("interrupted-inspection")
        inspect = direct_repair.repair_completed_package_update(paths, plan.after.spec)
        assert inspect["state"] == "package_update_repair_ready"
        phase("private-completion")
        result = direct_repair.repair_completed_package_update(
            paths,
            plan.after.spec,
            expected_update=inspect["expected_update"],
            apply=True,
        )
        assert result["state"] == "updated" and result["restarted_instances"] == 0
        registration_update.require_no_registration_update(paths)
        phase("completed-readback")
        inspect = direct_repair.repair_completed_package_update(paths, plan.after.spec)
        assert inspect["state"] == "updated"
        phase("explicit-completed-readback")
        assert (
            direct_repair.repair_completed_package_update(
                paths,
                plan.after.spec,
                expected_update=inspect["expected_update"],
                apply=True,
            )["restarted_instances"]
            == 0
        )
        phase("unchanged-state")
        assert before == (
            hashlib.sha256(database_path(paths.home).read_bytes()).digest(),
            capture_settled_binding(paths.home),
            read_bytes(paths.selection),
            read_bytes(paths.state),
        )
        windows.WindowsUserTask(paths).require_retirement_ready(plan.after)
        phase("finished")
