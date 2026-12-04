"""Release/source fixture seam around real native package and service custody.

Only the dedicated disposable systemd package rehearsal imports these entrypoints.
No service-manager result, runtime settlement or database operation is mocked.
"""


def entry(runtime, args):
    import base64
    import json
    import os
    import sys
    from pathlib import Path
    from unittest.mock import Mock, patch

    sys.path.insert(0, "/core")
    resources = Path(runtime).parents[2]
    real_python = sys.executable
    if args[:3] != ["-I", "-B", "-m"]:
        os.execv(real_python, [real_python, *args])
    from branespace.app.runtime.custody import (
        direct_update,
        native_resume,
        registration_update,
        registrations,
    )
    from branespace.app.runtime.desktop import application, runner
    from branespace.app.runtime.desktop.selection import paths_for
    from branespace.app.runtime.web_shell import processes, supervisor
    from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
    from branespace.app.runtime.web_shell.release_custody import VerifiedWebShellRelease

    settings = json.loads(Path("/fixture/release.json").read_text())
    release = VerifiedWebShellRelease(
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        {key: base64.b64decode(value) for key, value in settings["payloads"].items()},
        settings["manifest"],
        "0.1.0rc1",
    )

    def spec(root, home):
        return WebShellLaunchSpec(
            **{key: root / "release" / name for key, name in application.RELEASE_FILES.items()},
            expected_compatibility_record_sha256="sha256:"
            + ("a" if (root / "version").read_text() == "1" else "b") * 64,
            plugin_source_roots=(root / "plugins",),
            app_home=home,
        )

    module, rest = args[3], args[4:]
    sys.executable = str(resources / "runtime/bin/python3.14")
    sys.argv = [module, *rest]
    log = Path.home() / "running-service-fixture.log"
    sys.stderr = log.open("a", buffering=1)
    spawn = processes._popen
    start, wrap = runner.start_web_shell, processes._child
    children = []

    def child(*args, **kwargs):
        result = wrap(*args, **kwargs)
        children.append(result)
        print(f"fixture-child {result.role} {result.process.pid}", file=sys.stderr, flush=True)
        return result

    def observed_start(*args, **kwargs):
        try:
            return start(*args, **kwargs)
        except BaseException:
            import traceback

            traceback.print_exc(limit=10)
            for item in children:
                print(item.role, item.process.poll(), file=sys.stderr)
                print(item.errors.private_tail().decode(errors="replace")[-8000:], file=sys.stderr)
            raise

    def from_source(command, **kwargs):
        if "--core-child" in command:
            command = [
                real_python,
                "-I",
                "-B",
                "-c",
                "import sys;sys.path.insert(0,'/core');"
                "from tests.system.package_managers.service_probe import core;"
                "core(sys.argv[1:])",
                *command[command.index("--core-child") + 1 :],
            ]
        return spawn(command, **kwargs)

    with (
        patch.object(application, "app_spec", side_effect=spec),
        patch.object(direct_update, "verify_web_shell_release", return_value=release),
        patch.object(registration_update, "verify_web_shell_release", return_value=release),
        patch.object(supervisor, "verify_web_shell_release", return_value=release),
        patch.object(runner, "start_web_shell", side_effect=observed_start),
        patch.object(processes, "_child", side_effect=child),
        patch.object(processes, "_popen", side_effect=from_source),
    ):
        if module == "branespace" and rest[:3] == ["shell", "service", "run"]:
            raise SystemExit(runner.run(paths_for(Path(rest[rest.index("--home") + 1]))))
        if module == "branespace.app.runtime.custody.direct_update":
            raise SystemExit(direct_update._package_owner_update_main())
        if module == "branespace.app.runtime.custody.registrations":
            raise SystemExit(registrations._inspection_main())
        if module == "branespace.app.runtime.custody.native_resume":
            raise SystemExit(native_resume.main())
        if module == "branespace.app.runtime.custody.updates":
            from branespace.app.runtime.custody.updates import _package_owner_retirement_main

            raise SystemExit(_package_owner_retirement_main())
        raise SystemExit("Unsupported fixture interpreter entry")


