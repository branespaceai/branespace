"""Ordinary Windows account preflight against real private SQLite and a task.

Only portable-runtime/release verification is substituted, as in the POSIX
candidate-preflight fixture. Native account identity, protected application
inputs, private records, Task Scheduler readback and selected storage are real.
The elevated fixture retains the public inventory during this call. No Core,
task start/stop, storage admission, package replacement or release claim follows.
"""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import ExitStack
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4


def _temporary_database_probe():
    # A real file-backed temporary database forces SQLite's Windows temp-path
    # lookup. The fixture child deliberately has no inherited TMP/TEMP.
    try:
        connection = sqlite3.connect("")
        try:
            connection.execute("PRAGMA cache_size = 1")
            connection.execute("CREATE TABLE probe (value BLOB)")
            connection.execute("INSERT INTO probe VALUES (zeroblob(65536))")
            connection.commit()
        finally:
            connection.close()
    except sqlite3.OperationalError as error:
        if error.sqlite_errorcode != sqlite3.SQLITE_CANTOPEN:
            raise
        return False
    return True


def prepare_storage(paths, shared):
    """Seed one stopped real database independently of the inspection cases."""
    from branespace.app.runtime.desktop import runner, windows
    from branespace.app.runtime.desktop.files import directory
    from branespace.app.runtime.storage import selection

    assert windows.user_sid() == shared._facts[1]
    assert windows.user_paths() == (paths.user_home, paths.local_state_home)
    prior_temporary = _temporary_database_probe()
    temporary = paths.home / "fixture-temporary"
    directory(temporary, private=True, create=True)
    _exercise_phase_reader(temporary)
    os.environ.update(TEMP=str(temporary), TMP=str(temporary))
    assert _temporary_database_probe()
    print(
        json.dumps(
            {
                "cleared_environment_temporary_database": prior_temporary,
                "private_temporary_database": True,
            }
        ),
        file=sys.stderr,
        flush=True,
    )
    # Synthetic old code digest; the old schema, database and admission receipt
    # are real. No old release artifact or compatibility lock is manufactured.
    print("preflight-fixture-initialize-selected-storage", file=sys.stderr, flush=True)
    with patch.object(selection, "_artifact_digest", return_value="0" * 64):
        selection.initialize_selected_core(paths.home)
    runner.record(paths, "stopped", attempts=[])
    print("preflight-fixture-selected-storage-ready", file=sys.stderr, flush=True)


