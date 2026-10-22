"""Ordinary-account observations around the actual native removal entry."""

import hashlib
import json
import sqlite3
import subprocess
from contextlib import closing

from branespace.app.runtime.desktop import runner, windows
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    is_locked,
    read_json,
    write_bytes,
)


def exercise(paths, application, selection, shared, command):
    database = paths.home / "native-removal-fixture.sqlite3"
    physical = paths.home / "native-removal-physical.bin"
    if not database.exists():
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("CREATE TABLE retained (value INTEGER NOT NULL)")
            connection.execute("INSERT INTO retained VALUES (41)")
        physical.write_bytes(b"native removal must preserve physical bytes" * 4096)
    hashes = {
        path: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths.home.rglob("*")
        if path.is_file()
    }
    before = paths.selection.read_bytes()
    scenario, identity = command["scenario"], command["id"]
    state = paths.state.read_bytes() if paths.state.exists() else None
    if scenario == "group-busy":
        runner.record(paths, "starting", attempts=[])
    try:
        result = subprocess.run(
            [str(application / "bin/Branespace.exe"), "--branespace-package-retire", identity],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=90,
        )
        assert result.returncode == (75 if scenario in {"unreserved", "group-busy"} else 0), (
            scenario,
            result.returncode,
        )
        assert not result.stdout and not result.stderr
    finally:
        if scenario == "group-busy":
            if state is None:
                windows.remove_file(paths.state)
            else:
                write_bytes(paths.state, state, replace=True)
    print("native-removal-command-returned", flush=True)
    assert json.loads(input()) == {"operation": "owner-scope-released", "id": identity}
    for path, digest in hashes.items():
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT value FROM retained").fetchall() == [(41,)]
    attempt = paths.directory.parent.parent / "package-removals" / identity
    assert not is_locked(paths.directory / "runner.lock")
    if scenario in {"retire", "group-retire", "group-files"}:
        assert read_json(attempt / "state.json")["phase"] == "completed"
        assert not paths.selection.exists() and not paths.state.exists()
        assert paths.label not in windows.task_names(paths)
        if scenario == "group-files":
            assert not application.exists()
        else:
            try:
                shared.phase()
            except DesktopServiceError as error:
                assert str(error) == "update_incomplete"
            else:
                raise AssertionError("Native removal cleared the pending startup hold")
    else:
        assert read_json(attempt / "state.json")["phase"] == "cancelled"
        assert paths.selection.read_bytes() == before
        windows.WindowsUserTask(paths).require_definition(selection)
        shared.require_active()
    print("native-removal-" + scenario + "-private-data-preserved", flush=True)
    return scenario in {"retire", "group-retire", "group-files"}
