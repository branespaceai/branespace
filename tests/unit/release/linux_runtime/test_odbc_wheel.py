import hashlib
import io
import json
import stat
import tarfile
import tempfile
import unittest
import zipfile
from dataclasses import replace
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.foundation.test_python_environment import _record_bytes
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import CapturedProcessResult
from tools.release_foundation.python_wheel import LockedWheel, locked_wheel_scripts
from tools.web_shell.linux import odbc_wheel


def elf_bytes(*, machine=183, suffix=b"original"):
    return (
        b"\x7fELF\x02\x01\x01"
        + b"\0" * 9
        + b"\x03\0"
        + machine.to_bytes(2, "little")
        + b"\0" * 44
        + suffix
    )


class LinuxODBCWheelTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(odbc_wheel.platform, "system", return_value="Linux"))
        self.enterContext(patch.object(odbc_wheel.platform, "machine", return_value="aarch64"))
        self.enterContext(
            patch.object(odbc_wheel.platform, "libc_ver", return_value=("glibc", "2.28"))
        )
        self.source = self.root / "unixodbc.tar.gz"
        self.notices = {
            name: (name + " exact notice\n").encode()
            for name in ("COPYING", "AUTHORS", "README", "libltdl/COPYING.LIB", "libltdl/README")
        }
        with tarfile.open(self.source, "w:gz") as archive:
            for name, contents in {
                "configure": b"do not execute this fixture",
                **self.notices,
            }.items():
                member = tarfile.TarInfo("unixODBC-2.3.14/" + name)
                member.mode = 0o755 if name == "configure" else 0o644
                member.size = len(contents)
                archive.addfile(member, io.BytesIO(contents))
        self.enterContext(
            patch.object(odbc_wheel, "UNIXODBC_SHA256", self.digest(self.source.read_bytes()))
        )
        info = odbc_wheel.DIST_INFO
        payloads = {
            odbc_wheel.EXTENSION: elf_bytes(),
            info + "/METADATA": (
                b"Metadata-Version: 2.4\nName: pyodbc\nVersion: 5.3.0\nLicense: MIT\n"
                b"License-File: LICENSE.txt\n\nDescription.\n"
            ),
            info
            + "/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: cp314-cp314-manylinux_2_17_aarch64\n",
            info + "/licenses/LICENSE.txt": b"Exact upstream MIT notice\n",
        }
        record = info + "/RECORD"
        payloads[record] = _record_bytes(payloads, record_path=record)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            for name, contents in payloads.items():
                archive.writestr(name, contents)
        contents = output.getvalue()
        self.wheel = LockedWheel(
            odbc_wheel.WHEEL_FILENAME,
            "5.3.0",
            self.digest(contents),
            contents,
            "https://example.invalid/upstream.whl",
        )
        self.enterContext(patch.object(odbc_wheel, "WHEEL_SHA256", self.wheel.sha256))
        self.manager = {
            "needed": set(odbc_wheel._MANAGER_NEEDED),
            "versions": {"GLIBC_2.17"},
            "search_paths": [],
            "sonames": ["libodbc.so.2"],
        }
        self.consumer = {
            "needed": set(odbc_wheel._EXTENSION_NEEDED),
            "versions": set(odbc_wheel._EXTENSION_VERSIONS),
            "search_paths": [],
            "sonames": [],
        }
        self.manager_machine = 183
        self.bad_relocation = False
        self.linked_output = False
        self.commands = []
        self.architecture = "aarch64"

    @staticmethod
    def digest(contents):
        return hashlib.sha256(contents).hexdigest()

    def native(self, command, *, workspace, **kwargs):
        self.commands.append(command)
        if command[0].endswith("readelf") and command[1] != "--version":
            path = Path(command[-1])
            facts = self.manager if path.name == "libodbc.so.2.0.0" else self.consumer
            paths = facts["search_paths"]
            if path.read_bytes().endswith(b"relocated"):
                paths = ["/unexpected" if self.bad_relocation else odbc_wheel.RPATH]
            if command[1] == "--dynamic":
                lines = [f"(NEEDED) Shared library: [{value}]" for value in sorted(facts["needed"])]
                lines += [f"(RUNPATH) Library runpath: [{value}]" for value in paths]
                lines += [f"(SONAME) Library soname: [{value}]" for value in facts["sonames"]]
                return ("\n".join(lines) + "\n").encode()
            return (
                "Version definition section:\nName: GLIBC_99.0\nVersion needs section '.gnu.version_r':\n"
                + "\n".join("Name: " + name for name in sorted(facts["versions"]))
                + "\n"
            ).encode()
        if command[1:] == ["--version"]:
            return (command[0] + " recorded version\n").encode()
        if command[0].endswith("configure"):
            return b"configured\n"
        if command[0] == "/usr/bin/make":
            built = workspace / "DriverManager/.libs/libodbc.so.2.0.0"
            built.parent.mkdir(parents=True)
            if self.linked_output:
                outside = self.root / "outside-manager"
                outside.write_bytes(elf_bytes())
                built.symlink_to(outside)
            else:
                built.write_bytes(elf_bytes(machine=self.manager_machine, suffix=b"manager"))
            return b"built\n"
        if command[:2] == ["/usr/bin/patchelf", "--set-rpath"]:
            path = Path(command[-1])
            path.write_bytes(path.read_bytes() + b"relocated")
            return b""
        self.fail(f"unexpected native command: {command}")

    def prepare(self, name="work"):
        workspace = self.root / name
        workspace.mkdir(mode=0o700)
        with patch.object(odbc_wheel.native, "run", side_effect=self.native):
            return odbc_wheel.prepare_pyodbc(
                self.wheel,
                unixodbc_source=self.source,
                workspace=workspace,
                architecture=self.architecture,
            )

    def select_x86_64(self, *, consumer_machine=62):
        target = odbc_wheel.input_for_architecture("x86_64")
        self.architecture = "x86_64"
        self.enterContext(patch.object(odbc_wheel.platform, "machine", return_value="x86_64"))
        self.manager_machine = 62
        self.manager["versions"] = target.manager_versions
        self.consumer["versions"] = target.consumer_versions
        with zipfile.ZipFile(io.BytesIO(self.wheel.contents)) as archive:
            payloads = {name: archive.read(name) for name in archive.namelist()}
        del payloads[odbc_wheel.EXTENSION]
        payloads[target.extension] = elf_bytes(machine=consumer_machine)
        wheel_metadata = odbc_wheel.DIST_INFO + "/WHEEL"
        payloads[wheel_metadata] = payloads[wheel_metadata].replace(b"aarch64", b"x86_64")
        record = odbc_wheel.DIST_INFO + "/RECORD"
        del payloads[record]
        payloads[record] = _record_bytes(payloads, record_path=record)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            for name, contents in payloads.items():
                archive.writestr(name, contents)
        contents = output.getvalue()
        self.wheel = LockedWheel(target.filename, "5.3.0", self.digest(contents), contents)
        self.enterContext(patch.object(odbc_wheel, "X86_64_WHEEL_SHA256", self.wheel.sha256))

    def test_explicit_x86_64_derivative_retains_record_native_abi_sources_and_notices(self):
        self.select_x86_64()
        derived, report = self.prepare()
        target = odbc_wheel.input_for_architecture("x86_64")
        self.assertEqual(locked_wheel_scripts(derived), {})
        self.assertEqual(derived.filename, target.filename)
        self.assertEqual(report["unixodbc"]["architecture"], "x86_64")
        self.assertEqual(
            report["unixodbc"]["consumer_before"]["versions"], sorted(target.consumer_versions)
        )
        self.assertEqual(
            report["unixodbc"]["manager_elf"]["versions"], sorted(target.manager_versions)
        )
        self.assertEqual(report["unixodbc"]["consumer_after"]["search_paths"], [odbc_wheel.RPATH])
        options = report["unixodbc"]["build"]["configure_options"]
        self.assertIn("CFLAGS=-O2 -march=x86-64 -mtune=generic", options)
        self.assertFalse(any("armv8" in option or "march=native" in option for option in options))
        self.assertFalse(report["publication_eligible"])
        with zipfile.ZipFile(io.BytesIO(derived.contents)) as archive:
            self.assertEqual(archive.read(target.extension)[18:20], (62).to_bytes(2, "little"))
            self.assertEqual(
                archive.read(odbc_wheel.LIBRARY), elf_bytes(machine=62, suffix=b"manager")
            )
            self.assertEqual(
                archive.read(odbc_wheel.DIST_INFO + "/native/unixODBC-2.3.14.tar.gz"),
                self.source.read_bytes(),
            )
            for name, notice in self.notices.items():
                self.assertEqual(
                    archive.read(odbc_wheel.DIST_INFO + "/licenses/vendor/unixodbc/" + name), notice
                )

    def test_target_is_explicit_and_never_selected_by_wheel_or_host(self):
        self.select_x86_64()
        self.architecture = "aarch64"
        with self.assertRaisesRegex(ReleaseValidationError, "glibc/aarch64"):
            self.prepare()
        self.assertEqual(self.commands, [])

    def test_unreviewed_x86_64_wheel_name_or_digest_cannot_use_arm_input_policy(self):
        self.select_x86_64()
        original = self.wheel
        for name, changed in (
            ("name", replace(original, filename=odbc_wheel.WHEEL_FILENAME)),
            ("digest", replace(original, sha256=odbc_wheel.WHEEL_SHA256)),
        ):
            self.wheel = changed
            with (
                self.subTest(case=name),
                self.assertRaisesRegex(ReleaseValidationError, "glibc/x86_64"),
            ):
                self.prepare(name)
        self.assertEqual(self.commands, [])

    def test_x86_64_input_elf_cannot_disagree_with_its_selected_wheel_tag(self):
        self.select_x86_64(consumer_machine=183)
        with self.assertRaisesRegex(ReleaseValidationError, "selected ELF64 architecture"):
            self.prepare()
        self.assertEqual(self.commands, [])

    def test_x86_64_build_rejects_an_arm_manager(self):
        self.select_x86_64()
        self.manager_machine = 183
        with self.assertRaisesRegex(ReleaseValidationError, "selected ELF64 architecture"):
            self.prepare()
        self.assertFalse(any("--set-rpath" in command for command in self.commands))

    def test_x86_64_abi_and_search_path_rejections_are_retained(self):
        self.select_x86_64()
        for name, facts, field, value in (
            ("manager-glibc", self.manager, "versions", self.manager["versions"] | {"GLIBC_2.28"}),
            ("consumer-glibc", self.consumer, "versions", {"GLIBC_PRIVATE"}),
            ("manager-path", self.manager, "search_paths", ["/host/private"]),
            ("consumer-path", self.consumer, "search_paths", ["/host/private"]),
        ):
            old = facts[field]
            facts[field] = value
            try:
                with self.subTest(case=name), self.assertRaises(ReleaseValidationError):
                    self.prepare(name)
            finally:
                facts[field] = old
        self.assertFalse(any("--set-rpath" in command for command in self.commands))

    def test_unknown_architecture_fails_before_any_workspace_or_native_work(self):
        self.architecture = "riscv64"
        with self.assertRaisesRegex(ReleaseValidationError, "architecture is not supported"):
            self.prepare()
        self.assertEqual(self.commands, [])
        self.assertEqual(list((self.root / "work").iterdir()), [])

    def test_derivative_is_record_valid_and_preserves_sources_notices_and_upstream_identity(self):
        original = self.wheel.contents
        derived, report = self.prepare()
        self.assertNotEqual(derived.sha256, self.wheel.sha256)
        self.assertEqual(derived.sha256, self.digest(derived.contents))
        self.assertIsNone(derived.source_url)
        self.assertEqual(self.wheel.contents, original)
        self.assertEqual(locked_wheel_scripts(derived), {})
        self.assertFalse(report["release_qualified"])
        self.assertFalse(report["publication_eligible"])
        self.assertFalse(report["unixodbc"]["license_policy_approved"])
        self.assertEqual(report["unixodbc"]["manager_elf"]["versions"], ["GLIBC_2.17"])
        self.assertEqual(report["unixodbc"]["consumer_after"]["search_paths"], [odbc_wheel.RPATH])
        self.assertIn("CFLAGS=-O2 -march=armv8-a", report["unixodbc"]["build"]["configure_options"])
        with zipfile.ZipFile(io.BytesIO(derived.contents)) as archive:
            self.assertTrue(archive.read(odbc_wheel.EXTENSION).endswith(b"relocated"))
            self.assertEqual(archive.read(odbc_wheel.LIBRARY), elf_bytes(suffix=b"manager"))
            for name, text in self.notices.items():
                self.assertEqual(
                    archive.read(odbc_wheel.DIST_INFO + "/licenses/vendor/unixodbc/" + name), text
                )
            self.assertEqual(
                archive.read(odbc_wheel.DIST_INFO + "/native/unixODBC-2.3.14.tar.gz"),
                self.source.read_bytes(),
            )
            metadata = BytesParser(policy=policy.default).parsebytes(
                archive.read(odbc_wheel.DIST_INFO + "/METADATA")
            )
            self.assertEqual(
                metadata["License-Expression"], "MIT AND LGPL-2.1-or-later AND GPL-2.0-or-later"
            )
            self.assertIn("vendor/unixodbc/libltdl/COPYING.LIB", metadata.get_all("License-File"))

    def test_changed_wheel_bytes_are_rejected_before_native_execution(self):
        self.wheel = replace(self.wheel, contents=self.wheel.contents + b"tampered")
        with self.assertRaises(ReleaseValidationError):
            self.prepare()
        self.assertEqual(self.commands, [])

    def test_changed_source_is_rejected_before_native_execution(self):
        with self.source.open("ab") as stream:
            stream.write(b"tampered")
        with self.assertRaisesRegex(ReleaseValidationError, "exact upstream pin"):
            self.prepare()
        self.assertEqual(self.commands, [])

    def test_unreviewed_platform_and_wheel_identity_are_rejected(self):
        for name, field, value in (
            ("cpu", "machine", "x86_64"),
            ("os", "system", "Darwin"),
            ("libc", "libc_ver", ("musl", "1.2")),
        ):
            with (
                self.subTest(name=name),
                patch.object(odbc_wheel.platform, field, return_value=value),
                self.assertRaises(ReleaseValidationError),
            ):
                self.prepare(name)
        self.wheel = replace(self.wheel, filename="pyodbc-5.3.0-cp314-cp314-linux_aarch64.whl")
        with self.assertRaises(ReleaseValidationError):
            self.prepare("wrong-name")
        self.assertEqual(self.commands, [])

    def test_public_workspace_is_rejected_before_extraction_or_native_execution(self):
        workspace = self.root / "public"
        workspace.mkdir(mode=0o755)
        with (
            patch.object(odbc_wheel.native, "run") as run,
            self.assertRaises(ReleaseValidationError),
        ):
            odbc_wheel.prepare_pyodbc(self.wheel, unixodbc_source=self.source, workspace=workspace)
        run.assert_not_called()
        self.assertEqual(list(workspace.iterdir()), [])

    def test_unexpected_consumer_loads_are_rejected_before_building(self):
        for name, field, value in (
            ("load", "needed", {"libodbc.so.2", "/tmp/injected.so"}),
            ("path", "search_paths", ["/build/library"]),
            ("version", "versions", {"GLIBC_PRIVATE"}),
        ):
            original = self.consumer[field]
            self.consumer[field] = value
            with (
                self.subTest(case=name),
                self.assertRaisesRegex(ReleaseValidationError, "reviewed input"),
            ):
                self.prepare(name)
            self.consumer[field] = original
        self.assertFalse(any(command[0].endswith("configure") for command in self.commands))

    def test_raised_glibc_floor_and_additional_library_dependencies_are_rejected(self):
        for name, field, value in (
            ("glibc", "versions", {"GLIBC_2.17", "GLIBC_2.28"}),
            ("dependency", "needed", {"libc.so.6", "libltdl.so.7"}),
            ("path", "search_paths", ["/build/lib"]),
            ("soname", "sonames", ["libodbc.so.999"]),
        ):
            original = self.manager[field]
            self.manager[field] = value
            with (
                self.subTest(case=name),
                self.assertRaisesRegex(ReleaseValidationError, "wheel's ABI"),
            ):
                self.prepare(name)
            self.manager[field] = original
        self.assertFalse(
            any(
                command[0].endswith("patchelf") and "--set-rpath" in command
                for command in self.commands
            )
        )

    def test_wrong_elf_architecture_is_rejected(self):
        self.manager_machine = 62
        with self.assertRaisesRegex(ReleaseValidationError, "selected ELF64 architecture"):
            self.prepare()

    def test_linked_native_build_output_is_rejected(self):
        self.linked_output = True
        with self.assertRaisesRegex(ReleaseValidationError, "traverse a link"):
            self.prepare()

    def test_patcher_cannot_leave_an_unapproved_search_path(self):
        self.bad_relocation = True
        with self.assertRaisesRegex(ReleaseValidationError, "reviewed input"):
            self.prepare()

    def test_preparation_workspace_is_not_reused_or_overwritten(self):
        self.prepare()
        workspace = self.root / "work"
        with patch.object(odbc_wheel.native, "run") as run, self.assertRaises(FileExistsError):
            odbc_wheel.prepare_pyodbc(self.wheel, unixodbc_source=self.source, workspace=workspace)
        run.assert_not_called()

    def test_native_step_uses_a_clean_environment_and_retains_failure_evidence(self):
        result = CapturedProcessResult(1, b"bounded stdout", b"bounded stderr")
        with (
            patch.object(
                odbc_wheel.native, "run_captured_process_result", return_value=result
            ) as run,
            self.assertRaises(ReleaseValidationError),
        ):
            odbc_wheel.native.run(
                ["/usr/bin/make", "-j2"], workspace=self.root, label="make", timeout=240
            )
        self.assertEqual(
            run.call_args.kwargs["environment"],
            {"HOME": str(self.root), "PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"},
        )
        self.assertEqual(run.call_args.kwargs["timeout_seconds"], 240)
        self.assertEqual((self.root / "make.log").read_bytes(), result.stdout + result.stderr)
        self.assertEqual(json.loads((self.root / "progress.json").read_text())["state"], "failed")
        self.assertEqual(stat.S_IMODE((self.root / "make.log").stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