def exercise(installed, candidate, paths, selected, shared):
    from branespace.app.runtime.custody import direct_update, storage
    from branespace.app.runtime.desktop import application, management, runner, windows
    from branespace.app.runtime.desktop.files import (
        DesktopServiceError,
        directory,
        json_bytes,
        write_bytes,
    )
    from branespace.bootstrap.storage.files import read_bindings
    from branespace.bootstrap.storage.maintenance import read_maintenance
    from branespace.data_layer.sqlite.database.manager import database_path

    prepare_storage(paths, shared)
    before = read_bindings(paths.home)
    saved_selection, saved_state = paths.selection.read_bytes(), paths.state.read_bytes()
    database = database_path(paths.home)
    database_digest = hashlib.sha256(database.read_bytes()).hexdigest()
    records = (shared._record("active"),)
    public_before = records[0]
    update_id = str(uuid4())

    def spec(root, home):
        assert home == paths.home
        return replace(
            selected.spec,
            **{key: root / "release" / name for key, name in application.RELEASE_FILES.items()},
            expected_compatibility_record_sha256="sha256:" + "b" * 64,
            plugin_source_roots=(root / "plugins",),
        )

    def inspect(root):
        return direct_update.inspect_package_update(
            paths, installed, spec(root, paths.home), records, update_id=update_id
        )

    def unchanged():
        assert read_bindings(paths.home) == before
        assert read_maintenance(paths.home) is None
        assert hashlib.sha256(database.read_bytes()).hexdigest() == database_digest
        assert paths.selection.read_bytes() == saved_selection
        assert shared._record("active") == public_before

    with (
        patch.object(application, "app_spec", side_effect=spec),
        patch.object(direct_update, "verify_web_shell_release") as release,
        patch.object(
            management, "_stop", side_effect=AssertionError("preflight stopped a runtime")
        ),
        patch.object(windows.WindowsUserTask, "start", side_effect=AssertionError("task started")),
        patch.object(windows.WindowsUserTask, "stop", side_effect=AssertionError("task stopped")),
        patch.object(
            windows.WindowsUserTask, "publish", side_effect=AssertionError("task changed")
        ),
        patch.object(
            storage, "admit_selected_core_update", side_effect=AssertionError("DB admitted")
        ),
    ):
        with inspect(candidate) as (snapshot, prepared):
            plans, scopes = prepared
            assert len(plans) == len(scopes) == 1
            plan, scope = plans[0], scopes[0]
            assert plan.before == selected and not plan.was_running
            assert plan.after.installation_id == selected.installation_id
            assert plan.after.interpreter == selected.interpreter
            assert plan.after.spec.app_home == selected.spec.app_home
            assert plan.storage_before == before[1]
            assert plan.storage_after.provider_id == plan.storage_before.provider_id
            assert plan.storage_after.profile == plan.storage_before.profile
            assert plan.storage_after.artifact_digest != "0" * 64
            assert scope is not None and scope.storage.pending == ()
            scope.storage.require_compatible_forward()
            snapshot.require_current()
        unchanged()
        yield "ordinary-account-inspects-exact-selected-storage-without-mutation"

        # This ordinary fixture calls the shared preparation owner directly;
        # the native read-only preflight entrypoint remains read-only. Future
        # installer protocol wiring must retain the same live private custody.
        from branespace.app.runtime.custody.updates import PackagePreparationCustody
        from branespace.app.runtime.desktop.files import is_locked, locked
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )
        from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        def rejected_lock(factory, expected):
            try:
                with factory():
                    raise AssertionError("A competing operation acquired prepared custody")
            except expected:
                pass

        with inspect(candidate) as (snapshot, prepared), ExitStack() as custody:
            preparation = PackagePreparationCustody(
                snapshot,
                prepared[0],
                update_id=update_id,
                selection_digest="c" * 64,
                custody=custody,
            )
            assert preparation.prepare() == "ready" and preparation.group is None
            assert is_locked(paths.directory / "runner.lock")
            rejected_lock(lambda: locked(paths.directory / "runner.lock"), DesktopServiceError)
            rejected_lock(
                lambda: _acquire_installed_runtime_lock(paths.home),
                WebShellRuntimeAlreadyActiveError,
            )
            rejected_lock(
                lambda: personal_storage_maintenance(paths.home, require_existing=True),
                CoreStorageUnavailable,
            )
            unchanged()
        with (
            locked(paths.directory / "runner.lock"),
            _acquire_installed_runtime_lock(paths.home),
            personal_storage_maintenance(paths.home, require_existing=True),
        ):
            pass
        unchanged()
        yield "ordinary-windows-preparation-excludes-startup-and-storage-then-releases"

        with inspect(candidate) as (snapshot, prepared), ExitStack() as custody:
            preparation = PackagePreparationCustody(
                snapshot,
                prepared[0],
                update_id=update_id,
                selection_digest="c" * 64,
                custody=custody,
            )
            with _acquire_installed_runtime_lock(paths.home):
                try:
                    preparation.prepare()
                except WebShellRuntimeAlreadyActiveError:
                    pass
                else:
                    raise AssertionError("A busy runtime was admitted for preparation")
            assert is_locked(paths.directory / "runner.lock")
            try:
                preparation.prepare()
            except DesktopServiceError as error:
                assert str(error) == "update_incomplete", str(error)
            else:
                raise AssertionError("Uncertain preparation was replayed")
        with (
            locked(paths.directory / "runner.lock"),
            _acquire_installed_runtime_lock(paths.home),
            personal_storage_maintenance(paths.home, require_existing=True),
        ):
            pass
        unchanged()
        yield "failed-windows-preparation-retains-partial-custody-without-replay"

        private_candidate = paths.home / "private-candidate"
        directory(private_candidate, private=True, create=True)
        try:
            with inspect(private_candidate):
                raise AssertionError("Private candidate entered shared preflight")
        except DesktopServiceError as error:
            assert str(error) == "invalid_app_bundle", str(error)
        unchanged()
        yield "private-candidate-refused"

        release.side_effect = DesktopServiceError("invalid_app_bundle")
        try:
            with inspect(candidate):
                raise AssertionError("Rejected release entered preflight")
        except DesktopServiceError as error:
            assert str(error) == "invalid_app_bundle", str(error)
        release.side_effect = None
        unchanged()
        yield "rejected-release-preserves-storage-and-registration"

        runner.record(paths, "starting", attempts=[])
        try:
            with inspect(candidate):
                raise AssertionError("Unsettled runtime entered preflight")
        except DesktopServiceError as error:
            assert str(error) == "update_postponed", str(error)
        finally:
            write_bytes(paths.state, saved_state, replace=True)
        unchanged()
        yield "unsettled-runtime-postponed"

        hold = paths.directory / "registration-update.json"
        write_bytes(hold, json_bytes({**plan.evidence(), "phase": "pending"}))
        try:
            with inspect(candidate):
                raise AssertionError("Existing update hold entered new preflight")
        except DesktopServiceError as error:
            assert str(error) == "update_incomplete", str(error)
        finally:
            windows.remove_file(hold)
        unchanged()
        yield "prior-update-hold-preserved"
    assert paths.state.read_bytes() == saved_state


