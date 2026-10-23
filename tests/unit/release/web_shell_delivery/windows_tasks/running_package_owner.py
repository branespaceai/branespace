"""Ordinary-account control for one fresh Windows running-package rehearsal."""

from __future__ import annotations

import hashlib
import http.client
import json
import sys

import branespace_running_fixture as fixture

from branespace.app.runtime.custody import registration_update
from branespace.app.runtime.desktop import application, management, runner, windows
from branespace.app.runtime.desktop.files import json_bytes, locked, read_json, write_bytes
from branespace.app.runtime.desktop.selection import ServicePaths, load
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.runtime.web_shell import control
from branespace.app.runtime.web_shell.installed_endpoints import (
    _acquire_installed_runtime_lock,
    _reserve_loopback_listener,
)
from branespace.app.runtime.web_shell.processes import CORE_UPDATE_STOP_EXIT_CODE
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    load_installed_runtime_metadata,
    persist_installed_runtime_metadata,
)
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.runtime import personal_storage_maintenance


def observation(home, metadata):
    status = control.request_installed_runtime_control(
        home, control.WebShellControlRequest.create("status")
    )
    assert status.state == "ok" and status.shell_origin == metadata.shell_origin
    assert status.trusted_launch is None
    connection = http.client.HTTPConnection("127.0.0.1", metadata.shell_port, timeout=10)
    try:
        connection.request("GET", "/")
        response = connection.getresponse()
        assert response.status == 200
        assert response.read() == b"<!doctype html><p>asset fixture</p>"
    finally:
        connection.close()


def prepare(app, home, paths):
    if home.exists():
        raise AssertionError("Prior fixture retained; inspect it instead of preparing again")
    initialize_selected_core(home)
    with _reserve_loopback_listener() as listener:
        port = listener.getsockname()[1]
    metadata = persist_installed_runtime_metadata(
        home, InstalledRuntimeMetadata.create(shell_port=port).mark_initial_pairing_issued()
    )
    before = {
        "installation_id": metadata.installation_id,
        "origin": metadata.shell_origin,
        "storage": json.loads(capture_settled_binding(home).to_bytes()),
    }
    write_bytes(home / "logs/fixture-before.json", json_bytes(before))
    result = management.install(paths, application.app_spec(app, home))
    assert result["state"] == "running" and result["origin"] == metadata.shell_origin
    selected = load(paths)
    before["task_definition_sha256"] = hashlib.sha256(
        windows.definition(paths, selected)
    ).hexdigest()
    write_bytes(home / "logs/fixture-before.json", json_bytes(before), replace=True)
    observation(home, metadata)
    return {
        "qualified": False,
        "prepared": True,
        "home": str(home),
        "task": paths.label,
        "origin": metadata.shell_origin,
        "state": runner.read_state(paths)["state"],
    }


def interrupted(app, home, paths, update_id):
    """Observe the deliberately disconnected installer, then retain a checkpoint."""
    from branespace.app.runtime.custody.application import windows_update_recovery_reservation

    before = read_json(home / "logs/fixture-before.json")
    metadata = load_installed_runtime_metadata(home)
    assert metadata.installation_id == before["installation_id"]
    assert metadata.shell_origin == before["origin"]
    # fixture.json is shared, administrator-owned test data, not a private record.
    assert json.loads((app / "fixture.json").read_bytes())["generation"] == "new"
    selected = load(paths)
    assert (
        hashlib.sha256(windows.definition(paths, selected)).hexdigest()
        == (before["task_definition_sha256"])
    )
    task = windows.WindowsUserTask(paths)
    assert task._request("inspect", selected) == {
        "registered": True,
        "enabled": True,
        "state": 3,
        "instances": 0,
    }
    evidence = fixture.interruption_evidence(paths, metadata.installation_id, update_id)
    attempt = paths.directory.parent.parent / "package-updates" / update_id
    intent = read_json(attempt / "intent.json")
    assert intent["update_id"] == update_id
    assert read_json(attempt / "state.json")["phase"] == "backed_up"
    assert not (paths.directory / "registration-update.json").exists()
    with (
        windows_update_recovery_reservation(app, update_id, intent["selection_sha256"]),
        locked(paths.directory / "runner.lock"),
        _acquire_installed_runtime_lock(home) as runtime,
        personal_storage_maintenance(home, require_existing=True),
    ):
        runtime.require_windows(home)
        assert capture_settled_binding(home) == CoreStorageBinding(**before["storage"])
    observations = [read_json(path) for path in (home / "logs").glob("fixture-runtime-*.json")]
    assert len(observations) == 1
    old = observations[0]
    assert old["generation"] == "old" and old["state"] == "settled"
    assert old["result"] == 0 and old["child_exits"] == [CORE_UPDATE_STOP_EXIT_CODE, 0]
    write_bytes(home / "logs/fixture-interruption.json", json_bytes(evidence))
    return {
        "qualified": False,
        "interruption_verified": True,
        "update_id": update_id,
        "new_files_published": True,
        "original_storage_binding_retained": True,
        "original_task_idle": True,
        "required_backup_retained": True,
        "update_replayed": False,
    }