def owner(operation, resources):
    import http.client
    import json
    import os
    import socket
    import sys
    from pathlib import Path

    sys.path.insert(0, "/core")
    from branespace.app.runtime.custody import registration_update, registrations
    from branespace.app.runtime.desktop import application, management, runner
    from branespace.app.runtime.desktop.selection import DesktopSelection, load, paths_for, save
    from branespace.app.runtime.storage.selection import (
        initialize_selected_core,
        select_core_storage,
    )
    from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
    from branespace.bootstrap.home.installed_runtime import (
        InstalledRuntimeMetadata,
        load_installed_runtime_metadata,
        persist_installed_runtime_metadata,
    )

    assert os.getuid() in {10001, 10002} and os.geteuid() == os.getuid()
    home = Path.home() / "running-package-instance"
    assert resources == Path("/opt/branespace")
    paths = paths_for(home)
    retained = Path.home() / "running-data-fixture.json"
    physical = home / "objects/retained-fixture.bin"

    def ready():
        try:
            return management._wait_ready(paths, timeout=25)
        except Exception:
            print(
                json.dumps(
                    {
                        "runner": runner.read_state(paths),
                        "systemd": management.manager(paths)._state(),
                    }
                ),
                file=sys.stderr,
            )
            raise

    if operation == "prepare":
        initialize_selected_core(home)
        selected = select_core_storage(home)
        with selected.conversation_storage().session() as session, session.transaction():
            event = session.events.append(
                event_type="fixture.retained.v1",
                actor_id=None,
                source="disposable-package-rehearsal",
                payload={"message": "retain this ordinary account's data"},
            )
        retained.write_text(
            json.dumps({"event": event.id, "identity": repr(selected.binding.identity)})
        )
        physical.write_bytes(b"\x00brane-physical-file-fixture\xff")
        physical.chmod(0o600)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        metadata = persist_installed_runtime_metadata(
            home, InstalledRuntimeMetadata.create(shell_port=port).mark_initial_pairing_issued()
        )
        spec = WebShellLaunchSpec(
            **{
                key: resources / "release" / name for key, name in application.RELEASE_FILES.items()
            },
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            plugin_source_roots=(resources / "plugins",),
            app_home=home,
        )
        selection = DesktopSelection(
            spec, metadata.installation_id, resources / "runtime/bin/python3.14"
        )
        paths.prepare()
        save(paths, selection)
        runner.record(paths, "stopped", attempts=[])
        shared = registrations.SharedPackageRegistration.for_selection(paths, selection)
        shared.prepare()
        management.manager(paths).publish(selection)
        shared.activate()
        management.manager(paths).start()
        origin = ready()
    elif operation == "restart":
        manager = management.manager(paths)
        manager.stop()
        manager.start()
        origin = ready()
    elif operation == "cleanup":
        if not paths.unit.exists():
            raise SystemExit(0)
        manager = management.manager(paths)
        manager.stop()
        manager.remove()
        raise SystemExit(0)
    elif operation in {"inspect", "verify"}:
        origin = ready()
        expected = "a" if operation == "inspect" else "b"
        assert load(paths).spec.expected_compatibility_record_sha256 == "sha256:" + expected * 64
        assert not registration_update.registration_update_pending(paths)
        registrations.SharedPackageRegistration.for_selection(paths, load(paths)).require_active()
    elif operation == "removed":
        assert not resources.exists()
        assert not paths.unit.exists() and not paths.selection.exists() and not paths.state.exists()
        manager = management.manager(paths)
        manager.require_stopped_without_file()
        assert not manager._timeout_mask().parent.exists()
        manager._require_disabled()
        assert manager._state()["LoadState"] == "not-found"
        selected = select_core_storage(home)
        baseline = json.loads(retained.read_text())
        assert repr(selected.binding.identity) == baseline["identity"]
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            event = session.events.get_event(baseline["event"])
            assert event is not None and event.event_type == "fixture.retained.v1"
            assert event.payload == {"message": "retain this ordinary account's data"}
        assert physical.read_bytes() == b"\x00brane-physical-file-fixture\xff"
        print(
            json.dumps(
                {"startup_removed": True, "event_retained": True, "physical_file_retained": True}
            )
        )
        return
    else:
        raise SystemExit("unknown fixture operation")
    metadata = load_installed_runtime_metadata(home)
    manager = management.manager(paths)
    timeout_mode = manager.command(
        "show", "--property=TimeoutStopFailureMode", "--value", "--", manager.target
    )
    assert timeout_mode.returncode == 0 and timeout_mode.stdout.strip() == "terminate"
    connection = http.client.HTTPConnection("127.0.0.1", metadata.shell_port, timeout=5)
    connection.request("GET", "/api/v1/status")
    reply = connection.getresponse()
    reply.read()
    connection.close()
    assert reply.status == 200 and origin == metadata.shell_origin and manager.enabled()
    control = (home / "config/installed-runtime.sock").stat()
    children = {}
    for line in (Path.home() / "running-service-fixture.log").read_text().splitlines():
        if line.startswith("fixture-child "):
            _, role, pid = line.split()
            children[role] = int(pid)
    assert set(children) == {"Core", "Shell"}
    for pid in children.values():
        os.kill(pid, 0)
    print(
        json.dumps(
            {
                "uid": os.getuid(),
                "supervisor_pid": int(manager._state()["MainPID"]),
                "children": children,
                "origin": origin,
                "installation": metadata.installation_id,
                "control": [control.st_dev, control.st_ino],
                "http": reply.status,
                "enabled": True,
                "stop_timeout_mode": timeout_mode.stdout.strip(),
                "selected": load(paths).spec.expected_compatibility_record_sha256,
            }
        ),
        flush=True,
    )


