"""Real ordinary-account task retirement; never execute the inert application.

Called by the disposable native application-lease probe for both fresh accounts.
The setup creates an unrelated SQLite fixture and physical file solely to prove
that registration removal leaves existing instance bytes intact.
"""

import base64
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from uuid import uuid4

from branespace.app.runtime.custody.registrations import (
    SharedPackageRegistration,
    registered_consumers,
)
from branespace.app.runtime.custody.updates import _PackageOwnerRetirement
from branespace.app.runtime.desktop import windows
from branespace.app.runtime.desktop.files import DesktopServiceError, is_locked
from branespace.app.runtime.desktop.selection import save
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError


def exercise(paths, application, selection):
    assert os.name == "nt"
    windows.user_sid()  # Requires this fixture's ordinary, non-administrator account.
    assert not paths.selection.exists()
    agent = windows.WindowsUserTask(paths)
    assert paths.label not in windows.task_names(paths)
    save(paths, selection)
    shared = SharedPackageRegistration.for_selection(paths, selection)
    shared.prepare()
    agent.publish(selection)
    shared.activate()
    database = paths.home / "retained-removal-fixture.sqlite3"
    physical = paths.home / "retained-removal-file.bin"
    assert not database.exists() and not physical.exists()
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE retained (value INTEGER NOT NULL)")
        connection.execute("INSERT INTO retained VALUES (37)")
    physical.write_bytes(b"physical file retained during application removal" * 4096)
    retained = {
        path: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths.home.rglob("*")
        if path.is_file()
    }

    def unchanged():
        for path, digest in retained.items():
            assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
        with closing(sqlite3.connect(database)) as connection:
            assert connection.execute("SELECT value FROM retained").fetchall() == [(37,)]

    def participant(snapshot):
        operation = str(uuid4())
        digest = hashlib.sha256(operation.encode("ascii")).hexdigest()
        return _PackageOwnerRetirement(paths, snapshot, operation, digest)

    # Cancelling after preparation preserves the real task and both registrations.
    with registered_consumers(paths, application) as snapshot:
        owner = participant(snapshot)
        try:
            assert owner.prepare() == "ready"
            assert is_locked(paths.directory / "runner.lock")
            try:
                with _acquire_installed_runtime_lock(paths.home):
                    raise AssertionError("Prepared removal released the private runtime lock")
            except WebShellRuntimeAlreadyActiveError:
                pass
        finally:
            owner.close()
        assert json.loads((owner.attempt / "state.json").read_text())["phase"] == "cancelled"
        snapshot.require_current()
    shared.require_active()
    assert paths.label in windows.task_names(paths)
    assert paths.selection.exists()
    assert not is_locked(paths.directory / "runner.lock")
    unchanged()
    print("WINDOWS_REMOVAL_CANCELLED_WITH_REAL_TASK_AND_DATA_PRESERVED", flush=True)

    # Match the protected native reservation to the frozen public inventory.
    # The elevated fixture independently freezes/checks this digest before
    # publishing the hold. The ordinary owner never writes the shared marker.
    operation = str(uuid4())
    inventory = hashlib.sha256(
        b"branespace.windows_package_consumers.v1\n" + shared._record("active")
    ).hexdigest()
    prefix = (
        "branespace.windows_package_retirement.v1\n"
        + operation
        + "\n"
        + inventory
        + "\n"
        + str(application)
        + "\n"
    ).encode("utf-8")
    with registered_consumers(paths, application) as snapshot:
        owner = _PackageOwnerRetirement(
            paths, snapshot, operation, hashlib.sha256(prefix).hexdigest()
        )
        try:
            assert owner.prepare() == "ready"
            print(
                "WINDOWS_REMOVAL_RESERVATION_READY " + base64.b64encode(prefix).decode(), flush=True
            )
            assert input() == "reserved"
            owner.retire(retirement_prefix=prefix)
            assert owner.state == "completed"
            snapshot.require_current()
            try:
                owner.retire(retirement_prefix=prefix)
            except DesktopServiceError as error:
                assert str(error) == "removal_incomplete"
            else:
                raise AssertionError("Completed retirement was replayed")
        finally:
            owner.close()
    assert json.loads((owner.attempt / "state.json").read_text())["phase"] == "completed"
    assert paths.label not in windows.task_names(paths)
    assert not paths.selection.exists() and not paths.state.exists()
    try:
        shared.phase()
    except DesktopServiceError as error:
        assert str(error) == "update_incomplete"
    else:
        raise AssertionError("Retirement cleared the shared startup hold")
    unchanged()
    print("WINDOWS_RESERVED_OWNER_RETIRED_REAL_TASK_DATA_AND_HOLD_PRESERVED", flush=True)
    assert input() == "released"
    assert shared.phase() is None
    with registered_consumers(paths, application) as empty:
        assert not empty.consumers
    assert application.is_dir()
    assert not is_locked(paths.directory / "runner.lock")
    with _acquire_installed_runtime_lock(paths.home):
        pass
    unchanged()
    print("WINDOWS_STOPPED_OWNER_RETIRED_REAL_TASK_DATABASE_AND_FILES_PRESERVED", flush=True)
