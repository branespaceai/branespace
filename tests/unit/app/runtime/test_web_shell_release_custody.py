from __future__ import annotations

import base64
import copy
import csv
import dataclasses
import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.web_shell.release_custody import (
    WEB_SHELL_ARCHIVE_ROOT,
    WebShellReleaseError,
    _require_installed_core_matches_wheel,
    _validate_runtime_envelope,
    _validate_shell_archive,
    capture_release_file,
    materialize_verified_web_shell,
    verify_web_shell_release,
)
from tests.unit.release.four_role.four_role_lock_fixture import (
    lock_fixture,
)
from tests.unit.release.web_shell_distribution.web_shell_fixtures import WebShellArtifactFixture
from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.artifact.web_shell_artifact import build_artifact, validate_manifest_bytes
from tools.web_shell.distribution.web_shell_compatibility import (
    INTEGRATION_CONTRACT_PATH,
    create_web_shell_compatibility_record_bytes,
)


class WebShellReleaseCustodyTests(unittest.TestCase):
    def test_exact_public_release_verifies_and_materializes_privately(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            fixture_root = root / "artifact-fixture"
            fixture_root.mkdir()
            fixture = WebShellArtifactFixture(fixture_root)
            try:
                fixture.add_public_legal_files()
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
                )
                artifact = fixture.build_artifact(spec)
                manifest = validate_manifest_bytes(artifact.manifest_bytes)
                wheel = b"exact Core wheel fixture"
                lock_value = lock_fixture()
                lock_value["source_pins"]["core"]["commit"] = fixture.source_commit
                lock_value["artifacts"]["core_wheel"]["sha256"] = _digest(wheel)
                lock = canonical_json_bytes(lock_value)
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
                    patch("platform.machine", return_value="arm64"),
                    patch("platform.python_version", return_value="3.14.5"),
                    patch("platform.mac_ver", return_value=("26.5.2", ("", "", ""), "arm64")),
                ):
                    release = verify_web_shell_release(
                        **paths,
                        expected_compatibility_record_sha256=_digest(record),
                    )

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