_UPDATE_PHASES = frozenset(
    {
        "inspected",
        "repairing",
        "preparing",
        "prepared",
        "stopping",
        "stopped",
        "backing_up",
        "backed_up",
        "admitting_storage",
        "storage_admitted",
        "registering",
        "selected",
        "publishing",
        "published",
        "completing",
        "completed",
        "cancelling",
        "cancelled",
    }
)


def _write_phase_timing(attempt, phases):
    from branespace.app.runtime.desktop.files import DesktopServiceError, json_bytes, write_bytes

    # The Windows observer's protected read can temporarily exclude replacement.
    # Only the product's durable checkpoint can determine the update's outcome.
    try:
        write_bytes(
            attempt / "fixture-phase-timing.json", json_bytes({"phases": phases}), replace=True
        )
    except OSError, DesktopServiceError:
        return False
    return True


def _exercise_phase_reader(directory):
    from branespace.app.runtime.desktop.files import read_json, remove_file
    from branespace.bootstrap.windows.custody import private_directory

    timing = directory / "fixture-phase-timing.json"
    first = [{"phase": "stopping", "elapsed_ms": 1}]
    next_phases = [*first, {"phase": "stopped", "elapsed_ms": 2}]
    assert _write_phase_timing(directory, first)
    try:
        with (
            private_directory(directory) as private,
            private.api.opened(private.handle, timing.name, directory=False),
        ):
            assert not _write_phase_timing(directory, next_phases)
            assert read_json(timing) == {"phases": first}
        assert _write_phase_timing(directory, next_phases)
        assert read_json(timing) == {"phases": next_phases}
        print("fixture-timing-reader-conflict-contained", file=sys.stderr, flush=True)
    finally:
        remove_file(timing)


def require_owner_phase(attempt, expected):
    from itertools import islice

    from branespace.app.runtime.desktop.files import read_json

    phase = read_json(attempt / "state.json").get("phase")
    if phase == expected:
        return
    observed = phase if type(phase) is str and phase in _UPDATE_PHASES else "unrecognized"
    # Print only source lines in this fixture and its protocol owner. Other
    # private journal fields, filenames, paths and exception text stay private.
    sites = []
    known = {"updates.py", "windows.py", "files.py", "custody.py", "owner_preflight_fixture.py"}
    try:
        for path in islice(attempt.glob("failure-*.json"), 4):
            record = read_json(path)
            if record.get("schema") != "branespace.windows_owner_failure.v1":
                continue
            frames = record.get("frames")
            if type(frames) is not list or len(frames) > 8:
                continue
            for frame in frames:
                if type(frame) is not dict:
                    continue
                name, line = frame.get("file"), frame.get("line")
                if (
                    type(name) is str
                    and name in known
                    and type(line) is int
                    and 1 <= line <= 100000
                ):
                    sites.append((name, line))
    except OSError, RuntimeError:
        pass
    raise AssertionError(f"Owner phase expected={expected} observed={observed} source={sites}")


