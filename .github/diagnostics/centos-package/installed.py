"""Exercise the installed, signed RPM through its public CLI and two cold servers."""

import hashlib
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import time

cli = Path("/usr/bin/branespace")
root = Path("/opt/branespace")
cfg = json.loads(Path(sys.argv[1]).read_bytes())
home = Path.home() / "centos-package-release-check"
assert os.geteuid() == os.getuid() == 1000 and not home.exists()
assert not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY")
assert cli.is_file() and root.is_dir()
wheel = root / "release/core.whl"
with wheel.open("rb") as stream:
    assert hashlib.file_digest(stream, "sha256").hexdigest() == cfg["wheel_sha256"]


def run_cli(*arguments):
    done = subprocess.run(
        [str(cli), *arguments, "--home", str(home)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=100,
    )
    if done.returncode:
        raise RuntimeError(f"Installed {' '.join(arguments)} returned {done.returncode}")


def boot():
    address = "127.0.0.1"
    port = 18861
    with socket.socket() as sock:
        assert sock.connect_ex((address, port)) != 0, "Previous listener still active"
    with open(os.devnull, "wb") as silent:
        proc = subprocess.Popen(
            [str(cli), "serve", "--home", str(home), "--host", address, "--port", str(port)],
            stdin=subprocess.DEVNULL,
            stdout=silent,
            stderr=silent,
            start_new_session=True,
        )
        try:
            end = time.monotonic() + 80
            while proc.poll() is None and time.monotonic() < end:
                conn = http.client.HTTPConnection(address, port, timeout=3)
                try:
                    conn.request("GET", "/api/v1/status")
                    resp = conn.getresponse()
                    body = resp.read(1024 * 1024 + 1)
                    if resp.status == 200:
                        assert len(body) <= 1024 * 1024
                        data = json.loads(body)
                        assert data["healthy"] is True
                        names = [check["name"] for check in data["checks"]]
                        assert names and len(names) == len(set(names))
                        return sorted(names)
                except (ConnectionError, http.client.RemoteDisconnected, TimeoutError):
                    time.sleep(0.25)
                finally:
                    conn.close()
            raise RuntimeError(f"Installed Core did not become ready, exit={proc.poll()}")
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
                raise
            with socket.socket() as sock:
                assert sock.connect_ex((address, port)) != 0, "Stopped CLI left its listener active"


def facts(path):
    stat = path.stat()
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        return (stat.st_dev, stat.st_ino), db.execute(
            "SELECT id FROM events ORDER BY sequence LIMIT 1"
        ).fetchone()


run_cli("init")
run_cli("doctor")
first = boot()
db = home / "data/branespace.sqlite3"
initial = facts(db)
assert initial[1], "Fresh home has no durable event"
second = boot()
assert first == second and initial == facts(db)
producer = json.loads(Path(sys.argv[2]).read_bytes())
verification = json.loads(Path(sys.argv[3]).read_bytes())
assert verification["repository_sha256"] == producer["repository_sha256"]
assert verification["ephemeral_fingerprint"] == producer["fingerprint"]
assert verification["gpgv"] and verification["both_rpm_signatures"]
assert verification["exact_helper_required"] and verification["helper_members"] == 5
assert verification["revision"] == "1"
assert set(verification["rpm_sha256"].values()) == set(producer["packages"].values())
receipt = {
    "phase": "consumer",
    "core": cfg["core"],
    "plugins": cfg["plugins"],
    "wheel_sha256": cfg["wheel_sha256"],
    "native_distribution": "centos/10",
    "architecture": "x86_64",
    "uid": os.getuid(),
    "healthy_cold_boots": 2,
    "listeners_closed_after_both": True,
    "status_checks_per_boot": len(first),
    "sqlite_same_inode_and_initial_event": True,
    "sqlite_integrity": "ok",
    "signed_main_and_helper_installed": True,
    "native_signature_readback": verification,
    "used_personal_home": False,
}
print("CENTOS_PACKAGE_RECORD " + json.dumps(receipt, sort_keys=True), flush=True)
