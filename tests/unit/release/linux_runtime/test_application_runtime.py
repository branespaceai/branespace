import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.linux_runtime.test_odbc_wheel import elf_bytes
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import application_runtime as app
from tools.web_shell.linux.python_archive import runtime_inventory


class LinuxApplicationPreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.base = self.root / "base"
        self.base.mkdir(mode=0o700)
        self.runtime = self.base / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.provenance = self.base / "provenance"
        self.provenance.mkdir(mode=0o700)
        for path, raw in (
            (self.runtime / "python", b"\x7fELFfixture"),
            (self.provenance / "notice", b"Exact upstream notice"),
        ):
            path.write_bytes(raw)
            path.chmod(0o600)
        self.record = {
            "release_qualified": False,
            "architecture": "aarch64",
            "source": {"sha256": app.python_input.SOURCE_SHA256},
            "input_blockers": [{"code": "upstream-declaration"}],
            "files": runtime_inventory(self.runtime),
            "provenance_files": runtime_inventory(self.provenance),
        }
        self.raw = (json.dumps(self.record) + "\n").encode()
        (self.base / "preparation.json").write_bytes(self.raw)
        self.digest = hashlib.sha256(self.raw).hexdigest()
        self.payload = self.root / "payload"
        self.payload.mkdir(mode=0o700)

    def copy(self):
        return app.copy_python_base(self.base, self.digest, self.payload)

    def test_exact_python_base_and_provenance_are_copied_without_changing_input(self):
        self.assertEqual(self.copy(), self.record)
        self.assertEqual(runtime_inventory(self.payload / "runtime"), self.record["files"])
        self.assertEqual(
            runtime_inventory(self.payload / "provenance"), self.record["provenance_files"]
        )
        self.assertEqual((self.payload / "python-base-preparation.json").read_bytes(), self.raw)
        (self.payload / "runtime/python").write_bytes(b"later assembly")
        self.assertEqual((self.runtime / "python").read_bytes(), b"\x7fELFfixture")

    def test_base_selection_binds_architecture_and_its_independent_archive_pin(self):
        with self.assertRaises(ReleaseValidationError):
            app.copy_python_base(self.base, self.digest, self.payload, architecture="x86_64")
        self.record["architecture"] = "x86_64"
        self.record["source"]["sha256"] = app.python_input.X86_64_SOURCE_SHA256
        raw = json.dumps(self.record).encode()
        (self.base / "preparation.json").write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        with self.assertRaises(ReleaseValidationError):
            app.copy_python_base(self.base, digest, self.payload)
        self.assertEqual(list(self.payload.iterdir()), [])
        self.assertEqual(
            app.copy_python_base(self.base, digest, self.payload, architecture="x86_64"),
            self.record,
        )

    def test_native_notices_require_the_reviewed_dependency_versions_and_texts(self):
        versions = dict(app.NOTICE_VERSIONS)
        raw = app.native_notices(versions)
        self.assertGreater(len(raw), 52000)
        with self.assertRaises(ReleaseValidationError):
            app.native_notices(versions | {"cryptography": "0"})
        with (
            patch.object(app, "read_regular_input", return_value=b"changed"),
            self.assertRaises(ReleaseValidationError),
        ):
            app.native_notices(versions)

    def test_x64_interpreter_and_shared_library_require_their_distinct_elf_types(self):
        (self.runtime / "python").unlink()
        (self.runtime / "bin").mkdir()
        interpreter = self.runtime / "bin/python3.14"
        shared = self.runtime / "extension.so"
        shared.write_bytes(elf_bytes(machine=62))
        executable = bytearray(elf_bytes(machine=62))
        executable[16:18] = (2).to_bytes(2, "little")
        interpreter.write_bytes(executable)
        with patch.object(app.native, "run", return_value=b"statically linked\n"):
            images = app.inspect_native_runtime(self.runtime, self.root, architecture="x86_64")
            self.assertEqual(set(images), {"bin/python3.14", "extension.so"})
            shared.write_bytes(executable)
            with self.assertRaisesRegex(ReleaseValidationError, "object type"):
                app.inspect_native_runtime(self.runtime, self.root, architecture="x86_64")

    def test_foreign_architecture_is_rejected_before_running_a_native_tool(self):
        (self.runtime / "python").write_bytes(elf_bytes(machine=183))
        with patch.object(app.native, "run") as run:
            with self.assertRaisesRegex(ReleaseValidationError, "architecture"):
                app.inspect_native_runtime(self.runtime, self.root, architecture="x86_64")
            run.assert_not_called()

    def test_changed_record_runtime_or_notice_is_rejected_before_copying(self):
        for relative in ("preparation.json", "runtime/python", "provenance/notice"):
            with self.subTest(relative=relative):
                path = self.base / relative
                original = path.read_bytes()
                path.write_bytes(original + b"changed")
                with self.assertRaises(ReleaseValidationError):
                    self.copy()
                self.assertEqual(list(self.payload.iterdir()), [])
                path.write_bytes(original)

    def test_public_or_redirected_base_subdirectory_is_refused(self):
        self.runtime.chmod(0o755)
        with self.assertRaises(ReleaseValidationError):
            self.copy()
        self.runtime.chmod(0o700)
        outside = self.root / "redirected"
        self.runtime.rename(outside)
        self.runtime.symlink_to(outside)
        with self.assertRaises(ReleaseValidationError):
            self.copy()
        self.assertEqual(list(self.payload.iterdir()), [])

    def test_launcher_is_private_captured_and_never_overwrites_existing_commands(self):
        def compiler(command, **kwargs):
            Path(command[-1]).write_bytes(elf_bytes())

        with (
            patch.object(app.launcher.sys, "platform", "linux"),
            patch.object(app.launcher, "run_step", side_effect=compiler) as build,
        ):
            record = app.launcher.install_launcher(self.payload, workspace=self.root)
            with self.assertRaises(FileExistsError):
                app.launcher.install_launcher(self.payload, workspace=self.root)
        self.assertEqual(build.call_count, 1)
        self.assertEqual(record, runtime_inventory(self.payload / "bin"))
        self.assertEqual(record["branespace"]["mode"], 0o700)

    def test_non_native_launcher_output_is_rejected(self):
        def compiler(command, **kwargs):
            Path(command[-1]).write_bytes(b"#!/bin/sh\nexit 0\n")

        with (
            patch.object(app.launcher.sys, "platform", "linux"),
            patch.object(app.launcher, "run_step", side_effect=compiler),
            self.assertRaisesRegex(ReleaseValidationError, "ELF64"),
        ):
            app.launcher.install_launcher(self.payload, workspace=self.root)

    def test_launcher_probe_requires_the_exact_core_version(self):
        with patch.object(app.launcher, "run_step", return_value=b"branespace 0.1.0\n"):
            app.launcher.probe_launcher(
                self.payload, workspace=self.root, label="moved", version="0.1.0"
            )
        with (
            patch.object(app.launcher, "run_step", return_value=b"branespace 0.0.1\n"),
            self.assertRaises(ReleaseValidationError),
        ):
            app.launcher.probe_launcher(
                self.payload, workspace=self.root, label="moved", version="0.1.0"
            )

    def native(self, *, facts=None, resolution=None):
        facts = facts or {"versions": ["GLIBC_2.17"], "search_paths": [], "needed": ["libc.so.6"]}
        resolution = (
            resolution if resolution is not None else "libc.so.6 => /usr/lib/libc.so.6 (0x1234)\n"
        )
        self.enterContext(patch.object(app.native, "inspect_elf", return_value=facts))
        self.enterContext(patch.object(app.native, "run", return_value=resolution.encode()))
        # Native libraries are observations on Linux; test their path policy here
        # without requiring those system files on the macOS test runner.
        self.enterContext(patch.object(Path, "resolve", lambda p, **kw: p))

    def test_native_resolution_accepts_only_the_bundled_or_known_system_dependencies(self):
        self.native()
        result = app.inspect_native_runtime(self.runtime, self.root)
        self.assertEqual(
            result["python"]["resolved_libraries"], {"libc.so.6": "/usr/lib/libc.so.6"}
        )

    def test_x64_vector_math_library_is_an_explicit_system_dependency(self):
        self.native(
            facts={"versions": ["GLIBC_2.22"], "search_paths": [], "needed": ["libmvec.so.1"]},
            resolution="libmvec.so.1 => /usr/lib64/libmvec.so.1 (0x1234)\n",
        )
        result = app.inspect_native_runtime(self.runtime, self.root, architecture="x86_64")
        self.assertEqual(
            result["python"]["resolved_libraries"], {"libmvec.so.1": "/usr/lib64/libmvec.so.1"}
        )
        with self.assertRaises(ReleaseValidationError):
            app.inspect_native_runtime(self.runtime, self.root)

    def test_native_resolution_records_the_required_system_font_libraries(self):
        self.native(
            facts={"versions": ["GLIBC_2.17"], "search_paths": [], "needed": ["libXft.so.2"]},
            resolution="libXft.so.2 => /usr/lib/libXft.so.2 (0x1234)\n",
        )
        result = app.inspect_native_runtime(self.runtime, self.root)
        self.assertEqual(
            result["python"]["resolved_libraries"], {"libXft.so.2": "/usr/lib/libXft.so.2"}
        )

    def test_extension_without_libc_requirements_needs_no_version_declarations(self):
        self.native(
            facts={"versions": [], "search_paths": [], "needed": []},
            resolution="statically linked\n",
        )
        result = app.inspect_native_runtime(self.runtime, self.root)
        self.assertEqual(result["python"]["versions"], [])
        self.assertEqual(result["python"]["resolved_libraries"], {})

    def test_origin_relative_dependency_is_preserved_inside_the_runtime(self):
        self.native(
            facts={
                "versions": ["GLIBC_2.17"],
                "search_paths": [],
                "needed": ["$ORIGIN/libpython.so"],
            },
            resolution=str(self.runtime / "libpython.so") + " (0x1234)\n",
        )
        result = app.inspect_native_runtime(self.runtime, self.root)
        self.assertEqual(result["python"]["needed"], ["$ORIGIN/libpython.so"])

    def test_elf_reader_preserves_empty_requirements_from_a_python_extension(self):
        path = self.runtime / "python"
        path.write_bytes(elf_bytes())
        for dynamic, needed in (
            (b"Dynamic section contains 20 entries\n", []),
            (b"(NEEDED) Shared library: [libscipy_openblas64_.so]\n", ["libscipy_openblas64_.so"]),
        ):
            with (
                self.subTest(needed=needed),
                patch.object(
                    app.native,
                    "run",
                    side_effect=[dynamic, b"No version information found in this file.\n"],
                ),
            ):
                facts = app.native.inspect_elf(path, workspace=self.root, label="extension")
            self.assertEqual(facts["needed"], needed)
            self.assertEqual(facts["versions"], [])

    def test_elf_reader_still_refuses_duplicate_dependencies(self):
        path = self.runtime / "python"
        path.write_bytes(elf_bytes())
        with (
            patch.object(
                app.native,
                "run",
                side_effect=[
                    b"(NEEDED) Shared library: [libc.so.6]\n" * 2,
                    b"Version needs section:\nName: GLIBC_2.17",
                ],
            ),
            self.assertRaises(ReleaseValidationError),
        ):
            app.native.inspect_elf(path, workspace=self.root, label="extension")

    def test_incomplete_missing_or_unbundled_native_resolution_is_refused(self):
        for output in (
            "",
            "libc.so.6 => not found\n",
            "libc.so.6 => /opt/foreign/libc.so.6 (0x1234)\n",
        ):
            with self.subTest(output=output):
                self.native(resolution=output)
                with self.assertRaises(ReleaseValidationError):
                    app.inspect_native_runtime(self.runtime, self.root)

    def test_origin_relative_paths_cannot_escape_the_runtime(self):
        (self.base / "outside.so").write_bytes(b"outside")
        for field in ("needed", "search_paths"):
            facts = {"versions": ["GLIBC_2.17"], "search_paths": [], "needed": []}
            facts[field] = ["$ORIGIN/../outside.so"]
            with (
                self.subTest(field=field),
                patch.object(app.native, "inspect_elf", return_value=facts),
                patch.object(app.native, "run") as run,
                self.assertRaisesRegex(ReleaseValidationError, "escapes its payload"),
            ):
                app.inspect_native_runtime(self.runtime, self.root)
            run.assert_not_called()

    def test_higher_glibc_private_symbols_and_absolute_search_paths_are_refused(self):
        for field, value in (
            ("needed", ["/tools/lib/libc.so.6"]),
            ("versions", ["GLIBC_2.34"]),
            ("versions", ["GLIBC_PRIVATE"]),
            ("search_paths", ["/tools/lib"]),
        ):
            with self.subTest(field=field, value=value):
                facts = {"versions": ["GLIBC_2.17"], "search_paths": [], "needed": ["libc.so.6"]}
                facts[field] = value
                self.native(facts=facts)
                with self.assertRaises(ReleaseValidationError):
                    app.inspect_native_runtime(self.runtime, self.root)


if __name__ == "__main__":
    unittest.main()
