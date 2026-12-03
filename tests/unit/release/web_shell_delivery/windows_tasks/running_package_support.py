"""Disposable Windows package rehearsal hooks; never part of a release.

Release/catalog admission and one declared schema migration are synthetic. Native
application custody, task identity, storage, backups, updates and Core/Shell are real.
The copied test runtime opts in through its own .pth and fixture.json files.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import traceback
from contextlib import contextmanager, suppress
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

SCHEMA_PROBE = (
    b"CREATE TABLE windows_backup_probe (value TEXT NOT NULL);\n"
    b"INSERT INTO windows_backup_probe VALUES ('schema update completed');\n"
)


def prepare_schema_candidate(package):
    """Add one declared migration only to the disposable candidate's trusted code."""
    storage = package / "data_layer/sqlite"
    migration = storage / "migrations/substrate/9999_windows_backup_probe.sql"
    if migration.exists():
        raise AssertionError("Schema fixture already prepared; do not replay it")
    checksum = hashlib.sha256(SCHEMA_PROBE).hexdigest()
    edits = []
    for relative, declaration in (
        ("runtime/provider_selection.py", "APPROVED_NORMAL_UPDATE_MIGRATIONS"),
        ("database/recovery_catalog.py", "APPROVED_FORWARD_RECOVERY_MIGRATIONS"),
    ):
        path = storage / relative
        original = path.read_text(encoding="utf-8")
        if original.count(declaration + ": tuple[CoreStorageMigration, ...] = ()") != 1:
            raise AssertionError("The copied fixture's migration declarations changed")
        edits.append(
            (
                path,
                original
                + (
                    "\n# Exact synthetic migration in this disposable rehearsal only.\n"
                    f"{declaration} = (CoreStorageMigration('9999', 'windows_backup_probe', "
                    f"'{checksum}'),)\n"
                ),
            )
        )
    migration.write_bytes(SCHEMA_PROBE)
    for path, content in edits:
        path.write_text(content, encoding="utf-8", newline="\n")
    return {"qualified": False, "migration": "9999", "checksum": checksum}


def verify_schema_backup(home, paths, prior_binding, installation_id, update_id):
    """Verify the actual retained pre-update database after the new runtime stops."""
    from contextlib import closing

    from branespace.app.runtime.desktop.files import read_json
    from branespace.app.services.backups.personal_restore import verify_personal_backup
    from branespace.data_layer.sqlite.database.manager import (
        connect_readonly_database,
        database_path,
    )
    from branespace.data_layer.sqlite.runtime.provider_selection import migration_manifest_digest

    attempt = paths.directory.parent.parent / "package-updates" / update_id
    record = read_json(attempt / ("backup-" + installation_id + ".json"))
    assert record["backup_required"] and record["manifest_digest"]
    assert record["source_migration_digest"] != migration_manifest_digest()
    archive = attempt / ("backup-capture-" + record["capture_ids"][-1])
    manifest = verify_personal_backup(home=home, backup_directory=archive)
    assert manifest.revision == prior_binding.admitted_revision
    assert manifest.receipt().manifest_digest == record["manifest_digest"]
    assert manifest.fingerprint.migration_digest == record["source_migration_digest"]
    with closing(connect_readonly_database(database_path(home))) as connection:
        assert [
            tuple(row) for row in connection.execute("SELECT value FROM windows_backup_probe")
        ] == [("schema update completed",)]
    with closing(connect_readonly_database(archive / "core.dump")) as connection:
        assert (
            connection.execute(
                "SELECT name FROM sqlite_schema WHERE name='windows_backup_probe'"
            ).fetchone()
            is None
        )
    return {
        "required_backup_verified": True,
        "backup_has_preupdate_schema": True,
        "updated_schema_verified": True,
        "backup_directory": str(archive),
    }


