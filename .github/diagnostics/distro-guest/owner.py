"""Run the measured candidate on a privately provisioned whole CentOS Stream guest."""

import hashlib
import inspect
import json
import os
import platform
import sys
import sysconfig
import tarfile
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.computer.linux_host import resolve_local_linux_computer_host_facts

actual = Path(inspect.getfile(resolve_local_linux_computer_host_facts)).resolve()
if not actual.is_relative_to(Path(sysconfig.get_path("purelib")).resolve()):
    raise ValueError("the real worker must use the installed Core")
archive = Path(sys.argv[1])
if hashlib.sha256(archive.read_bytes()).hexdigest() != "377930240c80185c83a7560b3b52f58fefccb2320c2e52c1a3b9a1ad29073d07":
    raise ValueError("candidate provider and tests differ from the authorized snapshot")
with tempfile.TemporaryDirectory(prefix="brane-linux-") as directory:
    destination = Path(directory)
    with tarfile.open(archive, "r:gz") as source:
        source.extractall(destination, filter="data")
    project = destination / "agentic_computer_resource_local"
    tests = project / "tests/linux"
    source_root = project / "plugins/provider.computer.local_linux"
    sys.path[:0] = [str(source_root), str(tests)]
    from branespace_computer_local_linux import distributions, launch, resources, runtime
    from test_runtime import Registration

    uname = os.uname()
    kernel = (uname.sysname, uname.release, uname.version, uname.machine)
    identity = runtime._observe_interpreter_identity()
    host = resolve_local_linux_computer_host_facts()
    resource = resources.resolve_local_linux_current_user_resource()
    print("GUEST_OWNER_FACTS=" + json.dumps({
        "kernel": kernel, "python": identity, "glibc": platform.libc_ver(),
        "distro": distributions._vendor_release(), "binary_sha256": distributions._packaged_executable(),
        "host_primitives": distributions._wait_primitives_available(),
        "launcher": launch._qualified_popen_launch_implementation(), "eligible": distributions.matches(identity, kernel),
        "ordinary_uid": os.getuid() != 0 and os.geteuid() != 0, "shell": resource.shell_profiles[0].executable,
        "current_host_matches_resource": (resource.platform_release, resource.platform_build, resource.architecture) ==
                               (host.platform_release, host.platform_build, host.architecture),
    }), flush=True)
    registration = Registration()
    runtime.register(registration)
    if [name for name, _ in registration.calls] != ["provider", "resolver", "contract"]:
        raise ValueError("incomplete provider registration")
    suite = unittest.defaultTestLoader.discover(str(tests))
    if suite.countTestCases() != 42:
        raise ValueError("owner inventory changed")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print("GUEST_OWNER_RESULT=" + json.dumps({
        "tests": result.testsRun, "errors": len(result.errors), "failures": len(result.failures),
        "skips": len(result.skipped), "expected_failures": len(result.expectedFailures),
        "unexpected_successes": len(result.unexpectedSuccesses),
    }), flush=True)
    if result.testsRun != 42 or not result.wasSuccessful() or result.skipped or result.expectedFailures:
        raise SystemExit(1)