def _phase_observation(paths, update_id):
    from branespace.app.runtime.desktop.files import read_json

    attempt = paths.directory.parent.parent / "package-updates" / update_id
    try:
        value = read_json(attempt / "fixture-phase-timing.json")
    except OSError, RuntimeError:
        return {"phases": []}
    phases = value.get("phases")
    if (
        type(phases) is not list
        or len(phases) > 32
        or any(
            type(item) is not dict
            or set(item) != {"phase", "elapsed_ms"}
            or type(item["phase"]) is not str
            or item["phase"] not in _UPDATE_PHASES
            or type(item["elapsed_ms"]) is not int
            or not 0 <= item["elapsed_ms"] <= 600000
            for item in phases
        )
    ):
        return {"phases": []}
    result = {"phases": phases}
    try:
        failure = read_json(attempt / "fixture-recovery-failure.json")
    except OSError, RuntimeError:
        return result
    if (
        type(failure) is dict
        and set(failure) == {"exception", "frames"}
        and type(failure["exception"]) is str
        and failure["exception"].isidentifier()
        and type(failure["frames"]) is list
        and len(failure["frames"]) <= 16
        and all(
            type(frame) is dict
            and set(frame) == {"file", "function", "line"}
            and type(frame["file"]) is str
            and frame["file"].endswith(".py")
            and frame["file"][:-3].isidentifier()
            and type(frame["function"]) is str
            and (
                frame["function"].isidentifier()
                or frame["function"] in {"<genexpr>", "<lambda>", "<listcomp>"}
            )
            and type(frame["line"]) is int
            and 0 < frame["line"] <= 100000
            for frame in failure["frames"]
        )
    ):
        result["recovery_failure"] = failure
    else:
        result["recovery_diagnostic_rejected"] = True
    return result