def interruption_evidence(paths, installation_id, update_id):
    """Fingerprint the exact saved request and backup, without changing either."""
    from branespace.app.runtime.desktop.files import read_bytes, read_json

    if str(UUID(update_id)) != update_id:
        raise AssertionError("Expected the original canonical update ID")
    attempt = paths.directory.parent.parent / "package-updates" / update_id
    record_path = attempt / ("backup-" + installation_id + ".json")
    record = read_json(record_path)
    assert record["backup_required"] and record["manifest_digest"]
    assert len(record["capture_ids"]) == 1
    archive = attempt / ("backup-capture-" + record["capture_ids"][0])
    with (archive / "core.dump").open("rb") as stream:
        database_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "update_id": update_id,
        "request_sha256": hashlib.sha256(read_bytes(attempt / "request")).hexdigest(),
        "intent_sha256": hashlib.sha256(read_bytes(attempt / "intent.json")).hexdigest(),
        "backup_record_sha256": hashlib.sha256(read_bytes(record_path)).hexdigest(),
        "backup_database_sha256": database_digest,
    }


def coordinates():
    from branespace.app.runtime.desktop import windows
    from branespace.app.runtime.desktop.selection import runtime_path

    application = runtime_path(sys.executable).parent.parent
    configuration = json.loads((application / "fixture.json").read_bytes())
    identity = configuration["fixture_id"]
    if (
        configuration["schema"] != "branespace.windows_running_package_rnd.v1"
        or str(UUID(identity)) != identity
        or windows.user_sid() != configuration["owner_sid"]
    ):
        raise AssertionError("Unexpected disposable fixture account or application")
    user, local = windows.user_paths()
    home = user / "branespace-rnd" / ("running-package-" + identity) / "instance"
    return application, configuration, home, user, local


def release(**values):
    from branespace.app.runtime.web_shell.installed_core import capture_release_file
    from branespace.app.runtime.web_shell.release_custody import VerifiedWebShellRelease

    record = Path(values["compatibility_record_path"])
    expected = values["expected_compatibility_record_sha256"]
    if "sha256:" + hashlib.sha256(record.read_bytes()).hexdigest() != expected:
        raise AssertionError("Disposable compatibility bytes changed")
    captured = capture_release_file(record, role="synthetic Windows update release")
    payloads = {}
    with tarfile.open(record.parent / "shell.tar.gz", "r:gz") as archive:
        for member in archive:
            if (
                not member.isfile()
                or member.name in payloads
                or not member.name.startswith("branespace-web-shell/")
                or ".." in Path(member.name).parts
                or not 0 < member.size <= 1024 * 1024
                or len(payloads) >= 32
            ):
                raise AssertionError("Unexpected disposable Shell payload")
            with archive.extractfile(member) as stream:
                payloads[member.name] = stream.read()
    return VerifiedWebShellRelease(
        *(captured,) * 5, archive_payloads=payloads, manifest={}, core_version="synthetic"
    )


def resume_task_request(expected_paths, expected_selection, start_task):
    """Let recovery and continuation inspect or start only the fixture's selected task."""

    def request(paths, operation, selected):
        if (paths, selected) != (expected_paths, expected_selection):
            raise AssertionError("Unexpected task selection")
        if operation == "inspect":
            return {"registered": True, "enabled": True, "state": 3, "instances": 0}
        if operation != "start":
            raise AssertionError(f"Unexpected task operation: {operation}")
        start_task()
        return {"registered": True, "enabled": True, "state": 4, "instances": 1}

    return request


