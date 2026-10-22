"""Disposable native inventory/client rehearsal, run as an ordinary Windows user."""


def main():
    import sys
    import traceback
    from pathlib import Path
    from uuid import uuid4

    # Report the closed outer failure, not TimeoutExpired's entire encoded script.
    sys.excepthook = lambda kind, error, trace: traceback.print_exception(
        kind, error, trace, chain=False
    )
    sys.path.insert(0, sys.argv[1])
    from branespace.app.runtime.custody.registrations import SharedPackageRegistration
    from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths
    from branespace.app.runtime.desktop.windows import user_paths
    from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec

    application = Path(sys.argv[2])
    user, local = user_paths()
    home = user / ("branespace-inventory-" + uuid4().hex)
    paths = ServicePaths(home, user, "win32", local)
    selection = DesktopSelection(
        WebShellLaunchSpec(
            compatibility_record_path=application / "release/record.json",
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            compatibility_lock_path=application / "release/lock.json",
            shell_archive_path=application / "release/shell.tar.gz",
            core_wheel_path=application / "release/core.whl",
            integration_contract_path=application / "release/contract.md",
            app_home=home,
        ),
        str(uuid4()),
        application / "runtime/python.exe",
    )
    assert not home.exists() and not paths.directory.exists()
    client = SharedPackageRegistration.for_selection(paths, selection)
    assert client is not None and client.phase() is None
    client.prepare()
    assert client.phase() == "preparing"
    client.activate()
    client.require_active()
    client.prepare()  # An explicit idempotent registration is still the same one.
    client.activate()
    client.retire()
    assert client.phase() == "retiring"
    client.remove_retired()
    assert client.phase() is None
    assert not home.exists() and not paths.directory.exists()
    print("ACTUAL_WINDOWS_REGISTRATION_CLIENT_PASSED_NO_INSTANCE_CREATED", flush=True)

    # Private inventory uses real bootstrap identity, files, locks and native tasks.
    # Inventory inspection opens no database, Core, Shell or selected runtime.
    # The separate retirement probe below creates its own unrelated SQLite fixture.
    from contextlib import contextmanager
    from dataclasses import replace

    from branespace.app.runtime.custody.registrations import (
        registered_consumers,
        registered_package_consumers,
    )
    from branespace.app.runtime.desktop import windows
    from branespace.app.runtime.desktop.files import (
        DesktopServiceError,
        json_bytes,
        registration_locked,
        write_bytes,
    )
    from branespace.app.runtime.desktop.selection import save
    from branespace.bootstrap.home.installed_runtime import (
        InstalledRuntimeMetadata,
        persist_installed_runtime_metadata,
    )

    @contextmanager
    def rejected(code):
        try:
            yield
        except DesktopServiceError as error:
            assert str(error) == code, (str(error), code)
        else:
            raise AssertionError("Expected closed private inventory failure: " + code)

    metadata = persist_installed_runtime_metadata(
        home, InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued()
    )
    selection = replace(selection, installation_id=metadata.installation_id)
    paths.prepare()
    save(paths, selection)
    client = SharedPackageRegistration.for_selection(paths, selection)
    client.prepare()
    agent = windows.WindowsUserTask(paths)
    agent.publish(selection)
    client.activate()
    assert windows.user_sid() == client._facts[1]
    public = client._record("active")
    import hashlib

    digest = hashlib.sha256(b"branespace.windows_package_consumers.v1\n" + public).hexdigest()
    print("PRIVATE_INVENTORY_READY " + digest, flush=True)
    assert input() == "frozen"
    from time import monotonic

    inspection_started = monotonic()
    print("PRIVATE_INSPECTION_STARTED", file=sys.stderr, flush=True)
    with registered_package_consumers(paths, application, (public,)) as snapshot:
        assert len(snapshot.consumers) == 1 and snapshot.consumers[0].selection == selection
        snapshot.require_current()
    print(
        "PRIVATE_INSPECTION_BASELINE",
        round(monotonic() - inspection_started, 3),
        file=sys.stderr,
        flush=True,
    )
    # These inspections run while the elevated fixture retains both the shared
    # registry and the two native entry images. No app entry may be launched here.
    for index, changed in ((1, b"S-1-5-18"), (4, b"c" * 64), (6, b"retiring")):
        fields = public.split(b"\n")
        fields[index] = changed
        with (
            rejected("registration_changed"),
            registered_package_consumers(paths, application, (b"\n".join(fields),)),
        ):
            raise AssertionError("A mismatched public record was accepted")
        print(
            "PRIVATE_INSPECTION_REJECTION",
            index,
            round(monotonic() - inspection_started, 3),
            file=sys.stderr,
            flush=True,
        )
    with (
        rejected("registration_changed"),
        registered_package_consumers(paths, application, (public, public)),
    ):
        raise AssertionError("A duplicate public record was accepted")
    with (
        rejected("registration_inventory_unavailable"),
        registered_package_consumers(paths, application, ()),
    ):
        raise AssertionError("A missing public inventory was accepted")
    print("PRIVATE_INVENTORY_MATCHED_UNDER_NATIVE_HOLDS", flush=True)
    assert input() == "released"
    import faulthandler

    def checkpoint(value):
        # These are protocol milestones, not buffered console messages. Each
        # bounded parent wait covers one phase; retain a stack if it stalls.
        faulthandler.cancel_dump_traceback_later()
        faulthandler.dump_traceback_later(25)
        print(value, flush=True)

    faulthandler.dump_traceback_later(25)
    assert paths.label in windows.task_names(paths)
    assert agent._request("inspect", selection)["instances"] == 0
    with registered_consumers(paths, application) as snapshot:
        assert len(snapshot.consumers) == 1 and snapshot.consumers[0].selection == selection
        assert len(snapshot.sha256) == 64
        snapshot.require_current()
        checkpoint("PRIVATE_INVENTORY_CURRENT_SNAPSHOT_READY")
        with rejected("service_busy"), registration_locked(paths.directory.parent):
            raise AssertionError("Private registration custody was not retained")
        changed = replace(
            selection,
            spec=replace(selection.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64),
        )
        write_bytes(paths.selection, json_bytes(changed.payload()), replace=True)
        with rejected("registration_changed"):
            snapshot.require_current()
        write_bytes(paths.selection, json_bytes(selection.payload()), replace=True)
        snapshot.require_current()
    with rejected("registration_inventory_unavailable"):
        snapshot.require_current()
    checkpoint("PRIVATE_INVENTORY_CHANGED_SELECTION_REFUSED")
    windows.remove_file(paths.selection)
    with rejected("registration_changed"), registered_consumers(paths, application):
        raise AssertionError("A hidden orphan startup task was ignored")
    save(paths, selection)
    agent.remove()
    with rejected("registration_changed"), registered_consumers(paths, application):
        raise AssertionError("A missing native task was accepted")
    client.retire()
    client.remove_retired()
    windows.remove_file(paths.selection)
    with registered_consumers(paths, application) as snapshot:
        assert not snapshot.consumers
    assert paths.label not in windows.task_names(paths)
    faulthandler.cancel_dump_traceback_later()
    print("PRIVATE_WINDOWS_INVENTORY_PASSED_REAL_TASKS_NO_DATABASE_OR_RUNTIME", flush=True)
    from tests.unit.release.web_shell_delivery.windows_removal.owner_retirement import exercise

    exercise(paths, application, selection)


if __name__ == "__main__":
    main()