def observe_native_command(arguments, *, paths, update_id, timeout):
    """Observe one fixture child; an expired wait neither kills nor relaunches it."""
    started = time.monotonic()
    process = subprocess.Popen(
        arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    while True:
        remaining = timeout - (time.monotonic() - started)
        try:
            stdout, stderr = process.communicate(timeout=max(0, min(15, remaining)))
        except subprocess.TimeoutExpired:
            print(
                "fixture-native-wait "
                + json.dumps(
                    {
                        "elapsed_ms": int((time.monotonic() - started) * 1000),
                        **_phase_observation(paths, update_id),
                    }
                ),
                file=sys.stderr,
                flush=True,
            )
            if time.monotonic() - started >= timeout:
                raise
        else:
            print(
                "fixture-native-finished "
                + json.dumps(
                    {
                        "elapsed_ms": int((time.monotonic() - started) * 1000),
                        **_phase_observation(paths, update_id),
                    }
                ),
                file=sys.stderr,
                flush=True,
            )
            return subprocess.CompletedProcess(arguments, process.returncode, stdout, stderr)


def native_candidate_substitutions(*, fail_stopped_checkpoint=False):
    """Synthetic release admission and an optional stopped-record interruption.

    Loaded by that candidate's explicit sitecustomize, never product code. Real
    native owner transport, protected paths, ordinary identity, private task and
    selected SQLite inspection still run. This is not release qualification.
    """
    from pathlib import Path

    from branespace.app.runtime.custody import direct_update, registration_update, storage
    from branespace.app.runtime.desktop import application, management, windows
    from branespace.app.runtime.web_shell import release_custody
    from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec

    if not {
        "--package-owner-preflight",
        "--package-owner-prepare",
        "--package-owner-repair",
    }.intersection(sys.argv):
        return

    def spec(root, home):
        # The native child must supply its own private temp location before any
        # SQLite connection. Exercise a real on-disk SQLite temporary database.
        _user, local = windows.user_paths()
        scratch = Path(os.environ["TEMP"])
        assert scratch == Path(os.environ["TMP"])
        assert scratch.parent == local / "branespace/temporary"
        windows.private_directory(scratch)
        assert _temporary_database_probe()
        return WebShellLaunchSpec(
            **{key: root / "release" / name for key, name in application.RELEASE_FILES.items()},
            expected_compatibility_record_sha256="sha256:"
            + (
                hashlib.sha256((root / "release/shell-compatibility.json").read_bytes()).hexdigest()
                if "--package-owner-preflight" not in sys.argv
                else "b" * 64
            ),
            app_home=home,
            plugin_source_roots=(root / "plugins",),
        )

    def forbidden(*args, **kwargs):
        raise AssertionError("Read-only native preflight attempted mutation")

    application.app_spec = spec
    direct_update.verify_web_shell_release = lambda **_kwargs: None
    management._stop = forbidden
    windows.WindowsUserTask.start = forbidden
    windows.WindowsUserTask.stop = forbidden
    windows.WindowsUserTask.publish = forbidden
    if "--package-owner-preflight" in sys.argv:
        storage.admit_selected_core_update = forbidden
    else:
        # Only the synthetic release verifier is substituted. The native signed
        # archive/candidate and provider's real canonical admission still run.
        def installed_release(**kwargs):
            record = kwargs["compatibility_record_path"]
            assert hashlib.sha256(record.read_bytes()).hexdigest() == (
                kwargs["expected_compatibility_record_sha256"].removeprefix("sha256:")
            )

        release_custody.verify_web_shell_release = installed_release
        registration_update.verify_web_shell_release = installed_release
        from branespace.app.runtime.inspection import windows_update

        windows_update.verify_web_shell_release = installed_release

        from contextlib import contextmanager

        from branespace.app.runtime.custody import personal_backup, updates
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes

        original_liveness = personal_backup.backup_liveness

        @contextmanager
        def short_backup_liveness(reply):
            pulses = []

            def observed_pulse():
                reply()
                pulses.append(True)

            with original_liveness(observed_pulse, interval=0.01):
                yield
            assert pulses, "Native fixture did not exercise backup liveness frames"

        personal_backup.backup_liveness = short_backup_liveness
        original_phase = updates._WindowsPackagePreparation._phase
        started, phases = time.monotonic(), []

        def phase(owner, value):
            if (
                fail_stopped_checkpoint
                and "--package-owner-prepare" in sys.argv
                and value == "stopped"
            ):
                # Lose the acknowledgement after real private settlement,
                # before backup or a native file move. Repair uses the same
                # retained stopping record; no fixture state is rewritten.
                raise OSError("Disposable stopped-checkpoint interruption")
            original_phase(owner, value)
            if value == "backing_up":
                time.sleep(0.1)  # Exercise native relay liveness without a large archive.
            if value not in _UPDATE_PHASES or len(phases) >= 32:
                raise AssertionError("Unknown disposable update phase")
            phases.append({"phase": value, "elapsed_ms": int((time.monotonic() - started) * 1000)})
            _write_phase_timing(owner.attempt, phases)

        updates._WindowsPackagePreparation._phase = phase

        original_pending = windows_update._pending_package_snapshot

        @contextmanager
        def pending(request, update_id, candidate_spec):
            try:
                with original_pending(request, update_id, candidate_spec) as value:
                    yield value
            except Exception as error:
                # Fixture-owned facts only: no messages, locals or private paths.
                import traceback

                anchor, *_ = windows_update.windows_package_request(request, update_id)
                attempt = anchor.directory.parent.parent / "package-updates" / update_id
                write_bytes(
                    attempt / "fixture-recovery-failure.json",
                    json_bytes(
                        {
                            "exception": type(error).__name__,
                            "frames": [
                                {
                                    "file": Path(frame.filename).name,
                                    "function": frame.name,
                                    "line": frame.lineno,
                                }
                                for frame in traceback.extract_tb(error.__traceback__)[-16:]
                            ],
                        }
                    ),
                    replace=True,
                )
                raise

        windows_update._pending_package_snapshot = pending