def _task_diagnostics(home, windows):
    """Keep fixed phase labels for the cold request, without task XML or input."""
    from branespace.app.runtime.desktop.files import json_bytes, write_bytes

    script = windows._TASK_SCRIPT
    phases = (
        ("$failure = 'service_operation_unverified'", "script-entered"),
        ("  $request = [Console]::In.ReadToEnd() | ConvertFrom-Json", "utility-imported"),
        ("  $identity = [Security.Principal.WindowsIdentity]::GetCurrent()", "request-read"),
        ("  $scheduler.Connect()", "scheduler-created"),
        ("  $folder = $scheduler.GetFolder('\\')", "scheduler-connected"),
        ("  $task = $null\n  try", "definition-prepared"),
        ("    $task = $folder.RegisterTaskDefinition", "registration-dispatch"),
        ("  if ($null -eq $task) {\n    if ($request.operation", "registration-returned"),
        ("    RequireTask $task\n    switch", "definition-readback"),
    )
    for needle, label in phases:
        if script.count(needle) != 1:
            raise AssertionError("Task diagnostic marker no longer matches its source")
        script = script.replace(
            needle,
            "[Console]::Error.WriteLine('fixture-task:"
            + label
            + ":' + $fixtureTaskClock.ElapsedMilliseconds)\n"
            + needle,
            1,
        )
    windows._TASK_SCRIPT = "$fixtureTaskClock = [Diagnostics.Stopwatch]::StartNew()\n" + script
    request, execute = windows._task_request, subprocess.run

    def observed_request(paths, operation, selection):
        phases_seen = []
        phase_milliseconds = {}
        started = time.monotonic()

        def observed_run(command, **options):
            if "-EncodedCommand" not in command:
                return execute(command, **options)
            raw = b""
            try:
                result = execute(command, **(options | {"stderr": subprocess.PIPE}))
                raw = result.stderr
                return result
            except subprocess.TimeoutExpired as error:
                raw = error.stderr or b""
                raise
            finally:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="replace")
                allowed = {label for _, label in phases}
                for line in raw.splitlines():
                    match = re.fullmatch(r"fixture-task:([a-z-]+):([0-9]{1,9})", line)
                    if match is not None and match[1] in allowed:
                        phases_seen.append(match[1])
                        phase_milliseconds[match[1]] = int(match[2])

        try:
            with patch.object(subprocess, "run", side_effect=observed_run):
                return request(paths, operation, selection)
        finally:
            if paths.home != home:
                raise AssertionError("Diagnostic request escaped the disposable home")
            write_bytes(
                home / "logs" / ("fixture-task-" + uuid4().hex + ".json"),
                json_bytes(
                    {
                        "operation": operation,
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "phases": phases_seen,
                        "phase_milliseconds": phase_milliseconds,
                    }
                ),
            )

    windows._task_request = observed_request


def catalog_roots(resources):
    """Omit plugin contents, but preserve the real package's catalog coordinates."""
    root = resources / "plugins"
    if not root.is_dir():
        raise AssertionError("Disposable packaged plugin directory is missing")
    return (root,)


def _update_failure_diagnostic(home, stage, error):
    """Keep the failing location, excluding raw exception text and request data."""
    from branespace.app.runtime.desktop.files import DesktopServiceError, json_bytes, write_bytes

    record = {
        "stage": stage,
        "exception": type(error).__name__,
        "frames": [
            {"file": Path(frame.filename).name, "function": frame.name, "line": frame.lineno}
            for frame in traceback.extract_tb(error.__traceback__)[-16:]
        ],
    }
    # Losing diagnostics must not replace or replay the original failure.
    with suppress(OSError, DesktopServiceError):
        write_bytes(home / "logs" / ("fixture-update-" + uuid4().hex + ".json"), json_bytes(record))


def _owner_preflight_diagnostics(home, owner, method="inspect_package_update"):
    """Retain bounded failure locations before the native protocol closes them."""
    from branespace.app.runtime.desktop.tls import bundled_tls_environment

    inspect = getattr(owner, method)

    @contextmanager
    def observed(*args, **options):
        stage = "runtime"
        try:
            bundled_tls_environment()
            stage = "inspection"
            with inspect(*args, **options) as value:
                stage = "participant"
                yield value
        except Exception as error:
            _update_failure_diagnostic(home, stage, error)
            raise

    setattr(owner, method, observed)


def _runner_completion_diagnostics(home, owner):
    """Observe the final callback before the service runner records its fixed failure."""
    run = owner._run_owned

    def observed(paths, **options):
        if paths.home != home:
            raise AssertionError("Completion diagnostic escaped the disposable home")
        callback = options.get("on_running")
        if callback is not None:

            def ready():
                try:
                    return callback()
                except Exception as error:
                    _update_failure_diagnostic(home, "completion", error)
                    raise

            options = options | {"on_running": ready}
        return run(paths, **options)

    owner._run_owned = observed