def core(arguments):
    import sys
    import traceback
    from pathlib import Path

    sys.path.insert(0, "/core")
    from branespace.app.runtime.web_shell import core_child

    def trace(frame, event, value):
        if event == "exception" and frame.f_code.co_filename == core_child.__file__:
            with (Path.home() / "core-startup-fixture.log").open("a") as stream:
                traceback.print_exception(*value, file=stream, limit=12)
        return trace

    def select(frame, event, value):
        return trace if frame.f_code.co_filename == core_child.__file__ else None

    sys.settrace(select)
    raise SystemExit(core_child._core_child_main(arguments))


def desktop_update_window(resources):
    """Real native-launched Tk window; only its advisory/status/confirmation are supplied."""
    import json
    import subprocess
    import tkinter
    from pathlib import Path
    from unittest.mock import patch

    from branespace.app.runtime.inspection import application_updates
    from tools.web_shell.native import desktop_ui as ui

    offer = json.loads(Path("/fixture/desktop-offer.json").read_text())
    assert application_updates.clean_check_observation(offer["check"]) == offer["check"]
    native_request = ui.NativeCommands.request
    native_popen = subprocess.Popen
    terminals = []
    confirmations = []

    def request(commands, action, home, **options):
        if action == "status":
            return {"state": "running", "reason": "", "background_registered": True}
        if action == "check-updates":
            return offer["check"]
        assert action == "apply-update", action
        return native_request(commands, action, home, **options)

    def select(resources, *, expected_proposal):
        assert resources == Path("/opt/branespace")
        assert expected_proposal == offer["check"]["proposal_sha256"]
        return offer["selected"]

    def observe_launch(arguments, **options):
        process = native_popen(arguments, **options)
        if arguments[0] == "/usr/bin/xterm":
            terminals.append(process.pid)
        return process

    def confirm(window, title, text):
        confirmations.append(title)
        return True

    with (
        patch.object(ui.NativeCommands, "request", request),
        patch.object(application_updates, "select_update", select),
        patch.object(subprocess, "Popen", observe_launch),
        patch.object(ui.DesktopWindow, "confirm", confirm),
    ):
        display = tkinter.Tk(className="Branespace")
        window = ui.DesktopWindow(
            display,
            ui.NativeCommands(resources, Path.home()),
            Path.home() / "instance",
            ui.Preferences(Path.home() / ".branespace-desktop"),
        )
        display.after(250, window.buttons["check"].invoke)
        display.after(10000, display.quit)
        display.mainloop()
        assert window.closing and not window.busy, "The reviewed desktop did not close"
    assert confirmations == ["Update Branespace?"] and len(terminals) == 1
    print(json.dumps({"review_confirmed": True, "desktop_closed": True, "terminal": terminals[0]}))
