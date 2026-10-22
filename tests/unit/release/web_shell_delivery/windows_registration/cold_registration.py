"""Publish a startup task as the first PowerShell request of a fresh CI account."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.runtime.desktop import files, windows
from branespace.app.runtime.desktop.selection import ServicePaths
from branespace.bootstrap.windows.custody import private_directory
from tests.unit.release.web_shell_delivery.windows_tasks import running_package_support


def main():
    user, local = windows.user_paths()
    home = user / ("branespace-cold-registration-" + uuid4().hex)
    files.directory(home / "logs", private=True, create=True)
    app = home / "application"
    for name in ("bin", "runtime"):
        files.directory(app / name, private=True, create=True)
    # These images are only inspected and registered. No task action is started.
    image = Path(sys.executable).read_bytes()
    for name, leaf in (("bin", "BranespaceService.exe"), ("runtime", "python.exe")):
        with private_directory(app / name) as retained:
            retained.publish(leaf, image, 16 * 1024 * 1024)
    paths = ServicePaths(home, user, "win32", local)
    selected = SimpleNamespace(interpreter=app / "runtime/python.exe")
    running_package_support._task_diagnostics(home, windows)
    outcome = "incomplete"
    requests = []
    observed = set()
    try:
        # In particular, no preceding inspect call warms PowerShell discovery.
        for operation in ("publish", "inspect", "remove", "publish", "remove"):
            try:
                result = windows._task_request(paths, operation, selected)
            finally:
                for path in (home / "logs").glob("fixture-task-*.json"):
                    if path not in observed:
                        observed.add(path)
                        requests.append(json.loads(path.read_bytes()))
            expected = operation != "remove"
            assert result["registered"] is expected and result["instances"] == 0, result
            assert result["state"] in ({1, 3} if expected else {0}), result
        outcome = "passed"
    finally:
        report = {
            "qualified": False,
            "outcome": outcome,
            "task_started": False,
            "database_opened": False,
            "requests": requests,
        }
        files.write_bytes(home / "logs/result.json", files.json_bytes(report))
        print(json.dumps(report, sort_keys=True), file=sys.stderr, flush=True)
    print("cold-task-registration-complete", flush=True)


if __name__ == "__main__":
    main()
