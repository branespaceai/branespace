from __future__ import annotations

import base64
import csv
import hashlib
import io
import os
import stat
import tempfile
import unittest
import zipfile
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

from tools.release_dependency_install import environment as install_environment
from tools.release_dependency_install import installer as dependency_installer
from tools.release_dependency_install import workspace as install_workspace
from tools.release_foundation import python_environment, python_wheel
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import CapturedProcessResult
from tools.release_foundation.python_environment import (
    LockedWheel,
    inspect_locked_wheelhouse,
    locked_wheel_scripts,
    validate_locked_wheelhouse_current,
    validate_site_packages_inventory,
)


class PythonEnvironmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name).resolve()

    def test_accepts_exact_record_and_locked_wheel_closure(self) -> None:
        site, wheel = self._installed_demo()

        validate_site_packages_inventory(
            site,
            expected_packages={"demo": "1.0"},
            locked_wheels={"demo": wheel},
        )

    def test_accepts_normal_wheel_metadata_headers(self) -> None:
        self.assertEqual(
            python_wheel.distribution_identity_bytes(
                b"Metadata-Version: 2.4\nName: demo\nVersion: 1.0\n\n"
            ),
            ("demo", "1.0"),
        )

    def test_accepts_record_owned_nested_vendored_dist_info(self) -> None:
        site, wheel = self._installed_demo(
            extra_payloads={
                "demo/_vendor/vendored-2.0.dist-info/METADATA": b"vendored metadata\n",
                "demo/_vendor/vendored-2.0.dist-info/RECORD": b"vendored record payload\n",
            }
        )

        validate_site_packages_inventory(
            site,
            expected_packages={"demo": "1.0"},
            locked_wheels={"demo": wheel},
        )

    def test_rejects_duplicate_wheel_metadata_identity(self) -> None:
        with self.assertRaisesRegex(ReleaseValidationError, "metadata is invalid"):
            python_wheel.distribution_identity_bytes(
                b"Metadata-Version: 2.4\nName: demo\nName: alias\nVersion: 1.0\n\n"
            )

    def test_rejects_payload_and_rewritten_installed_record(self) -> None:
        site, wheel = self._installed_demo()
        payload = site / "demo" / "__init__.py"
        payload.write_bytes(b"VALUE = 'attacker'\n")
        _rewrite_installed_record(site)

        with self.assertRaisesRegex(
            ReleaseValidationError,
            "does not match the locked wheel",
        ):
            validate_site_packages_inventory(
                site,
                expected_packages={"demo": "1.0"},
                locked_wheels={"demo": wheel},
            )

    def test_rejects_casefolded_startup_customization(self) -> None:
        site, wheel = self._installed_demo(
            extra_payloads={"SiteCustomIze.py": b"raise SystemExit(91)\n"}
        )

        with self.assertRaisesRegex(ReleaseValidationError, "startup customization"):
            validate_site_packages_inventory(
                site,
                expected_packages={"demo": "1.0"},
                locked_wheels={"demo": wheel},
            )

    def test_rejects_even_passive_locked_pth_under_the_default_policy(self) -> None:
        site, wheel = self._installed_demo(
            extra_payloads={"demo.pth": b"# passive archive-owned path\n\n"}
        )

        with self.assertRaisesRegex(ReleaseValidationError, "unapproved .pth"):
            validate_site_packages_inventory(
                site,
                expected_packages={"demo": "1.0"},
                locked_wheels={"demo": wheel},
            )

    def test_rejects_an_unexpected_dependency_direct_url(self) -> None:
        site, wheel = self._installed_demo()
        direct_url = site / "demo-1.0.dist-info" / "direct_url.json"
        direct_url.write_bytes(
            b'{"archive_info":{"hashes":{"sha256":"' + wheel.sha256.encode() + b'"}},'
            b'"url":"file:///private/wheelhouse/demo.whl"}'
        )
        _rewrite_installed_record(site)

        with self.assertRaisesRegex(ReleaseValidationError, "unexpected direct URL"):
            validate_site_packages_inventory(
                site,
                expected_packages={"demo": "1.0"},
                locked_wheels={"demo": wheel},
            )

    def test_rejects_wheel_authenticated_unexpected_pyc(self) -> None:
        site, wheel = self._installed_demo(extra_payloads={"demo/rogue.pyc": b"not bytecode"})

        with self.assertRaisesRegex(ReleaseValidationError, "unexpected pyc"):
            validate_site_packages_inventory(
                site,
                expected_packages={"demo": "1.0"},
                locked_wheels={"demo": wheel},
            )

    def test_exposes_record_authenticated_direct_wheel_script(self) -> None:
        script = b"\xcf\xfa\xed\xfequalified native script"
        site, wheel = self._installed_demo(script_payloads={"demo": script})

        validate_site_packages_inventory(
            site,
            expected_packages={"demo": "1.0"},
            locked_wheels={"demo": wheel},
        )
        self.assertEqual(dict(locked_wheel_scripts(wheel)), {"demo": script})

    def test_rejects_tampered_locked_wheel_script_record(self) -> None:
        _site, wheel = self._installed_demo(script_payloads={"demo": b"locked"})
        member = "demo-1.0.data/scripts/demo"
        tampered_bytes = _replace_wheel_member(wheel.contents, member, b"attacker")
        tampered = LockedWheel(
            filename=wheel.filename,
            version=wheel.version,
            sha256=hashlib.sha256(tampered_bytes).hexdigest(),
            contents=tampered_bytes,
        )

        with self.assertRaisesRegex(ReleaseValidationError, "does not authenticate"):
            locked_wheel_scripts(tampered)

    def test_rejects_nested_or_non_executable_wheel_scripts(self) -> None:
        for script_name, mode in (
            ("nested/demo", 0o755),
            ("--demo", 0o755),
            ("demo", 0o644),
        ):
            with self.subTest(script_name=script_name, mode=oct(mode)):
                _site, wheel = self._installed_demo(
                    script_payloads={script_name: b"script"},
                    script_mode=mode,
                )
                with self.assertRaisesRegex(ReleaseValidationError, "script path"):
                    locked_wheel_scripts(wheel)

    def test_rejects_rewrite_required_or_unsupported_wheel_data(self) -> None:
        _site, script_wheel = self._installed_demo(
            script_payloads={"demo": b"#!python\nprint('demo')\n"}
        )
        with self.assertRaisesRegex(ReleaseValidationError, "script path"):
            locked_wheel_scripts(script_wheel)

        _site, header_wheel = self._installed_demo(
            extra_payloads={"demo-1.0.data/headers/demo.h": b"foreign"}
        )
        with self.assertRaisesRegex(ReleaseValidationError, "data scheme"):
            locked_wheel_scripts(header_wheel)

        _site, ambiguous_wheel = self._installed_demo(
            extra_payloads={"other-1.0.data/scripts/demo": b"foreign"}
        )
        with self.assertRaisesRegex(ReleaseValidationError, "data scheme"):
            locked_wheel_scripts(ambiguous_wheel)

    def test_rejects_persistent_late_site_file_at_final_enumeration(self) -> None:
        site, wheel = self._installed_demo()
        site_identity = _directory_identity(site)
        late_file = site / "late.py"
        real_scandir = os.scandir
        root_enumerations = 0

        def scanning(path: int | str | os.PathLike[str]):
            nonlocal root_enumerations
            trigger = False
            try:
                if _directory_identity(path) == site_identity:
                    root_enumerations += 1
                    trigger = root_enumerations == 4
            except OSError:
                pass
            return _LateEntryIterator(
                real_scandir(path),
                trigger=lambda: late_file.write_bytes(b"attacker\n") if trigger else None,
            )

        with (
            mock.patch.object(python_environment.os, "scandir", side_effect=scanning),
            self.assertRaisesRegex(ReleaseValidationError, "changed during enumeration"),
        ):
            validate_site_packages_inventory(
                site,
                expected_packages={"demo": "1.0"},
                locked_wheels={"demo": wheel},
            )
        self.assertTrue(late_file.is_file())

    def test_wheelhouse_snapshot_is_immutable_and_current(self) -> None:
        wheel_bytes = _demo_wheel_bytes()
        wheelhouse, lock_bytes = self._wheelhouse(wheel_bytes)
        snapshot = inspect_locked_wheelhouse(
            wheelhouse,
            lock_bytes,
            include_bundled_pip=False,
        )

        validate_locked_wheelhouse_current(snapshot)
        archive = wheelhouse / "demo-1.0-py3-none-any.whl"
        archive.write_bytes(wheel_bytes + b"drift")

        with self.assertRaisesRegex(ReleaseValidationError, "no longer current"):
            validate_locked_wheelhouse_current(snapshot)
        self.assertEqual(snapshot["demo"].contents, wheel_bytes)

    def test_rejects_persistent_late_wheel_at_final_enumeration(self) -> None:
        wheel_bytes = _demo_wheel_bytes()
        wheelhouse, lock_bytes = self._wheelhouse(wheel_bytes)
        wheelhouse_identity = _directory_identity(wheelhouse)
        late_wheel = wheelhouse / "late.whl"
        real_scandir = os.scandir
        enumerations = 0

        def scanning(path: int | str | os.PathLike[str]):
            nonlocal enumerations
            trigger = False
            try:
                if _directory_identity(path) == wheelhouse_identity:
                    enumerations += 1
                    trigger = enumerations == 2
            except OSError:
                pass
            return _LateEntryIterator(
                real_scandir(path),
                trigger=lambda: late_wheel.write_bytes(b"attacker") if trigger else None,
            )

        with (
            mock.patch.object(python_wheel.os, "scandir", side_effect=scanning),
            self.assertRaisesRegex(ReleaseValidationError, "changed while being read"),
        ):
            inspect_locked_wheelhouse(
                wheelhouse,
                lock_bytes,
                include_bundled_pip=False,
            )
        self.assertTrue(late_wheel.is_file())

    def _installed_demo(
        self,
        *,
        extra_payloads: dict[str, bytes] | None = None,
        script_payloads: dict[str, bytes] | None = None,
        script_mode: int = 0o755,
    ) -> tuple[Path, LockedWheel]:
        wheel_bytes = _demo_wheel_bytes(
            extra_payloads=extra_payloads,
            script_payloads=script_payloads,
            script_mode=script_mode,
        )
        site = self.root / f"site-{len(tuple(self.root.iterdir()))}"
        site.mkdir()
        with zipfile.ZipFile(io.BytesIO(wheel_bytes)) as archive:
            for member in archive.infolist():
                if (
                    member.filename == "demo-1.0.dist-info/RECORD"
                    or ".data/scripts/" in member.filename
                ):
                    continue
                destination = site.joinpath(*member.filename.split("/"))
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(member))
            record = _installed_record_bytes(archive.read("demo-1.0.dist-info/RECORD"))
        (site / "demo-1.0.dist-info" / "RECORD").write_bytes(record)
        return site, LockedWheel(
            filename="demo-1.0-py3-none-any.whl",
            version="1.0",
            sha256=hashlib.sha256(wheel_bytes).hexdigest(),
            contents=wheel_bytes,
        )

    def _wheelhouse(self, wheel_bytes: bytes) -> tuple[Path, bytes]:
        wheelhouse = self.root / "wheelhouse"
        wheelhouse.mkdir(mode=0o700)
        os.chmod(wheelhouse, 0o700)
        filename = "demo-1.0-py3-none-any.whl"
        (wheelhouse / filename).write_bytes(wheel_bytes)
        digest = hashlib.sha256(wheel_bytes).hexdigest()
        lock_bytes = (
            'lock-version = "1.0"\n\n'
            "[[packages]]\n"
            'name = "demo"\n'
            'version = "1.0"\n'
            "wheels = [\n"
            f'  {{ name = "{filename}", url = "https://example.invalid/{filename}", '
            f'hashes = {{ sha256 = "{digest}" }} }},\n'
            "]\n"
        ).encode()
        return wheelhouse, lock_bytes


class DependencyInstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name).resolve()

    def test_frozen_pip_executes_only_private_staged_core(self) -> None:
        home = self.root / "home"
        stage = home / "wheelhouse"
        stage.mkdir(parents=True)
        original_core = self.root / "artifacts" / "branespace.whl"
        original_core.parent.mkdir()
        original_core.write_bytes(b"captured core")
        pip = _locked_wheel("pip", "26.1.1", b"pip wheel")
        demo = _locked_wheel("demo", "1.0", b"demo wheel")
        core = _locked_wheel(
            "branespace",
            "0.1.0rc1",
            b"captured core",
            source_url=original_core.as_uri(),
        )
        environment = _fresh_environment(self.root / "release-venv")
        staged = install_workspace.StagedWheelhouse(
            root=stage,
            pip_wheel=stage / pip.filename,
        )
        process = mock.Mock(return_value=CapturedProcessResult(0, b"", b""))
        with (
            mock.patch.object(
                dependency_installer,
                "private_install_home",
                return_value=nullcontext(home),
            ),
            mock.patch.object(
                dependency_installer,
                "staged_wheelhouse",
                return_value=nullcontext(staged),
            ) as stage_call,
            mock.patch.object(
                dependency_installer,
                "run_captured_process_result",
                process,
            ),
            mock.patch.object(dependency_installer, "publish_canonical_launchers"),
            mock.patch.object(dependency_installer, "validate_installed_environment"),
            mock.patch.object(dependency_installer, "canonicalize_core_receipt") as receipt,
        ):
            result = dependency_installer._run_frozen_pip(
                environment,
                dependency_wheels={"pip": pip, "demo": demo},
                expected_packages={
                    "pip": "26.1.1",
                    "demo": "1.0",
                    "branespace": "0.1.0rc1",
                },
                core_archive=original_core,
                installed_wheels={"pip": pip, "demo": demo, "branespace": core},
            )

        self.assertEqual(result.returncode, 0)
        arguments = process.call_args.args[0]
        self.assertNotIn(str(original_core), arguments)
        self.assertEqual(arguments[-1], str(stage / core.filename))
        self.assertIn("pip==26.1.1", arguments)
        self.assertIn("demo==1.0", arguments)
        staged_wheels = stage_call.call_args.kwargs["wheels"]
        self.assertEqual(staged_wheels["branespace"].contents, b"captured core")
        receipt.assert_called_once_with(
            environment,
            core=core,
            staged_archive=stage / core.filename,
        )

    def test_core_receipt_is_reconstructed_and_rejects_staged_substitution(self) -> None:
        core_bytes = _core_wheel_bytes()
        artifact = self.root / "artifacts" / "branespace.whl"
        artifact.parent.mkdir()
        artifact.write_bytes(core_bytes)
        core = _locked_wheel(
            "branespace",
            "0.1.0rc1",
            core_bytes,
            source_url=artifact.as_uri(),
        )
        environment = _fresh_environment(self.root / "server-venv")
        dist_info = environment.site_packages / "branespace-0.1.0rc1.dist-info"
        dist_info.mkdir(parents=True)
        (dist_info / "INSTALLER").write_bytes(b"pip\n")
        (dist_info / "REQUESTED").write_bytes(b"")
        staged = self.root / "private-stage" / "branespace.whl"
        staged.parent.mkdir()
        staged.write_bytes(core_bytes)
        staged_receipt = install_workspace._direct_url_bytes(
            core,
            source_url=staged.as_uri(),
        )
        _dist_info, locked_rows = install_workspace._locked_core_record(core)
        staged_record = install_workspace._canonical_core_record(
            locked_rows,
            dist_info="branespace-0.1.0rc1.dist-info",
            direct_url=staged_receipt,
            launcher=install_environment.core_launcher_bytes(
                core_bytes,
                python=environment.python,
                disable_bytecode=False,
            ),
        )
        (dist_info / "direct_url.json").write_bytes(staged_receipt)
        (dist_info / "RECORD").write_bytes(staged_record)

        install_workspace.canonicalize_core_receipt(
            environment,
            core=core,
            staged_archive=staged,
        )

        receipt = (dist_info / "direct_url.json").read_text()
        self.assertIn(artifact.as_uri(), receipt)
        self.assertNotIn(staged.as_uri(), receipt)
        record = python_wheel.record_rows_bytes((dist_info / "RECORD").read_bytes())
        installed_launcher = install_environment.core_launcher_bytes(
            core_bytes, python=environment.python
        )
        final_launcher_row = (
            "../../../bin/branespace",
            *install_workspace._record_digest(installed_launcher),
        )
        self.assertIn(final_launcher_row, record)
        self.assertNotIn(final_launcher_row, python_wheel.record_rows_bytes(staged_record))
        self.assertIn(
            "branespace-0.1.0rc1.dist-info/direct_url.json",
            {path for path, _digest, _size in record},
        )
        (dist_info / "direct_url.json").write_bytes(staged_receipt)
        (dist_info / "RECORD").write_bytes(b"attacker-controlled old record\n")
        with self.assertRaisesRegex(ReleaseValidationError, "staged Core RECORD"):
            install_workspace.canonicalize_core_receipt(
                environment,
                core=core,
                staged_archive=staged,
            )
        (dist_info / "RECORD").write_bytes(staged_record)
        (dist_info / "direct_url.json").write_bytes(
            install_workspace._direct_url_bytes(
                core,
                source_url=(self.root / "substitution.whl").as_uri(),
            )
        )
        with self.assertRaisesRegex(ReleaseValidationError, "staged Core receipt"):
            install_workspace.canonicalize_core_receipt(
                environment,
                core=core,
                staged_archive=staged,
            )

        real_receipt_validation = install_workspace._validate_staged_direct_url

        def mutate_direct_url(*args: object, **kwargs: object) -> None:
            real_receipt_validation(*args, **kwargs)
            (dist_info / "direct_url.json").write_bytes(b"changed after capture")

        (dist_info / "direct_url.json").write_bytes(staged_receipt)
        (dist_info / "RECORD").write_bytes(staged_record)
        with (
            mock.patch.object(
                install_workspace,
                "_validate_staged_direct_url",
                side_effect=mutate_direct_url,
            ),
            self.assertRaisesRegex(ReleaseValidationError, "changed before publication"),
        ):
            install_workspace.canonicalize_core_receipt(
                environment,
                core=core,
                staged_archive=staged,
            )

        real_record_construction = install_workspace._canonical_core_record
        constructions = 0

        def mutate_record(*args: object, **kwargs: object) -> bytes:
            nonlocal constructions
            result = real_record_construction(*args, **kwargs)
            constructions += 1
            if constructions == 1:
                (dist_info / "RECORD").write_bytes(b"changed after capture")
            return result

        (dist_info / "direct_url.json").write_bytes(staged_receipt)
        (dist_info / "RECORD").write_bytes(staged_record)
        with (
            mock.patch.object(
                install_workspace,
                "_canonical_core_record",
                side_effect=mutate_record,
            ),
            self.assertRaisesRegex(ReleaseValidationError, "changed before publication"),
        ):
            install_workspace.canonicalize_core_receipt(
                environment,
                core=core,
                staged_archive=staged,
            )

    def test_fresh_scanner_rejects_different_second_full_snapshot(self) -> None:
        root = self.root / "venv"
        root.mkdir(mode=0o700)
        late = install_environment._Entry(
            "late.py",
            "file",
            install_environment._identity(root.stat()),
            b"late",
            (),
        )
        with (
            mock.patch.object(install_environment, "_descriptor_xattrs", return_value=()),
            mock.patch.object(
                install_environment,
                "_scan_directory",
                side_effect=((), (late,)),
            ),
            self.assertRaisesRegex(ReleaseValidationError, "between full snapshots"),
        ):
            install_environment._stable_scan(root, maximum_entries=64)

    def test_child_open_closes_descriptor_when_fstat_fails(self) -> None:
        root = self.root / "root"
        root.mkdir()
        child = root / "child"
        child.write_bytes(b"payload")
        parent = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        self.addCleanup(os.close, parent)
        before = len(os.listdir("/dev/fd"))
        with mock.patch.object(install_environment.os, "fstat", side_effect=OSError("boom")):
            for _attempt in range(8):
                with self.assertRaisesRegex(ReleaseValidationError, "unavailable"):
                    install_environment._open_child_file(
                        parent,
                        "child",
                        expected=child.stat(),
                    )
        self.assertEqual(len(os.listdir("/dev/fd")), before)

    def test_entry_authority_rejects_setid_mode(self) -> None:
        path = self.root / "payload"
        path.write_bytes(b"payload")
        values = list(path.stat())
        values[0] |= stat.S_ISUID
        with self.assertRaisesRegex(ReleaseValidationError, "mode is unsafe"):
            install_environment._validate_entry_authority(
                os.stat_result(values),
                kind="file",
            )

    def test_core_launcher_rejects_unsafe_full_python_path(self) -> None:
        with self.assertRaisesRegex(ReleaseValidationError, "path is not canonical"):
            install_environment.core_launcher_bytes(
                b"not consulted before launcher authority",
                python=Path("/private/tmp/unsafe prefix/bin/python"),
            )

    def test_core_launcher_disables_bytecode_before_importing_core(self) -> None:
        launcher = install_environment.core_launcher_bytes(
            _core_wheel_bytes(),
            python=Path("/private/tmp/release-venv/bin/python"),
        )

        self.assertIn(
            b"import sys\nsys.dont_write_bytecode = True\n"
            b"from branespace.app.cli.main import main\n",
            launcher,
        )

    def test_smoke_context_preserves_primary_failure(self) -> None:
        plan = mock.Mock(
            environment=mock.sentinel.environment,
            custody=mock.sentinel.custody,
            dependency_wheels={},
            expected_packages={},
            installed_wheels={},
            core_archive=Path("/private/tmp/core.whl"),
        )
        with (
            mock.patch.object(
                dependency_installer,
                "_prepare_server_smoke_environment",
                return_value=plan,
            ),
            mock.patch.object(
                dependency_installer,
                "_install",
                return_value=Path("/private/tmp/release-venv/bin/python"),
            ),
            mock.patch.object(
                dependency_installer,
                "_validate_server_smoke_plan_current",
                side_effect=ReleaseValidationError("final drift"),
            ),
            self.assertRaisesRegex(RuntimeError, "primary smoke failure") as caught,
            dependency_installer.qualified_server_smoke_environment(
                runtime_pin="0" * 40,
                dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
                artifact_directory=Path("/private/tmp/artifacts"),
                python=Path("/private/tmp/release-venv/bin/python"),
            ),
        ):
            raise RuntimeError("primary smoke failure")
        self.assertIn("final drift", "\n".join(caught.exception.__notes__))

    def test_web_shell_starter_uses_only_its_four_locked_wheels_above_server(self) -> None:
        lock = dependency_installer.DEV_LOCK.read_bytes()
        coordinates = dependency_installer._dependency_coordinates(lock)
        wheels = {
            name: LockedWheel(filename, version, digest, b"", origin)
            for name, (version, filename, digest, origin) in coordinates.items()
        }
        wheels["pip"] = _locked_wheel("pip", dependency_installer.QUALIFIED_PIP_VERSION, b"pip")
        wheelhouse = mock.MagicMock(root=self.root / "wheelhouse")
        wheelhouse.__getitem__.side_effect = wheels.__getitem__
        artifacts = mock.Mock(
            root=self.root / "artifacts",
            wheel=self.root / "artifacts" / "core.whl",
            wheel_bytes=b"core",
        )
        starter = {"numpy", "usearch", "numkong", "tqdm"}
        server = {*dependency_installer.SERVER_LOCKED_VERSIONS, "pip"}
        with (
            mock.patch.object(dependency_installer, "require_isolated_release_interpreter"),
            mock.patch.object(dependency_installer, "validate_release_inputs"),
            mock.patch.object(
                dependency_installer, "inspect_locked_wheelhouse", return_value=wheelhouse
            ) as inspected,
            mock.patch.object(
                dependency_installer, "inspect_core_artifacts", return_value=artifacts
            ),
            mock.patch.object(
                dependency_installer,
                "inspect_fresh_environment",
                return_value=_fresh_environment(self.root / "venv"),
            ),
        ):
            for kwargs, expected in (
                ({}, server),
                ({"include_web_shell_starter": True}, server | starter),
            ):
                with self.subTest(kwargs=kwargs):
                    plan = dependency_installer._prepare_server_smoke_environment(
                        runtime_pin="a" * 40,
                        dependency_wheelhouse=wheelhouse.root,
                        artifact_directory=artifacts.root,
                        python=self.root / "venv/bin/python",
                        **kwargs,
                    )
                    inspected.assert_called_with(wheelhouse.root, lock, include_bundled_pip=True)
                    self.assertEqual(set(plan.dependency_wheels), expected)
                    self.assertEqual(set(plan.expected_packages), expected | {"branespace"})
                    self.assertEqual(set(plan.installed_wheels), expected | {"branespace"})
                    for name in expected & starter:
                        self.assertEqual(plan.expected_packages[name], coordinates[name][0])
                        self.assertEqual(plan.installed_wheels[name].sha256, coordinates[name][2])
                        self.assertIs(plan.dependency_wheels[name], wheels[name])

    def test_external_test_plan_installs_full_dev_lock_and_exact_core(self) -> None:
        runtime_pin = "a" * 40
        lock_bytes = b"exact development lock\n"
        wheel_names = (*dependency_installer.DEV_LOCKED_VERSIONS, "pip")
        wheels = {
            name: _locked_wheel(
                name,
                (
                    dependency_installer.QUALIFIED_PIP_VERSION
                    if name == "pip"
                    else dependency_installer.DEV_LOCKED_VERSIONS[name]
                ),
                f"{name} wheel".encode(),
                source_url=f"https://example.invalid/{name}.whl",
            )
            for name in wheel_names
        }
        wheelhouse = mock.MagicMock(root=Path("/private/tmp/dev-wheelhouse"))
        wheelhouse.__getitem__.side_effect = wheels.__getitem__
        core_bytes = _core_wheel_bytes()
        artifact_root = Path("/private/tmp/core-artifacts")
        artifacts = mock.Mock(
            root=artifact_root,
            wheel=artifact_root / "branespace-0.1.0rc1-py3-none-any.whl",
            wheel_bytes=core_bytes,
        )
        environment = _fresh_environment(self.root / "external-test-venv")
        with (
            mock.patch.object(dependency_installer, "require_isolated_release_interpreter"),
            mock.patch.object(dependency_installer, "validate_release_inputs") as validate,
            mock.patch.object(
                dependency_installer,
                "_read_runtime_lock",
                return_value=lock_bytes,
            ),
            mock.patch.object(
                dependency_installer,
                "inspect_locked_wheelhouse",
                return_value=wheelhouse,
            ) as inspect_wheelhouse,
            mock.patch.object(
                dependency_installer,
                "inspect_core_artifacts",
                return_value=artifacts,
            ) as inspect_artifacts,
            mock.patch.object(
                dependency_installer,
                "inspect_fresh_environment",
                return_value=environment,
            ),
            mock.patch.object(dependency_installer, "_require_separate_paths"),
        ):
            plan = dependency_installer._prepare_external_test_environment(
                runtime_pin=runtime_pin,
                dependency_wheelhouse=wheelhouse.root,
                artifact_directory=artifact_root,
                python=environment.python,
            )

        validate.assert_called_once_with(runtime_pin=runtime_pin)
        inspect_wheelhouse.assert_called_once_with(
            wheelhouse.root,
            lock_bytes,
            include_bundled_pip=True,
        )
        inspect_artifacts.assert_called_once_with(
            artifact_root,
            runtime_pin=runtime_pin,
            compatibility_lock=None,
        )
        self.assertEqual(set(plan.dependency_wheels), set(wheel_names))
        self.assertEqual(
            plan.expected_packages,
            {
                **dependency_installer.DEV_LOCKED_VERSIONS,
                "pip": dependency_installer.QUALIFIED_PIP_VERSION,
                "branespace": dependency_installer.CORE_VERSION,
            },
        )
        self.assertEqual(set(plan.installed_wheels), {*wheel_names, "branespace"})
        self.assertTrue(all(plan.installed_wheels[name].source_url is None for name in wheel_names))
        installed_core = plan.installed_wheels["branespace"]
        self.assertEqual(installed_core.contents, core_bytes)
        self.assertEqual(installed_core.source_url, artifacts.wheel.as_uri())
        self.assertIs(plan.custody.artifacts, artifacts)
        self.assertIsNone(plan.custody.server_lock_bytes)

    def test_external_test_context_preserves_primary_and_reports_final_drift(self) -> None:
        plan = mock.Mock(
            environment=mock.sentinel.environment,
            custody=mock.sentinel.custody,
            dependency_wheels={},
            expected_packages={},
            installed_wheels={},
            core_archive=Path("/private/tmp/core.whl"),
        )
        with (
            mock.patch.object(
                dependency_installer,
                "_prepare_external_test_environment",
                return_value=plan,
            ),
            mock.patch.object(
                dependency_installer,
                "_install",
                return_value=Path("/private/tmp/release-venv/bin/python"),
            ),
            mock.patch.object(
                dependency_installer,
                "_validate_external_test_plan_current",
                side_effect=ReleaseValidationError("final artifact drift"),
            ),
            self.assertRaisesRegex(RuntimeError, "primary external test failure") as caught,
            dependency_installer.qualified_external_test_environment(
                runtime_pin="0" * 40,
                dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
                artifact_directory=Path("/private/tmp/artifacts"),
                python=Path("/private/tmp/release-venv/bin/python"),
            ),
        ):
            raise RuntimeError("primary external test failure")
        self.assertIn("final artifact drift", "\n".join(caught.exception.__notes__))


