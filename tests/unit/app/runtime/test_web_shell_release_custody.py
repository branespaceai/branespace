from __future__ import annotations

import base64
import copy
import csv
import dataclasses
import hashlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.web_shell.release_custody import (
    WEB_SHELL_ARCHIVE_ROOT,
    WebShellReleaseError,
    _expected_manifest_files,
    _require_installed_core_matches_wheel,
    _validate_runtime_envelope,
    _validate_shell_archive,
    capture_release_file,
    materialize_verified_web_shell,
    verify_web_shell_release,
)
from branespace.app.runtime.web_shell.runtime_support import (
    RuntimeHost,
    SupportProfileError,
    current_host,
    host_architecture,
    require_supported_host,
    validate_observations,
    validate_profile,
)
from tests.support.computer.supervision.windows_machine import windows_machine_api
from tests.support.release.compatibility_lock_fixtures import _lock_fixture as lock_fixture
from tests.unit.release.web_shell_distribution.web_shell_fixtures import (
    WebShellArtifactFixture,
    support_profile,
)
from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.artifact.desktop_release_inputs import create_desktop_release_inputs
from tools.web_shell.artifact.web_shell_artifact import build_artifact, validate_manifest_bytes
from tools.web_shell.distribution.web_shell_compatibility import (
    INTEGRATION_CONTRACT_PATH,
    create_web_shell_compatibility_record_bytes,
)