def _observe_session(home, application, generation, session, *, console_attached, in_job):
    """Retain child observations even when cooperative retirement clears the session."""
    from branespace.app.runtime.desktop.files import json_bytes, write_bytes

    children = tuple(session._children)
    path = home / "logs" / ("fixture-runtime-" + str(os.getpid()) + ".json")
    facts = {
        "pid": os.getpid(),
        "console_attached": console_attached,
        "in_job": in_job,
        "application": str(application),
        "generation": generation,
        "children": [{"role": child.role, "pid": child.process.pid} for child in children],
        "state": "running",
    }
    try:
        write_bytes(path, json_bytes(facts))
    except BaseException:
        session.stop()
        raise

    class Observation:
        def __enter__(self):
            session.__enter__()
            return self

        def wait(self):
            result = session.wait()
            facts["result"] = result
            return result

        def __exit__(self, *args):
            try:
                return session.__exit__(*args)
            finally:
                facts["state"] = "settled"
                facts["child_exits"] = [child.process.poll() for child in children]
                write_bytes(path, json_bytes(facts), replace=True)
                for child in children:
                    tail = child.errors.private_tail()
                    if tail:
                        write_bytes(
                            home
                            / "logs"
                            / ("fixture-" + str(os.getpid()) + "-" + child.role + ".txt"),
                            tail[-32768:],
                        )

    return Observation()


def install():
    if os.name != "nt":
        raise AssertionError("This fixture requires its Windows runtime")
    application, configuration, home, _user, _local = coordinates()
    from branespace.app.runtime.custody import direct_update, registration_update
    from branespace.app.runtime.desktop import application as desktop_application
    from branespace.app.runtime.desktop import runner, selection, windows
    from branespace.app.runtime.desktop.files import write_bytes
    from branespace.app.runtime.inspection import windows_update
    from branespace.app.runtime.web_shell import release_custody, supervisor

    # The archive and entrypoint signatures still undergo native authentication.
    # Only the synthetic release envelope and empty starter catalog are replaced.
    desktop_application.catalog_roots = catalog_roots
    for owner in (
        desktop_application,
        direct_update,
        registration_update,
        selection,
        supervisor,
        release_custody,
        windows_update,
    ):
        owner.verify_web_shell_release = release
    _task_diagnostics(home, windows)
    _owner_preflight_diagnostics(home, direct_update)
    _owner_preflight_diagnostics(home, windows_update, "_pending_package_snapshot")
    _runner_completion_diagnostics(home, runner)
    start = supervisor.start_web_shell

    def observed_start(spec, **options):
        if spec.app_home != home:
            raise AssertionError("Runtime escaped the disposable home")
        try:
            session = start(spec, **options)
        except BaseException:
            write_bytes(
                home / "logs" / ("fixture-startup-" + uuid4().hex + ".txt"),
                traceback.format_exc().encode()[-32768:],
            )
            raise
        if session is None:
            raise AssertionError("Unexpected setup in a paired fixture")
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.GetConsoleWindow.restype = ctypes.c_void_p
        api.GetCurrentProcess.restype = ctypes.c_void_p
        api.IsProcessInJob.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int),
        ]
        in_job = ctypes.c_int()
        if not api.IsProcessInJob(api.GetCurrentProcess(), None, ctypes.byref(in_job)):
            session.stop()
            raise AssertionError("Cannot inspect the disposable runner job")
        return _observe_session(
            home,
            application,
            configuration["generation"],
            session,
            console_attached=bool(api.GetConsoleWindow()),
            in_job=bool(in_job.value),
        )

    runner.start_web_shell = observed_start


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "prepare-schema":
        raise AssertionError("Choose prepare-schema and the copied candidate package")
    print(json.dumps(prepare_schema_candidate(Path(sys.argv[2]))), flush=True)