class _LateEntryIterator:
    def __init__(
        self,
        wrapped: os.ScandirIterator[str],
        *,
        trigger: Callable[[], object | None],
    ) -> None:
        self._wrapped = wrapped
        self._trigger = trigger
        self._triggered = False

    def __enter__(self) -> _LateEntryIterator:
        self._wrapped.__enter__()
        return self

    def __exit__(self, *args: object) -> None:
        self._wrapped.__exit__(*args)

    def __iter__(self) -> Iterator[os.DirEntry[str]]:
        return self

    def __next__(self) -> os.DirEntry[str]:
        try:
            return next(self._wrapped)
        except StopIteration:
            if not self._triggered:
                self._triggered = True
                self._trigger()
            raise


def _demo_wheel_bytes(
    *,
    extra_payloads: dict[str, bytes] | None = None,
    script_payloads: dict[str, bytes] | None = None,
    script_mode: int = 0o755,
) -> bytes:
    payloads = {
        "demo/__init__.py": b"VALUE = 'locked'\n",
        "demo-1.0.dist-info/METADATA": (b"Metadata-Version: 2.4\nName: demo\nVersion: 1.0\n"),
        "demo-1.0.dist-info/WHEEL": (
            b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        ),
        **(extra_payloads or {}),
        **{
            f"demo-1.0.data/scripts/{name}": contents
            for name, contents in (script_payloads or {}).items()
        },
    }
    record_path = "demo-1.0.dist-info/RECORD"
    payloads[record_path] = _record_bytes(payloads, record_path=record_path)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, contents in sorted(payloads.items()):
            if name.startswith("demo-1.0.data/scripts/"):
                member = zipfile.ZipInfo(name)
                member.create_system = 3
                member.external_attr = (stat.S_IFREG | script_mode) << 16
                archive.writestr(member, contents)
            else:
                archive.writestr(name, contents)
    return stream.getvalue()