class WebShellReleaseCustodyTests(unittest.TestCase):
    def test_server_inventory_accepts_legacy_and_exact_windows_helper_only(self):
        fixture = WebShellArtifactFixture()
        self.addCleanup(fixture.close)
        fixture.add_public_legal_files()
        artifact = fixture.build_artifact(fixture.spec("inventory.tar.gz", strict_public=True))
        manifest = validate_manifest_bytes(artifact.manifest_bytes)
        helper = f"{WEB_SHELL_ARCHIVE_ROOT}/_web_shell_windows.py"
        self.assertIn(helper, _expected_manifest_files(manifest))
        manifest["server"]["files"] = [
            entry
            for entry in manifest["server"]["files"]
            if entry["path"] != "_web_shell_windows.py"
        ]
        self.assertNotIn(helper, _expected_manifest_files(manifest))
        manifest["server"]["files"][0]["path"] = "_unknown.py"
        with self.assertRaisesRegex(WebShellReleaseError, "server inventory"):
            _expected_manifest_files(manifest)

    def test_exact_public_release_verifies_and_materializes_privately(self) -> None:
        self._verify_materialization(bounded=False)

    def test_v2_release_admits_os_patch_and_commits_profile_in_artifact(self) -> None:
        self._verify_materialization(bounded=True)

    def test_v2_desktop_inputs_bind_the_installed_preparation_and_starter_inventory(self):
        self._verify_materialization(bounded=True, desktop_inputs=True)

    def _verify_materialization(self, *, bounded: bool, desktop_inputs: bool = False) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            fixture_root = root / "artifact-fixture"
            fixture_root.mkdir()
            fixture = WebShellArtifactFixture(fixture_root)
            try:
                fixture.add_public_legal_files()
                profile = support_profile() if bounded else None
                if profile is not None:
                    profile["browser"]["versions"] = {
                        "minimum": "18.6",
                        "maximum_exclusive": "19.0",
                    }
                spec = dataclasses.replace(
                    fixture.spec("web-shell.tar.gz", strict_public=True),
                    server_runtime={
                        "architecture": "arm64",
                        "implementation": "cpython",
                        "platform": "darwin",
                        "version": "3.14.5",
                    },
                    operating_systems=(
                        {"architecture": "arm64", "name": "macos", "version": "26.5.2"},
                    ),
                    support_profile=profile,
                )
                artifact = fixture.build_artifact(spec)
                manifest = validate_manifest_bytes(artifact.manifest_bytes)
                wheel = b"exact Core wheel fixture"
                lock_value = lock_fixture()
                lock_value["source_pins"]["core"]["commit"] = fixture.source_commit
                lock_value["artifacts"]["core_wheel"]["sha256"] = _digest(wheel)
                lock = canonical_json_bytes(lock_value)
                prepared_runtime = root / "prepared" / "runtime"
                if desktop_inputs:
                    prepared_runtime.mkdir(parents=True)
                    starter = canonical_json_bytes(
                        {
                            "schema": "branespace.desktop_starter_inventory.v1",
                            "plugins": {"fixture": {}},
                        }
                    )
                    dependencies = b"exact dependency lock fixture"
                    prepared = canonical_json_bytes(
                        {
                            "schema": "branespace.desktop_runtime_preparation.v1",
                            "architecture": "arm64",
                            "dependency_lock_sha256": hashlib.sha256(dependencies).hexdigest(),
                            "starter_inventory_sha256": hashlib.sha256(starter).hexdigest(),
                            "packages": {
                                "branespace": {
                                    "version": "0.1.0rc1",
                                    "sha256": hashlib.sha256(wheel).hexdigest(),
                                }
                            },
                        }
                    )
                    (prepared_runtime / "desktop-runtime.json").write_bytes(prepared)
                    (prepared_runtime.parent / "starter-plugins.json").write_bytes(starter)
                    lock = create_desktop_release_inputs(
                        core_commit=fixture.source_commit,
                        core_wheel=wheel,
                        preparation=prepared,
                        starter_inventory=starter,
                        dependency_lock=dependencies,
                        observed_host=RuntimeHost("macos", "26.5.2", "arm64", "CPython", "3.14.5"),
                    )
                browser = _browser_runtime(manifest)
                contract = INTEGRATION_CONTRACT_PATH.read_bytes()
                record = create_web_shell_compatibility_record_bytes(
                    compatibility_lock_bytes=lock,
                    shell_archive_bytes=artifact.path.read_bytes(),
                    integration_contract_bytes=contract,
                    browser_runtime_coordinates=browser,
                    dependency_npm_cache=fixture.npm_cache,
                    dependency_node_modules=fixture.node_modules,
                    _project_legal_policy=fixture.project_legal_policy,
                    support_profile=profile,
                )
                paths = _write_inputs(
                    root,
                    record=record,
                    lock=lock,
                    archive=artifact.path.read_bytes(),
                    wheel=wheel,
                    contract=contract,
                )
                with (
                    patch(
                        "branespace.app.runtime.web_shell.release_custody."
                        "_require_installed_core_matches_wheel",
                        return_value="0.1.0rc1",
                    ),
                    patch("sys.platform", "darwin"),
                    patch("sys.prefix", str(prepared_runtime) if desktop_inputs else sys.prefix),
                    patch("platform.machine", return_value="arm64"),
                    patch("platform.python_version", return_value="3.14.5"),
                    patch(
                        "platform.mac_ver",
                        return_value=("26.5.3" if bounded else "26.5.2", ("", "", ""), "arm64"),
                    ),
                ):
                    release = verify_web_shell_release(
                        **paths,
                        expected_compatibility_record_sha256=_digest(record),
                    )
                    if desktop_inputs:
                        for path in (
                            prepared_runtime / "desktop-runtime.json",
                            prepared_runtime.parent / "starter-plugins.json",
                        ):
                            captured = path.read_bytes()
                            path.write_bytes(captured + b" ")
                            with self.assertRaisesRegex(
                                WebShellReleaseError, "differs from release"
                            ):
                                verify_web_shell_release(
                                    **paths, expected_compatibility_record_sha256=_digest(record)
                                )
                            path.write_bytes(captured)
                    if bounded:
                        mutated = json.loads(record)
                        mutated["envelope"]["support_profile"]["operating_system"]["versions"][
                            "maximum_exclusive"
                        ] = "99.0"
                        changed = canonical_json_bytes(mutated)
                        paths["compatibility_record_path"].write_bytes(changed)
                        with self.assertRaisesRegex(WebShellReleaseError, "digest differs"):
                            verify_web_shell_release(
                                **paths, expected_compatibility_record_sha256=_digest(record)
                            )
                        # Even repinning only the record cannot widen the profile
                        # committed to by the immutable Shell archive.
                        with self.assertRaisesRegex(WebShellReleaseError, "profile differs"):
                            verify_web_shell_release(
                                **paths, expected_compatibility_record_sha256=_digest(changed)
                            )
                        paths["compatibility_record_path"].write_bytes(record)

                private_parent = root / "runtime"
                private_parent.mkdir(mode=0o700)
                materialized = materialize_verified_web_shell(release, parent=private_parent)
                try:
                    self.assertTrue(materialized.server_path.is_file())
                    self.assertEqual(materialized.root.stat().st_mode & 0o777, 0o500)
                    self.assertEqual(
                        materialized.server_path.read_bytes(),
                        release.archive_payloads[f"{WEB_SHELL_ARCHIVE_ROOT}/server.py"],
                    )
                finally:
                    materialized.close()
                self.assertFalse(materialized.root.exists())
            finally:
                fixture.close()

    def test_v2_os_ranges_reject_unknown_hosts_and_keep_python_exact(self):
        profile = support_profile()
        host = RuntimeHost("macos", "26.5.3", "arm64", "CPython", "3.14.5")
        require_supported_host(profile, host)
        for changes in (
            {"os_version": "26.5"},
            {"os_version": "26.10.0"},
            {"os_version": "26.5.99"},
        ):
            require_supported_host(profile, dataclasses.replace(host, **changes))
        for changes in (
            {"os_version": "26.4.99"},
            {"os_version": "27.0"},
            {"os_version": "27.1"},
            {"os_version": "26.05.3"},
            {"os_version": "26.5beta"},
            {"os_version": ""},
            {"architecture": "x86_64"},
            {"architecture": "unknown"},
            {"python_version": "3.14.6"},
            {"python_implementation": "PyPy"},
            {"operating_system": "linux"},
        ):
            with self.subTest(changes=changes), self.assertRaises(SupportProfileError):
                require_supported_host(profile, dataclasses.replace(host, **changes))

    def test_v2_linux_requires_observed_libc_kernel_and_native_manager(self):
        profile = support_profile()
        profile["operating_system"] = {
            "name": "linux",
            "versions": {"minimum": "6.1.0", "maximum_exclusive": "8.0.0"},
            "libc": {"family": "glibc", "minimum": "2.36"},
        }
        profile["service"] = {"manager": "systemd", "minimum": 252, "scope": "user-login"}
        host = RuntimeHost(
            "linux",
            "7.0.14-linuxkit",
            "aarch64",
            "CPython",
            "3.14.5",
            "glibc",
            "2.41",
            systemd_version=257,
        )
        require_supported_host(profile, host)
        require_supported_host(profile, dataclasses.replace(host, os_version="7.0.15-generic"))
        for changes in (
            {"libc_family": "musl"},
            {"libc_family": ""},
            {"libc_version": "2.35"},
            {"libc_version": ""},
            {"systemd_version": 0},
            {"systemd_version": 251},
            {"systemd_version": True},
            {"os_version": "8.0.0"},
            {"os_version": "7.1.0-rc1"},
        ):
            with self.subTest(changes=changes), self.assertRaises(SupportProfileError):
                require_supported_host(profile, dataclasses.replace(host, **changes))

    def test_v2_explicit_browser_coordinates_match_the_profile_host(self):
        profile = support_profile()
        host = {
            "python_implementation": "CPython",
            "python_version": "3.14.5",
            "architecture": "arm64",
            "operating_system": "macos",
            "operating_system_version": "26.5.2",
        }
        envelope = {
            "runtime": {
                "implementation": "cpython",
                "version": "3.14.5",
                "platform": "darwin",
                "architecture": "arm64",
            },
            "operating_system": {"name": "macos", "version": "26.5.2", "architecture": "arm64"},
            "browser": {
                "name": "safari",
                "version": "26.5.2",
                "platform": "darwin",
                "architecture": "arm64",
            },
        }
        validate_observations(profile=profile, host=host, envelope=envelope)
        for changes in ({"platform": "linux"}, {"architecture": "x86_64"}, {"architecture": None}):
            candidate = copy.deepcopy(envelope)
            candidate["browser"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(SupportProfileError):
                validate_observations(profile=profile, host=host, envelope=candidate)

    def test_v2_windows_build_bounds_do_not_treat_server_as_client(self):
        profile = support_profile()
        profile["architecture"] = "x86_64"
        profile["operating_system"] = {
            "name": "windows",
            "kind": "server",
            "versions": {"minimum": "10.0.26100", "maximum_exclusive": "10.0.26200"},
        }
        profile["service"] = {"manager": "task-scheduler", "scope": "user-login"}
        host = RuntimeHost(
            "windows", "10.0.26100.10", "AMD64", "CPython", "3.14.5", windows_kind="server"
        )
        require_supported_host(profile, host)
        for changes in (
            {"windows_kind": "client"},
            {"windows_kind": ""},
            {"os_version": "10.0.26200"},
            {"os_version": "10.0.26099"},
        ):
            with self.subTest(changes=changes), self.assertRaises(SupportProfileError):
                require_supported_host(profile, dataclasses.replace(host, **changes))

    def test_v2_closed_profile_has_no_unknown_or_defaulted_admission_fields(self):
        original = support_profile()
        variants = [None, [], {}, original | {"override": True}]
        for name in original:
            variants.append({key: value for key, value in original.items() if key != name})
        for path, value in (
            (("operating_system", "versions", "maximum_exclusive"), "26.5"),
            (("operating_system", "versions", "minimum"), True),
            (("python", "version"), "3.14"),
            (("service", "scope"), "system"),
            (("browser", "required_features"), []),
            (("browser", "versions", "maximum_exclusive"), "26.0"),
        ):
            changed = copy.deepcopy(original)
            parent = changed
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = value
            variants.append(changed)
        for candidate in variants:
            with self.subTest(candidate=candidate), self.assertRaises(SupportProfileError):
                validate_profile(candidate)

    def test_host_probe_does_not_infer_libc_or_services_from_kernel_name(self):
        module = "branespace.app.runtime.web_shell.runtime_support"
        with (
            patch("sys.platform", "linux"),
            patch("platform.release", return_value="7.0.14-linuxkit"),
            patch("platform.machine", return_value="aarch64"),
            patch(f"{module}.os.confstr", side_effect=ValueError("unavailable")),
            patch(f"{module}.subprocess.run", side_effect=FileNotFoundError),
        ):
            host = current_host()
        self.assertEqual(host.libc_family, "")
        self.assertEqual(host.libc_version, "")
        self.assertEqual(host.systemd_version, 0)
        self.assertEqual(host.os_version, "7.0.14-linuxkit")

    def test_windows_host_ignores_missing_or_misleading_environment_architecture(self):
        for ambient in ("", "ARM64", "unsupported"):
            with (
                self.subTest(ambient=ambient),
                patch("sys.platform", "win32"),
                patch("platform.machine", return_value=ambient),
                patch("sysconfig.get_platform", return_value="win-amd64"),
                patch("ctypes.WinDLL", return_value=windows_machine_api(), create=True),
            ):
                self.assertEqual(host_architecture(), "AMD64")
                self.assertEqual(current_host().architecture, "AMD64")

    def test_windows_host_does_not_admit_emulation_unknown_or_failed_os_query(self):
        for observation in (
            {"process": 0x8664, "native": 0xAA64},
            {"process": 0x14C},
            {"native": 0x14C},
            {"native": 0},
            {"success": False},
        ):
            with (
                self.subTest(observation=observation),
                patch("sys.platform", "win32"),
                patch("platform.machine", return_value="AMD64"),
                patch(
                    "ctypes.WinDLL",
                    return_value=windows_machine_api(**observation),
                    create=True,
                ),
            ):
                self.assertEqual(host_architecture(), "")

    def test_windows_host_api_unavailability_does_not_fall_back_to_environment(self):
        for error in (OSError, AttributeError):
            with (
                self.subTest(error=error),
                patch("sys.platform", "win32"),
                patch("platform.machine", return_value="AMD64"),
                patch("ctypes.WinDLL", side_effect=error, create=True),
            ):
                self.assertEqual(host_architecture(), "")

    def test_host_probe_records_windows_build_and_kind_independently(self):
        with (
            patch("sys.platform", "win32"),
            patch("platform.win32_ver", return_value=("2025Server", "10.0.26100", "", "")),
            patch(
                "sys.getwindowsversion",
                return_value=types.SimpleNamespace(product_type=3),
                create=True,
            ),
        ):
            host = current_host()
            self.assertEqual(host.os_version, "10.0.26100")
            self.assertEqual(host.windows_kind, "server")
        with (
            patch("sys.platform", "win32"),
            patch("platform.win32_ver", return_value=("", "", "", "")),
            patch("sys.getwindowsversion", side_effect=OSError, create=True),
        ):
            self.assertEqual(current_host().windows_kind, "")

    def test_v2_node_build_host_does_not_become_a_runtime_requirement(self):
        profile = support_profile()
        envelope = {
            "support_profile": profile,
            "build": {"node": {"platform": "linux", "architecture": "x64"}},
            "browser": {"name": "safari", "version": "26.5.2"},
            "runtime": {
                "implementation": "cpython",
                "version": "3.14.5",
                "platform": "darwin",
                "architecture": "arm64",
            },
            "operating_system": {"name": "macos", "version": "26.5.2", "architecture": "arm64"},
        }
        record = {
            "schema_id": "branespace.web_shell_compatibility.v2",
            "schema_version": 2,
            "envelope": envelope,
        }
        lock = {
            "qualified_host": {
                "python_implementation": "CPython",
                "python_version": "3.14.5",
                "architecture": "arm64",
                "operating_system": "macos",
                "operating_system_version": "26.5.2",
            }
        }
        with patch(
            "branespace.app.runtime.web_shell.release_custody.current_host",
            return_value=RuntimeHost("macos", "26.5.3", "arm64", "CPython", "3.14.5"),
        ):
            _validate_runtime_envelope(record=record, lock=lock)
            envelope["browser"]["version"] = "27.0"
            with self.assertRaisesRegex(WebShellReleaseError, "observations"):
                _validate_runtime_envelope(record=record, lock=lock)

    def test_legacy_runtime_admission_rejects_os_patch_changes(self) -> None:
        for name, platform_name, architecture, version, changed in (
            ("macos", "darwin", "arm64", "26.5.2", "26.5.3"),
            ("linux", "linux", "aarch64", "7.0.14-linuxkit", "7.0.15-linuxkit"),
        ):
            runtime = {
                "implementation": "cpython",
                "version": "3.14.5",
                "platform": platform_name,
                "architecture": architecture,
            }
            operating_system = {"name": name, "version": version, "architecture": architecture}
            record = {
                "envelope": {
                    "browser": {},
                    "build": {"node": {"platform": platform_name, "architecture": architecture}},
                    "runtime": runtime,
                    "operating_system": operating_system,
                }
            }
            lock = {
                "qualified_host": {
                    "python_implementation": "CPython",
                    "python_version": "3.14.5",
                    "architecture": architecture,
                    "operating_system": name,
                    "operating_system_version": version,
                }
            }
            with (
                self.subTest(platform=platform_name),
                patch("sys.platform", platform_name),
                patch("platform.system", return_value=name),
                patch("platform.machine", return_value=architecture),
                patch("platform.python_version", return_value="3.14.5"),
                patch("platform.release", return_value=version),
                patch("platform.mac_ver", return_value=(version, ("", "", ""), architecture)),
            ):
                _validate_runtime_envelope(record=record, lock=lock)
                with (
                    patch("platform.release", return_value=changed),
                    patch("platform.mac_ver", return_value=(changed, ("", "", ""), architecture)),
                    self.assertRaisesRegex(WebShellReleaseError, "host differs"),
                ):
                    _validate_runtime_envelope(record=record, lock=lock)
                for item in (
                    runtime,
                    operating_system,
                    lock["qualified_host"],
                    record["envelope"]["build"]["node"],
                ):
                    item["architecture"] = ""
                with (
                    patch(
                        "branespace.app.runtime.web_shell.release_custody.host_architecture",
                        return_value="",
                    ),
                    self.assertRaisesRegex(WebShellReleaseError, "host differs"),
                ):
                    _validate_runtime_envelope(record=record, lock=lock)

    def test_capture_rejects_relative_symlink_hardlink_and_overlap(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            source = root / "input.json"
            source.write_bytes(b"{}")
            with self.assertRaisesRegex(WebShellReleaseError, "absolute"):
                capture_release_file(Path("input.json"), role="input")
            symlink = root / "symlink.json"
            symlink.symlink_to(source)
            with self.assertRaises(WebShellReleaseError):
                capture_release_file(symlink, role="input")
            real_parent = root / "real"
            real_parent.mkdir()
            nested = real_parent / "input.json"
            nested.write_bytes(b"{}")
            parent_alias = root / "parent-alias"
            parent_alias.symlink_to(real_parent, target_is_directory=True)
            with self.assertRaisesRegex(WebShellReleaseError, "fully resolved"):
                capture_release_file(parent_alias / "input.json", role="input")
            hardlink = root / "hardlink.json"
            os.link(source, hardlink)
            with self.assertRaisesRegex(WebShellReleaseError, "bounded regular"):
                capture_release_file(source, role="input")

    def test_archive_rejects_concatenated_or_trailing_gzip_members(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = WebShellArtifactFixture(Path(temporary).resolve())
            try:
                artifact = build_artifact(fixture.spec("web-shell.tar.gz"))
                archive = artifact.path.read_bytes()
                with self.assertRaisesRegex(WebShellReleaseError, "unsafe"):
                    _validate_shell_archive(archive + archive)
                with self.assertRaisesRegex(WebShellReleaseError, "unsafe"):
                    _validate_shell_archive(archive + b"trailing")
            finally:
                fixture.close()

    def test_installed_core_package_must_match_exact_wheel_record(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            wheel, payloads = _wheel_fixture()
            for relative, contents in payloads.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(contents)
            distribution = _FakeDistribution(root=root)
            with patch(
                "branespace.app.runtime.web_shell.installed_core.importlib.metadata.distribution",
                return_value=distribution,
            ):
                with self.assertRaisesRegex(WebShellReleaseError, "does not originate"):
                    _require_installed_core_matches_wheel(
                        wheel,
                        expected_wheel_sha256=_digest(wheel),
                        distribution_name="branespace",
                    )
                with patch(
                    "branespace.app.runtime.web_shell.installed_core.__file__",
                    str(root / "branespace/app/runtime/web_shell/installed_core.py"),
                ):
                    distribution.record_available = False
                    with self.assertRaisesRegex(WebShellReleaseError, "RECORD is unavailable"):
                        _require_installed_core_matches_wheel(
                            wheel,
                            expected_wheel_sha256=_digest(wheel),
                            distribution_name="branespace",
                        )
                    distribution.record_available = True
                    version = _require_installed_core_matches_wheel(
                        wheel,
                        expected_wheel_sha256=_digest(wheel),
                        distribution_name="branespace",
                    )
                    self.assertEqual(version, "0.1.0rc1")
                    (root / "branespace" / "unexpected.py").write_text("drift = True\n")
                    with self.assertRaisesRegex(WebShellReleaseError, "inventory differs"):
                        _require_installed_core_matches_wheel(
                            wheel,
                            expected_wheel_sha256=_digest(wheel),
                            distribution_name="branespace",
                        )
                    (root / "branespace" / "unexpected.py").unlink()
                    (root / "branespace" / "alias.py").symlink_to(
                        root / "branespace" / "runtime.py"
                    )
                    with self.assertRaisesRegex(WebShellReleaseError, "inventory is unsafe"):
                        _require_installed_core_matches_wheel(
                            wheel,
                            expected_wheel_sha256=_digest(wheel),
                            distribution_name="branespace",
                        )
                    (root / "branespace" / "alias.py").unlink()
                    cache = root / "branespace" / "__pycache__"
                    cache.mkdir()
                    (cache / "runtime.cpython-314.pyc").write_bytes(b"unbound bytecode")
                    with self.assertRaisesRegex(WebShellReleaseError, "inventory is unsafe"):
                        _require_installed_core_matches_wheel(
                            wheel,
                            expected_wheel_sha256=_digest(wheel),
                            distribution_name="branespace",
                        )
                    (cache / "runtime.cpython-314.pyc").unlink()
                    cache.rmdir()

            distribution.direct_url = json.dumps(
                {"dir_info": {"editable": True}, "url": "file:///tmp/source"}
            )
            with (
                patch(
                    "branespace.app.runtime.web_shell.installed_core."
                    "importlib.metadata.distribution",
                    return_value=distribution,
                ),
                patch(
                    "branespace.app.runtime.web_shell.installed_core.__file__",
                    str(root / "branespace/app/runtime/web_shell/installed_core.py"),
                ),
                self.assertRaisesRegex(WebShellReleaseError, "editable"),
            ):
                _require_installed_core_matches_wheel(
                    wheel,
                    expected_wheel_sha256=_digest(wheel),
                    distribution_name="branespace",
                )


class _FakeDistribution:
    version = "0.1.0rc1"

    def __init__(self, *, root: Path) -> None:
        self.root = root
        self.direct_url: str | None = None
        self.record_available = True

    def read_text(self, filename: str) -> str | None:
        if filename == "direct_url.json":
            return self.direct_url
        if filename == "RECORD" and self.record_available:
            return (self.root / "branespace-0.1.0rc1.dist-info" / "RECORD").read_text(
                encoding="utf-8"
            )
        return None

    def locate_file(self, path: str) -> Path:
        return self.root / path


def _write_inputs(
    root: Path,
    *,
    record: bytes,
    lock: bytes,
    archive: bytes,
    wheel: bytes,
    contract: bytes,
) -> dict[str, Path]:
    values = {
        "compatibility_record_path": ("record.json", record),
        "compatibility_lock_path": ("lock.json", lock),
        "shell_archive_path": ("shell.tar.gz", archive),
        "core_wheel_path": ("core.whl", wheel),
        "integration_contract_path": ("integration.md", contract),
    }
    result: dict[str, Path] = {}
    for role, (name, contents) in values.items():
        path = root / name
        path.write_bytes(contents)
        result[role] = path
    return result


def _browser_runtime(manifest: dict[str, object]) -> dict[str, object]:
    browser = copy.deepcopy(manifest["support"]["browsers"][0])
    return {
        "safari_version": browser["version"],
        "safari_build": browser["build"],
        "safari_bundle_identifier": browser["bundle_identifier"],
        "safari_executable_sha256": browser["safari_executable_sha256"],
        "safaridriver_version": browser["safaridriver_version"],
        "safaridriver_binary_sha256": browser["safaridriver_binary_sha256"],
        "safaridriver_version_output_sha256": browser["safaridriver_version_output_sha256"],
        "safari_info_plist_sha256": browser["safari_info_plist_sha256"],
    }


def _wheel_fixture() -> tuple[bytes, dict[str, bytes]]:
    payloads = {
        "branespace/__init__.py": b'__version__ = "0.1.0rc1"\n',
        "branespace/app/server/__init__.py": b"",
        "branespace/app/runtime/web_shell/installed_core.py": b"exact launcher fixture\n",
        "branespace/runtime.py": b"VALUE = 1\n",
        "branespace-0.1.0rc1.dist-info/METADATA": (
            b"Metadata-Version: 2.4\nName: branespace\nVersion: 0.1.0rc1\n"
        ),
        "branespace-0.1.0rc1.dist-info/WHEEL": b"Wheel-Version: 1.0\nTag: py3-none-any\n",
    }
    record_path = "branespace-0.1.0rc1.dist-info/RECORD"
    rows = [
        (path, f"sha256={_urlsafe_digest(contents)}", str(len(contents)))
        for path, contents in sorted(payloads.items())
    ]
    rows.append((record_path, "", ""))
    record_stream = io.StringIO()
    csv.writer(record_stream, lineterminator="\n").writerows(rows)
    payloads[record_path] = record_stream.getvalue().encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_STORED) as archive:
        for path, contents in sorted(payloads.items()):
            archive.writestr(path, contents)
    return output.getvalue(), payloads


def _urlsafe_digest(contents: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=").decode()


def _digest(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


if __name__ == "__main__":
    unittest.main()
