"""Measure the booted CentOS host and its vendor browser as a regular user."""

import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

seed = Path("/mnt/braneq")
stage = Path("/opt/brane-qa")
sys.path.insert(0, str(stage / "source"))
sys.path.insert(0, str(seed))
from branespace.app.runtime.web_shell.runtime_support import FEATURES, current_host
from tools.web_shell_browser_support.firefox import capture_firefox_runtime_coordinates
from features import check_features

assert platform.freedesktop_os_release()["ID"] == "centos"
assert platform.freedesktop_os_release()["VERSION_ID"] == "10"
assert platform.python_version() == "3.14.8" and platform.machine() == "x86_64"
assert os.geteuid() == os.getuid() != 0
driver = stage / "bin/geckodriver"
assert (
    hashlib.sha256(driver.read_bytes()).hexdigest()
    == "f831b7e61454804e8a307edd951bf8a5f373efe3f718e75454a6485a51f6e39f"
)
rpm_files = subprocess.check_output(["rpm", "-ql", "firefox"], text=True).splitlines()
binaries = []
for basename in ("firefox", "firefox-bin"):
    for path in map(Path, rpm_files):
        if (
            path.name != basename
            or not (path.parent / "application.ini").is_file()
            or path.is_symlink()
        ):
            continue
        with path.open("rb") as binary:
            if binary.read(4) == b"\x7fELF":
                binaries.append(path)
assert binaries, "CentOS's installed Firefox RPM did not contain a native browser"
binary = binaries[0]
identity = capture_firefox_runtime_coordinates(
    binary, driver, timeout_seconds=30
).manifest_identity()
host = asdict(current_host())
assert host["systemd_version"] > 0 and host["libc_family"] == "glibc"
assert host["os_version"] == platform.release() and host["python_version"] == "3.14.8"
assert identity["architecture"] == "x86_64" and host["architecture"] == "x86_64"
with tempfile.TemporaryDirectory(prefix="brane-vendor-features-") as directory:
    features = check_features(binary, Path(directory), identity["version"])
assert all(probe[name] is True for probe in features for name in FEATURES)
print(
    "CENTOS_OBSERVATION "
    + json.dumps(
        {
            "scope": "Native CentOS Stream 10 x86_64 host and vendor Firefox compatibility",
            "source": (seed / "source-commit").read_text().strip(),
            "distribution": platform.freedesktop_os_release()["PRETTY_NAME"],
            "package": subprocess.check_output(["rpm", "-q", "firefox"], text=True).strip(),
            "uid": os.getuid(),
            "host": host,
            "browser": identity,
            "features": features,
        },
        sort_keys=True,
    ),
    flush=True,
)
