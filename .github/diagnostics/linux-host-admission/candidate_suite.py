"""Run the fixed owner inventory using only the installed Core in the pinned Python."""

import hashlib
import inspect
import json
import os
import platform
import sys
import sysconfig
import unittest
from pathlib import Path

from branespace.app.runtime.computer.linux_host import resolve_local_linux_computer_host_facts

root = Path(sys.argv[1]).resolve()
site = Path(sysconfig.get_path("purelib")).resolve()
if not Path(inspect.getfile(resolve_local_linux_computer_host_facts)).resolve().is_relative_to(site):
    raise ValueError("Core did not resolve from the pinned Python's installed package")
project = root / "agentic_computer_resource_local"
tests = project / "tests/linux"
source = project / "plugins/provider.computer.local_linux"
sys.path[:0] = [str(source), str(tests)]
from branespace_computer_local_linux import launch, resources, runtime, ubuntu
from test_runtime import Registration

probe = Registration()
observed = runtime._observe_interpreter_identity()
uname = os.uname()
coordinates = (uname.sysname, uname.release, uname.version, uname.machine)
current = resolve_local_linux_computer_host_facts()
resource = resources.resolve_local_linux_current_user_resource()
print("CANDIDATE_ADMISSION", json.dumps({
    "kernel": coordinates,
    "python": observed,
    "glibc": platform.libc_ver(),
    "vendor_release": ubuntu._vendor_release(),
    "binary": ubuntu._packaged_executable(),
    "wait_primitives": ubuntu._wait_primitives_available(),
    "launcher_recognized": launch._qualified_popen_launch_implementation(),
    "matches_profile": ubuntu.matches(observed, coordinates),
    "fresh_binding_coordinates": (resource.platform_release, resource.platform_build, resource.architecture) ==
                                 (current.platform_release, current.platform_build, current.architecture),
    "plugin_version": json.loads((source / "plugin.json").read_text())["version"],
}), flush=True)
runtime.register(probe)
if [name for name, _ in probe.calls] != ["provider", "resolver", "contract"]:
    raise ValueError("missing native declarations")
suite = unittest.defaultTestLoader.discover(str(tests))
if suite.countTestCases() != 41:
    raise ValueError("owner inventory changed")
result = unittest.TextTestRunner(verbosity=2).run(suite)
print("CANDIDATE_NATIVE_RESULT", json.dumps({
    "tests": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
    "skips": len(result.skipped), "expected_failures": len(result.expectedFailures),
    "unexpected_successes": len(result.unexpectedSuccesses),
}), flush=True)
if result.testsRun != 41 or not result.wasSuccessful() or result.skipped or result.expectedFailures:
    raise SystemExit(1)
