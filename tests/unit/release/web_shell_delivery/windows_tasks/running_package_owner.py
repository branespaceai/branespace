"""Ordinary-account control for one fresh Windows running-package rehearsal."""

from __future__ import annotations

import hashlib
import http.client
import json
import sys

import branespace_running_fixture as fixture

from branespace.app.runtime.custody import registration_update
from branespace.app.runtime.desktop import application, management, runner, windows
from branespace.app.runtime.desktop.files import json_bytes, read_json, write_bytes
from branespace.app.runtime.desktop.selection import ServicePaths, load
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.runtime.web_shell import control
from branespace.app.runtime.web_shell.installed_endpoints import _reserve_loopback_listener
from branespace.app.runtime.web_shell.processes import CORE_UPDATE_STOP_EXIT_CODE
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    load_installed_runtime_metadata,
    persist_installed_runtime_metadata,
)
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.maintenance import capture_settled_binding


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
    if operation == "prepare":
        result = prepare(app, home, paths)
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
        raise AssertionError("Choose prepare, verify, diagnose or explicit cleanup")
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