def _core_wheel_bytes() -> bytes:
    payloads = {
        "branespace/__init__.py": b'__version__ = "0.1.0rc1"\n',
        "branespace-0.1.0rc1.dist-info/METADATA": (
            b"Metadata-Version: 2.4\nName: branespace\nVersion: 0.1.0rc1\n"
        ),
        "branespace-0.1.0rc1.dist-info/WHEEL": (
            b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        ),
        "branespace-0.1.0rc1.dist-info/entry_points.txt": (
            b"[console_scripts]\nbranespace = branespace.app.cli.main:main\n"
        ),
    }
    record_path = "branespace-0.1.0rc1.dist-info/RECORD"
    payloads[record_path] = _record_bytes(payloads, record_path=record_path)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, contents in sorted(payloads.items()):
            archive.writestr(name, contents)
    return stream.getvalue()


def _locked_wheel(
    name: str,
    version: str,
    contents: bytes,
    *,
    source_url: str | None = None,
) -> LockedWheel:
    return LockedWheel(
        filename=f"{name}-{version}-py3-none-any.whl",
        version=version,
        sha256=hashlib.sha256(contents).hexdigest(),
        contents=contents,
        source_url=source_url,
    )


def _fresh_environment(prefix: Path) -> install_environment.FreshEnvironment:
    site_packages = prefix / "lib" / "python3.14" / "site-packages"
    site_packages.mkdir(parents=True)
    python = prefix / "bin" / "python"
    python.parent.mkdir()
    python.write_bytes(b"qualified launcher placeholder")
    status = prefix.stat()
    return install_environment.FreshEnvironment(
        python=python,
        prefix=prefix,
        site_packages=site_packages,
        base_executable=Path("/Library/Frameworks/Python.framework/Versions/3.14/bin/python3.14"),
        prefix_identity=install_environment._identity(status),
        prefix_xattrs=(),
        entries=(),
    )


