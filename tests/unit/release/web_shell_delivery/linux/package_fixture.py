"""Shared application and release inputs for Linux native package tests."""

import hashlib
import json
import platform
import tempfile
from pathlib import Path

from branespace.app.runtime.web_shell.runtime_support import FEATURES
from tools.web_shell.delivery import linux_package as package
from tools.web_shell.delivery.linux_package_payload import inventory, inventory_digest


class LinuxPackageFixture:
    def setUp(self):
        self.root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="brane-package-"))
        ).resolve()
        self.root.chmod(0o700)
        self.app = self.root / "input"
        self.output = self.root / "output"
        self.write("bin/branespace", b"never execute this fixture", executable=True)
        self.write("bin/branespace-desktop", b"never execute this fixture", executable=True)
        self.write("runtime/data.txt", b"exact payload\n")
        (self.app / "runtime/alias").symlink_to("data.txt")
        host = {
            "operating_system": "linux",
            "operating_system_version": "7.0.14-test",
            "architecture": "aarch64",
            "python_implementation": "CPython",
            "python_version": "3.14.8",
        }
        lock = json.dumps(
            {
                "qualified_host": host,
                "release": {"version": "0.1.0rc1"},
                "source_pins": {"core": {"repository_id": "branespace", "commit": "a" * 40}},
            }
        ).encode()
        self.record = {
            "schema_id": "branespace.web_shell_compatibility.v2",
            "schema_version": 2,
            "core": {},
            "envelope": {
                "operating_system": {
                    "name": "linux",
                    "version": "7.0.14-test",
                    "architecture": "aarch64",
                },
                "runtime": {
                    "platform": "linux",
                    "architecture": "aarch64",
                    "implementation": "cpython",
                    "version": "3.14.8",
                },
                "browser": {"name": "firefox", "version": "153.5.0"},
                "support_profile": {
                    "architecture": "arm64",
                    "python": {"implementation": "cpython", "version": "3.14.8"},
                    "operating_system": {
                        "name": "linux",
                        "versions": {"minimum": "7.0.14", "maximum_exclusive": "7.0.15"},
                        "libc": {"family": "glibc", "minimum": "2.41"},
                    },
                    "service": {"manager": "systemd", "scope": "user-login", "minimum": 257},
                    "browser": {
                        "name": "firefox",
                        "versions": {"minimum": "153.5.0", "maximum_exclusive": "153.6"},
                        "required_features": FEATURES,
                    },
                },
            },
        }
        self.write_lock(lock)
        self.original = inventory(self.app)
        self.digest = inventory_digest(self.original)

    def write(self, relative, data, *, executable=False):
        path = self.app / relative
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(data)
        path.chmod(0o700 if executable else 0o600)

    def write_lock(self, raw):
        self.write("release/compatibility-lock.json", raw)
        self.record["core"]["compatibility_lock_sha256"] = (
            "sha256:" + hashlib.sha256(raw).hexdigest()
        )
        self.write_record()

    def write_record(self):
        raw = json.dumps(self.record).encode()
        self.write("release/shell-compatibility.json", raw)
        self.write(
            "desktop.json",
            json.dumps(
                {
                    "schema": package.APP_SCHEMA,
                    "compatibility_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                }
            ).encode(),
        )

    def select_native_architecture(self):
        machine = {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64"}[platform.machine()]
        architecture = "arm64" if machine == "aarch64" else "x86_64"
        envelope = self.record["envelope"]
        envelope["operating_system"]["architecture"] = machine
        envelope["runtime"]["architecture"] = machine
        envelope["support_profile"]["architecture"] = architecture
        lock = json.loads((self.app / "release/compatibility-lock.json").read_bytes())
        lock["qualified_host"]["architecture"] = machine
        self.write_lock(json.dumps(lock).encode())
        self.original = inventory(self.app)
        self.digest = inventory_digest(self.original)

    def update_configuration(self):
        lock_path = self.app / "release/compatibility-lock.json"
        lock = json.loads(lock_path.read_bytes())
        lock.update(schema_id="branespace.release_compatibility_lock.v1", schema_version=1)
        self.write_lock(json.dumps(lock).encode())
        return {
            "origin": "https://private.example.test",
            "channel": "staging",
            "track": "preview",
        }

    def configure_update(self, package_format="deb", *, revision=3, configuration=None):
        from tools.web_shell.delivery.linux_distribution import write_distribution

        return write_distribution(
            self.app,
            self.update_configuration() if configuration is None else configuration,
            identity=package.PackageCoordinates("branespace", "0.1.0rc1", revision),
            package_format=package_format,
        )