def verify(home, paths):
    before = read_json(home / "logs/fixture-before.json")
    metadata = load_installed_runtime_metadata(home)
    assert metadata.installation_id == before["installation_id"]
    assert metadata.shell_origin == before["origin"]
    selected = load(paths)
    assert (
        hashlib.sha256(windows.definition(paths, selected)).hexdigest()
        == before["task_definition_sha256"]
    )
    task = windows.WindowsUserTask(paths)
    task.require_definition(selected)
    state = task._request("inspect", selected)
    assert state == {"registered": True, "enabled": True, "state": 4, "instances": 1}, state
    journal = registration_update._read(paths)
    assert journal["phase"] == "completed" and journal["was_running"]
    prior_binding = CoreStorageBinding(**before["storage"])
    binding = capture_settled_binding(home)
    assert binding.identity == prior_binding.identity
    assert (
        binding.provider_id == prior_binding.provider_id
        and binding.profile == prior_binding.profile
    )
    assert binding.destination == prior_binding.destination
    assert binding.artifact_digest != prior_binding.artifact_digest
    assert binding.selection_revision == prior_binding.selection_revision + 1
    repair = {}
    checkpoint = home / "logs/fixture-interruption.json"
    if checkpoint.exists():
        assert read_json(checkpoint) == fixture.interruption_evidence(
            paths, metadata.installation_id, journal["update_id"]
        )
        attempt = paths.directory.parent.parent / "package-updates" / journal["update_id"]
        assert read_json(attempt / "state.json")["phase"] == "completed"
        repair = {"original_attempt_repaired": True, "required_backup_reused": True}
    observation(home, metadata)
    observations = [read_json(path) for path in (home / "logs").glob("fixture-runtime-*.json")]
    assert len(observations) == 2, observations
    old = next(item for item in observations if item["generation"] == "old")
    new = next(item for item in observations if item["generation"] == "new")
    assert old["pid"] != new["pid"]
    assert all(not item["console_attached"] and item["in_job"] for item in observations)
    assert (
        old["state"] == "settled"
        and old["result"] == 0
        and old["child_exits"] == [CORE_UPDATE_STOP_EXIT_CODE, 0]
    )
    assert new["state"] == "running"
    assert {child["role"] for child in new["children"]} == {"Core", "Shell"}
    management.remove(paths)
    assert not task._request("inspect", selected)["registered"]
    settled = read_json(home / "logs" / ("fixture-runtime-" + str(new["pid"]) + ".json"))
    assert (
        settled["state"] == "settled"
        and settled["result"] == 0
        and settled["child_exits"] == [0, 0]
    )
    backup = fixture.verify_schema_backup(
        home, paths, prior_binding, metadata.installation_id, journal["update_id"]
    )
    return {
        **backup,
        **repair,
        "qualified": False,
        "passed": True,
        "original_task_preserved_through_update": True,
        "origin_preserved": True,
        "storage_identity_preserved": True,
        "compatible_storage_admitted": True,
        "quiet_runtime_generations": 2,
        "cooperative_shutdown": True,
        "test_task_removed": True,
        "private_instance_retained": str(home),
    }


def main():
    app, _configuration, home, user, local = fixture.coordinates()
    paths = ServicePaths(home, user, "win32", local)
    operation = sys.argv[1] if len(sys.argv) == 2 else "invalid"
    if len(sys.argv) == 3 and sys.argv[1] == "interrupted":
        operation = "interrupted"
    if operation == "prepare":
        result = prepare(app, home, paths)
    elif operation == "interrupted":
        result = interrupted(app, home, paths, sys.argv[2])
    elif operation == "verify":
        result = verify(home, paths)
        write_bytes(home / "logs/fixture-result.json", json_bytes(result))
    elif operation == "diagnose":
        result = {
            "qualified": False,
            "read_only": True,
            "task_diagnostics": [
                read_json(path) for path in (home / "logs").glob("fixture-task-*.json")
            ],
            "update_diagnostics": [
                read_json(path) for path in (home / "logs").glob("fixture-update-*.json")
            ],
            "runtime_diagnostics": [
                read_json(path) for path in (home / "logs").glob("fixture-runtime-*.json")
            ],
            "startup_errors": [
                path.read_text() for path in (home / "logs").glob("fixture-startup-*.txt")
            ],
        }
    elif operation == "cleanup":
        management.remove(paths)
        result = {
            "qualified": False,
            "test_task_removed": True,
            "private_instance_retained": str(home),
        }
    else:
        raise AssertionError(
            "Choose prepare, interrupted UPDATE_ID, verify, diagnose or explicit cleanup"
        )
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