def _replace_wheel_member(wheel_bytes: bytes, name: str, replacement: bytes) -> bytes:
    stream = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(wheel_bytes)) as source,
        zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as destination,
    ):
        for member in source.infolist():
            contents = replacement if member.filename == name else source.read(member)
            destination.writestr(member, contents)
    return stream.getvalue()


def _record_bytes(payloads: dict[str, bytes], *, record_path: str) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    for name, contents in sorted(payloads.items()):
        digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
        writer.writerow((name, f"sha256={digest.decode()}", str(len(contents))))
    writer.writerow((record_path, "", ""))
    return stream.getvalue().encode()


def _installed_record_bytes(record: bytes) -> bytes:
    source = csv.reader(io.StringIO(record.decode(), newline=""))
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    for path, digest, size in source:
        prefix = "demo-1.0.data/scripts/"
        installed = f"../../../bin/{path.removeprefix(prefix)}" if path.startswith(prefix) else path
        writer.writerow((installed, digest, size))
    return stream.getvalue().encode()


def _rewrite_installed_record(site: Path) -> None:
    record_path = "demo-1.0.dist-info/RECORD"
    payloads = {
        path.relative_to(site).as_posix(): path.read_bytes()
        for path in site.rglob("*")
        if path.is_file() and path.relative_to(site).as_posix() != record_path
    }
    (site / record_path).write_bytes(_record_bytes(payloads, record_path=record_path))


def _directory_identity(path: int | str | os.PathLike[str]) -> tuple[int, int]:
    status = os.fstat(path) if type(path) is int else os.stat(path, follow_symlinks=False)
    return status.st_dev, status.st_ino


if __name__ == "__main__":
    unittest.main()
