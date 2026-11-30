"""Ordinary disposable user owns its private registration throughout the probe."""

import hashlib
import json
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, sys.argv[1])
# Explicit pinned host dependency path for this isolated disposable fixture.
sys.path.append(str(Path(sys.base_prefix) / "Lib/site-packages"))
from branespace.app.runtime.custody.registrations import SharedPackageRegistration
from branespace.app.runtime.desktop import windows
from branespace.app.runtime.desktop.files import DesktopServiceError, json_bytes, write_bytes
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    persist_installed_runtime_metadata,
)

app = Path(sys.argv[2])
user, local = windows.user_paths()
home = user / ("branespace-owner-inspection-" + uuid4().hex)
paths = ServicePaths(home, user, "win32", local)
metadata = persist_installed_runtime_metadata(
    home, InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued()
)
selected = DesktopSelection(
    WebShellLaunchSpec(
        compatibility_record_path=app / "release/shell-compatibility.json",
        expected_compatibility_record_sha256="sha256:" + "a" * 64,
        compatibility_lock_path=app / "release/compatibility-lock.json",
        shell_archive_path=app / "release/shell.tar.gz",
        core_wheel_path=app / "release/core.whl",
        integration_contract_path=app / "release/integration-contract.md",
        app_home=home,
        plugin_source_roots=(app / "plugins",),
    ),
    metadata.installation_id,
    app / "runtime/python.exe",
)
paths.prepare()
save(paths, selected)
client = SharedPackageRegistration.for_selection(paths, selected)
agent = windows.WindowsUserTask(paths)
published = False
try:
    client.prepare()
    from tests.unit.release.web_shell_delivery.windows_tasks import running_package_support

    original_script, original_request = windows._TASK_SCRIPT, windows._task_request
    running_package_support._task_diagnostics(home, windows)
    try:
        agent.publish(selected)
    finally:
        windows._TASK_SCRIPT, windows._task_request = original_script, original_request
        for path in (home / "logs").glob("fixture-task-*.json"):
            # Only this first publication is instrumented; later fixture homes
            # and protocol stdout retain their existing behavior.
            print(
                "first-task-publication " + json.dumps(json.loads(path.read_bytes())),
                file=sys.stderr,
                flush=True,
            )
    published = True
    client.activate()
    original = paths.selection.read_bytes()
    print("ready", flush=True)
    while True:
        command = json.loads(input())
        if command["operation"] == "finish":
            break
        if command["operation"] == "native-removal":
            from tests.unit.release.web_shell_delivery.windows_removal.native_owner_client import (
                exercise,
            )

            if exercise(paths, app, selected, client, command):
                published = False
            continue
        if command["operation"] == "prepare-storage":
            from tests.unit.release.web_shell_delivery.windows_package.owner_preflight_fixture import (
                prepare_storage,
            )

            prepare_storage(paths, client)
            print("ordinary-owner-stopped-storage-prepared", flush=True)
            continue
        if command["operation"] == "listener-transfer":
            from tests.unit.release.web_shell_delivery.windows_tasks.test_listener_transfer import (
                exercise_native_listeners,
            )

            exercise_native_listeners()
            print("ordinary-process-listener-transfer-checks-passed", flush=True)
            continue
        if command["operation"] == "retirement":
            from tests.unit.release.web_shell_delivery.windows_tasks.test_update_retirement import (
                exercise_native_retirement,
            )

            exercise_native_retirement(app)
            print("ordinary-process-retirement-checks-passed", flush=True)
            continue
        if command["operation"] == "removal-retirement":
            from tests.unit.release.web_shell_delivery.windows_removal.test_native_running import (
                exercise_native_running_removal,
            )

            exercise_native_running_removal(app)
            print("ordinary-running-removal-checks-passed", flush=True)
            continue
        if command["operation"] == "service-resume":
            from tests.unit.release.web_shell_delivery.windows_tasks.test_service_resume import (
                exercise_native_resume,
            )

            exercise_native_resume()
            print("ordinary-process-service-resume-checks-passed", flush=True)
            continue
        if command["operation"] == "storage-transfer":
            from tests.unit.release.web_shell_delivery.windows_tasks.test_storage_transfer import (
                exercise_native_transfers,
            )

            exercise_native_transfers()
            print("ordinary-process-storage-transfer-checks-passed", flush=True)
            continue
        if command["operation"] == "preflight":
            import faulthandler

            from tests.unit.release.web_shell_delivery.windows_package.owner_preflight_fixture import (
                exercise,
            )

            # Capture the exact blocked frame before the external 90-second
            # fixture deadline. This ordinary account owns only synthetic data.
            faulthandler.dump_traceback_later(60, file=sys.stderr)
            try:
                for check in exercise(app, Path(command["candidate"]), paths, selected, client):
                    faulthandler.cancel_dump_traceback_later()
                    print(check, flush=True)
                    faulthandler.dump_traceback_later(60, file=sys.stderr)
            finally:
                faulthandler.cancel_dump_traceback_later()
            print("preflight-checked", flush=True)
            continue
        if command["operation"] in {"native-preflight", "native-prepare", "native-recover"}:
            from branespace.app.runtime.desktop import runner
            from branespace.bootstrap.storage.files import read_bindings
            from branespace.bootstrap.storage.maintenance import read_maintenance
            from branespace.data_layer.sqlite.database.manager import database_path

            database = database_path(home)
            before_db = hashlib.sha256(database.read_bytes()).hexdigest()
            before_bindings = read_bindings(home)
            before_state = paths.state.read_bytes()
            before_public = client._record("active")
            scenario = command["scenario"]
            if scenario == "busy":
                runner.record(paths, "starting", attempts=[])
            if scenario == "changed":
                write_bytes(
                    paths.selection,
                    json_bytes(
                        replace(
                            selected,
                            spec=replace(
                                selected.spec,
                                expected_compatibility_record_sha256="sha256:" + "b" * 64,
                            ),
                        ).payload()
                    ),
                    replace=True,
                )
            try:
                from tests.unit.release.web_shell_delivery.windows_package.owner_preflight_fixture import (
                    observe_native_command,
                )

                result = observe_native_command(
                    [
                        str(Path(command["candidate"]) / "bin/Branespace.exe"),
                        "--branespace-package-repair"
                        if command["operation"] == "native-recover"
                        else "--branespace-package-update"
                        if command["operation"] == "native-prepare"
                        else "--branespace-package-preflight",
                        command.get("transport", command["id"]),
                    ],
                    paths=paths,
                    update_id=command["id"],
                    timeout=180 if scenario == "complete" else 45,
                )
                # Only the native channel's closed stage/error facts may enter
                # diagnostics; never forward arbitrary child/private text.
                import re

                channel_diagnostics = tuple(
                    line.decode("ascii")
                    for line in result.stderr.splitlines()
                    if re.fullmatch(rb"owner-channel [a-z-]+ native=[0-9]{1,10}", line)
                )[:8]
                assert result.returncode == (0 if scenario in {"valid", "complete"} else 75), (
                    scenario,
                    result.returncode,
                    channel_diagnostics,
                )
                assert not result.stdout and not result.stderr, (
                    scenario,
                    len(result.stdout),
                    len(result.stderr),
                    channel_diagnostics,
                )
            finally:
                if scenario == "busy":
                    write_bytes(paths.state, before_state, replace=True)
                if scenario == "changed":
                    write_bytes(paths.selection, original, replace=True)
            # The ordinary child can finish before its native coordinator
            # releases the frozen public inventory. Let the fixture parent
            # observe actual coordinator exit before checking public records.
            print("native-owner-command-returned", flush=True)
            if json.loads(input()) != {"operation": "owner-scope-released", "id": command["id"]}:
                raise AssertionError("Native coordinator settlement was not confirmed")
            if scenario == "complete":
                import faulthandler

                faulthandler.dump_traceback_later(40, file=sys.stderr)
                print("fixture-completion-verification-started", file=sys.stderr, flush=True)
                from branespace.app.runtime.storage.selection import (
                    _binding_descriptor,
                    admitted_provider,
                    select_core_storage,
                )

                # This fixture seeded a synthetic prior code digest in this
                # long-lived observer; the real candidate has a fresh cache.
                admitted_provider.cache_clear()
                expected_binding = replace(
                    before_bindings[1],
                    artifact_digest=_binding_descriptor(before_bindings[1], home).artifact_digest,
                    selection_revision=before_bindings[1].selection_revision + 1,
                )
                assert read_bindings(home) == (before_bindings[0], expected_binding)
                assert select_core_storage(home).binding == expected_binding
                assert read_maintenance(home).before == before_bindings[1]
                assert read_maintenance(home).after == expected_binding
                assert hashlib.sha256(database.read_bytes()).hexdigest() != before_db
            else:
                assert hashlib.sha256(database.read_bytes()).hexdigest() == before_db
                assert read_bindings(home) == before_bindings and read_maintenance(home) is None
            if scenario == "complete":
                from branespace.app.runtime.custody.registration_update import (
                    registration_update_pending,
                    require_no_registration_update,
                )
                from branespace.app.runtime.desktop.selection import load

                replacement = replace(
                    selected,
                    spec=replace(
                        selected.spec,
                        expected_compatibility_record_sha256="sha256:"
                        + hashlib.sha256(
                            (app / "release/shell-compatibility.json").read_bytes()
                        ).hexdigest(),
                    ),
                )
                assert load(paths) == replacement and replacement != selected
                assert not registration_update_pending(paths)
                require_no_registration_update(paths)
                agent.require_definition(replacement)
            else:
                assert paths.selection.read_bytes() == original
            assert paths.state.read_bytes() == before_state
            if scenario == "complete":
                replacement_shared = SharedPackageRegistration.for_selection(paths, replacement)
                assert replacement_shared is not None
                assert replacement_shared._record("active") != before_public
                assert client._request("observe", client._registration) == (
                    1,
                    replacement_shared._record("active"),
                )
                client = replacement_shared
            elif scenario in {"stop", "retain-published", "early-stop"}:
                # A retained package reservation intentionally excludes ordinary
                # application readers, including this registration command.
                try:
                    client._request("observe", client._registration)
                except DesktopServiceError as error:
                    assert str(error) == "update_incomplete", str(error)
                else:
                    raise AssertionError("Interrupted update admitted ordinary public inspection")
            else:
                assert client._request("observe", client._registration) == (1, before_public)
            if command["operation"] in {"native-prepare", "native-recover"}:
                from branespace.app.runtime.desktop.files import locked, read_json
                from branespace.app.runtime.web_shell.installed_endpoints import (
                    _acquire_installed_runtime_lock,
                )
                from branespace.bootstrap.storage.runtime import personal_storage_maintenance
                from tests.unit.release.web_shell_delivery.windows_package.owner_preflight_fixture import (
                    require_owner_phase,
                )

                attempt = paths.directory.parent.parent / "package-updates" / command["id"]
                require_owner_phase(
                    attempt,
                    "completed"
                    if scenario == "complete"
                    else "stopping"
                    if scenario == "early-stop"
                    else "backed_up"
                    if scenario in {"stop", "retain-published"}
                    else "cancelled",
                )
                assert read_json(attempt / "intent.json")["update_id"] == command["id"]
                with (
                    locked(paths.directory / "runner.lock"),
                    _acquire_installed_runtime_lock(home) as runtime,
                    personal_storage_maintenance(home, require_existing=True),
                ):
                    from branespace.app.runtime.web_shell.processes import WebShellLaunchError

                    runtime.require_windows(home)
                    try:
                        runtime.require_windows(home.parent)
                        raise AssertionError("Foreign home borrowed runtime custody")
                    except WebShellLaunchError:
                        pass
                    try:
                        with _acquire_installed_runtime_lock(home):
                            raise AssertionError("Retained runtime custody was not exclusive")
                    except WebShellLaunchError:
                        pass
                try:
                    runtime.require_windows(home)
                    raise AssertionError("Closed Windows runtime custody was accepted")
                except WebShellLaunchError:
                    pass
                if scenario in {"stop", "complete", "retain-published", "early-stop"}:
                    intent = read_json(attempt / "intent.json")
                    marker = app.parent / ("." + app.name + ".branespace-update-pending")
                    receipt = app.parent / (app.name + ".branespace-completed." + command["id"])
                    assert (receipt if scenario == "complete" else marker).read_text() == (
                        "branespace.windows_package_reservation.v1\n"
                        + command["id"]
                        + "\n"
                        + intent["selection_sha256"]
                        + "\n"
                    )
                    if scenario in {"stop", "early-stop"}:
                        from branespace.app.runtime.custody.application import (
                            windows_update_prepublication,
                        )

                        with windows_update_prepublication(
                            app, command["id"], intent["selection_sha256"]
                        ) as checkpoint:
                            checkpoint()
                    if scenario == "complete":
                        from branespace.app.runtime.custody.application import (
                            ApplicationCustodyError,
                            windows_update_completion,
                        )
                        from branespace.app.runtime.custody.registration_update import (
                            RegistrationUpdatePlan,
                        )

                        recovered = RegistrationUpdatePlan.from_recovery(
                            intent["registrations"][0],
                            selected=load(paths),
                            replacement=replacement,
                            binding=read_bindings(home)[1],
                            update_id=command["id"],
                        )
                        assert recovered.before == selected and recovered.after == replacement
                        assert recovered.storage_before == before_bindings[1]
                        assert recovered.storage_after == read_bindings(home)[1]
                        assert not recovered.was_running

                        from tests.unit.release.web_shell_delivery.windows_registration.recovery_rehearsal import (
                            exercise_completed_repair,
                        )

                        exercise_completed_repair(paths, recovered, attempt)
                        print(
                            "native-private-completion-repair-checked", file=sys.stderr, flush=True
                        )

                        for identity, selection_digest in (
                            (str(uuid4()), intent["selection_sha256"]),
                            (command["id"], "0" * 64),
                        ):
                            try:
                                with windows_update_completion(app, identity, selection_digest):
                                    raise AssertionError("Foreign file completion was accepted")
                            except ApplicationCustodyError:
                                pass
                        replacement_shared.require_active()
                        assert not marker.exists() and not Path(str(marker) + ".files").exists()
                        assert (
                            Path(str(receipt) + ".files").read_text().endswith("complete-files\n")
                        )
                    print(
                        "native-stopped-private-update-completed-with-state-unchanged"
                        if scenario == "complete"
                        else "native-preparation-published-retained-with-private-data-unchanged"
                        if scenario == "retain-published"
                        else "native-preparation-early-stop-retained-with-private-data-unchanged"
                        if scenario == "early-stop"
                        else "native-preparation-stop-retained-with-private-data-unchanged",
                        flush=True,
                    )
                    if scenario == "stop":
                        retained_state = read_json(attempt / "state.json")
                        assert retained_state["phase"] == "backed_up"
                        # Only the disposable fixture's administrator removes
                        # the retained hold after independently recording it.
                        if json.loads(input()) != {
                            "operation": "fixture-stop-hold-removed",
                            "id": command["id"],
                        }:
                            raise AssertionError("Disposable stop teardown was not confirmed")
                        assert client._request("observe", client._registration) == (
                            1,
                            before_public,
                        )
                        assert read_json(attempt / "state.json") == retained_state
                        print("native-stop-public-registration-unchanged", flush=True)
                else:
                    print(
                        "native-preparation-"
                        + (scenario + "-" if scenario in {"disconnect", "unreserved"} else "")
                        + "cancelled-with-private-data-unchanged",
                        flush=True,
                    )
            else:
                print("native-preflight-checked", flush=True)
            continue
        scenario = command["scenario"]
        if scenario == "changed":
            changed = replace(
                selected,
                spec=replace(
                    selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64
                ),
            )
            write_bytes(paths.selection, json_bytes(changed.payload()), replace=True)
        started = time.monotonic()
        try:
            result = subprocess.run(
                [str(app / "bin/Branespace.exe"), "--branespace-package-inspect", command["id"]],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=40,
            )
            assert result.returncode == (0 if scenario == "valid" else 75), (
                scenario,
                result.returncode,
            )
            assert not result.stdout and not result.stderr
            if scenario == "oversized-output":
                assert time.monotonic() - started < 10
        finally:
            if scenario == "changed":
                write_bytes(paths.selection, original, replace=True)
        assert paths.selection.read_bytes() == original
        assert not (home / "branespace.sqlite3").exists()
        print("checked", flush=True)
finally:
    # An unconfirmed native update may still own the registration. The disposable
    # administrator fixture owns failure teardown; do not retire it here.
    if published and sys.exc_info()[0] is None:
        agent.remove()
        client.retire()
        client.remove_retired()
        windows.remove_file(paths.selection)
print("ordinary-owner-cleanup-complete", flush=True)
