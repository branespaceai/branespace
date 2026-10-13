"""Disposable native test: duplicate an exact child handle, then kill its owner."""

import ctypes as c
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory


def api():
    kernel = c.WinDLL("kernel32", use_last_error=True)
    for name, args, result in (
        ("GetCurrentProcess", [], c.c_void_p),
        (
            "DuplicateHandle",
            [
                c.c_void_p,
                c.c_void_p,
                c.c_void_p,
                c.POINTER(c.c_void_p),
                c.c_uint32,
                c.c_int32,
                c.c_uint32,
            ],
            c.c_int32,
        ),
        ("WaitForSingleObject", [c.c_void_p, c.c_uint32], c.c_uint32),
        ("CloseHandle", [c.c_void_p], c.c_int32),
    ):
        function = getattr(kernel, name)
        function.argtypes, function.restype = args, result
    return kernel


def exercise_parent_death():
    with TemporaryDirectory(prefix="branespace-parent-death-") as root:
        _exercise(Path(root))


def _exercise(root):
    kernel = api()
    current = kernel.GetCurrentProcess()
    parent = c.c_void_p()
    assert kernel.DuplicateHandle(current, current, current, c.byref(parent), 0x40, True, 0)
    worker = None
    child = None
    captured = []
    stage = None
    try:
        worker = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                str(Path(__file__).resolve()),
                str(parent.value),
                str(root),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            startupinfo=subprocess.STARTUPINFO(lpAttributeList={"handle_list": [parent.value]}),
        )
        reader = threading.Thread(
            target=lambda: captured.append(worker.stdout.readline()), daemon=True
        )
        reader.start()
        reader.join(5)
        assert not reader.is_alive(), "fixture did not publish its exact child handle"
        assert captured and captured[0], "fixture exited before its child handshake"
        result = json.loads(captured[0])
        child = result["child_handle"]
        stage = Path(result["stage"])
        assert stage.is_relative_to(root)
        assert type(child) is int and child > 0
        assert kernel.WaitForSingleObject(child, 0) == 258
        worker.kill()  # Popen retains the exact worker process handle on Windows.
        worker.wait(timeout=3)
        assert kernel.WaitForSingleObject(child, 2000) == 0, "child survived owner job closure"
    finally:
        if worker is not None:
            if worker.poll() is None:
                worker.kill()
                worker.wait(timeout=3)
            worker.stdout.close()
            worker.stderr.close()
        if child is not None:
            assert kernel.CloseHandle(child)
        assert kernel.CloseHandle(parent)
        if stage is not None:
            from tests.integration.extensions.runtime_core.test_plugin_windows_artifacts import (
                _restore_fixture_acl,
            )

            _restore_fixture_acl(stage, ("runtime.py",))


def worker(parent_handle, root):
    from branespace.app.runtime.computer.supervisor import ComputerProviderSupervisorManager
    from tests.system.computer.windows.support import WindowsSupervisorFixture

    fixture = WindowsSupervisorFixture(directory=root)
    try:
        with ComputerProviderSupervisorManager(app_home=fixture.app_home) as manager:
            proxy = fixture.launch(manager)
            receipt = proxy._custody._native.receipt
            kernel = api()
            destination = c.c_void_p()
            assert kernel.DuplicateHandle(
                kernel.GetCurrentProcess(),
                receipt.info.process,
                parent_handle,
                c.byref(destination),
                0x100000,
                False,
                0,
            )
            assert kernel.CloseHandle(parent_handle)
            print(
                json.dumps(
                    {"child_handle": destination.value, "stage": str(fixture.stage.root_path)}
                ),
                flush=True,
            )
            time.sleep(10)
    finally:
        fixture.close()


if __name__ == "__main__":
    worker(int(sys.argv[1]), sys.argv[2])
