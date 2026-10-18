import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import native, python_archive, python_input, python_runtime
from tools.web_shell.linux.python_notices import NoticeInputs


class LinuxPythonRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.archive = self.root / "python.tar.zst"
        self.output = self.root / "prepared"
        self.work = self.root / "work"
        self.notices = NoticeInputs(*(self.root / name for name in ("manifest", "zstd", "zlib")))
        self.names = ["bin/python3.14", *python_runtime.BUILD_PATHS]
        self.architecture = "aarch64"
        self.write_archive()
        self.inspection = python_input.PythonInputInspection(
            b'{"upstream":"unchanged"}',
            {"licenses/LICENSE.cpython.txt": b"Exact notice"},
            {
                "source": {"sha256": hashlib.sha256(self.archive.read_bytes()).hexdigest()},
                "blockers": [python_runtime._KNOWN_CRT_BLOCKER],
            },
            b'{"source":"unchanged"}',
        )
        self.enterContext(patch.object(python_runtime.platform, "system", return_value="Linux"))
        self.enterContext(patch.object(python_runtime.platform, "machine", return_value="aarch64"))
        self.enterContext(
            patch.object(python_runtime.platform, "libc_ver", return_value=("glibc", "2.28"))
        )
        self.enterContext(patch.object(python_runtime, "ELF_IMAGE_COUNT", 3))
        self.enterContext(
            patch.object(python_input, "SOURCE_SHA256", self.inspection.report["source"]["sha256"])
        )
        self.enterContext(
            patch.object(python_input, "inspect_python_input", return_value=self.inspection)
        )
        self.enterContext(patch.object(python_archive, "require_case_sensitive"))
        self.fault = None
        self.commands = []

    def write_archive(self, *, machine=183, executable_type=None):
        elf = bytearray(80)
        elf[:7] = b"\x7fELF\x02\x01\x01"
        elf[18:20] = machine.to_bytes(2, "little")
        with tarfile.open(self.archive, "w:zst") as archive:
            for name in self.names:
                kind = (2 if machine == 62 else 3) if executable_type is None else executable_type
                elf[16:18] = (kind if name == "bin/python3.14" else 3).to_bytes(2, "little")
                member = tarfile.TarInfo("python/install/" + name)
                member.size, member.mode = len(elf), 0o755
                archive.addfile(member, io.BytesIO(elf))

    def select_x86_64(self, *, executable_type=None):
        self.architecture = "x86_64"
        self.write_archive(machine=62, executable_type=executable_type)
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.inspection.report["source"]["sha256"] = digest
        self.enterContext(patch.object(python_input, "X86_64_SOURCE_SHA256", digest))
        self.enterContext(patch.object(python_runtime.platform, "machine", return_value="x86_64"))

    def native(self, command, *, workspace, label, **kwargs):
        self.commands.append(command)
        if command[1:] == ["--version"]:
            return b"exact tool version\n"
        if command[:2] == ["/usr/bin/patchelf", "--remove-rpath"]:
            path = Path(command[-1])
            if self.fault != "patch-no-op":
                path.write_bytes(path.read_bytes() + b"normalized")
            if self.fault == "extra-mutation":
                (path.parents[1] / "unexpected").write_bytes(b"side effect")
                (path.parents[1] / "unexpected").chmod(0o600)
            return b""
        if command[0] == "/usr/bin/readelf":
            path = Path(command[-1])
            name = path.relative_to(path.parents[1]).as_posix()
            normalized = path.read_bytes().endswith(b"normalized")
            if command[1] == "--dynamic":
                search = {**python_runtime.ORIGIN_PATHS, **python_runtime.BUILD_PATHS}.get(name)
                if normalized:
                    search = None
                if self.fault == "search-path":
                    search = "/unexpected"
                needed = "libc.so.6"
                if self.fault == "dependency" or (
                    self.fault == "patched-dependency" and normalized
                ):
                    needed = "libforeign.so"
                return (
                    f"(NEEDED) Shared library: [{needed}]\n"
                    + (f"(RPATH) Library rpath: [{search}]\n" if search else "")
                ).encode()
            if command[1] == "--version-info":
                version = "GLIBC_2.28" if self.fault == "higher-abi" else "GLIBC_2.17"
                return (
                    "Version definition section:\nName: GLIBC_99.0\nVersion needs section:\n"
                    f"Name: {version}\n"
                    + ("Name: GLIBC_2.2.5\n" if self.architecture == "x86_64" else "")
                ).encode()
            if command[1] == "--program-headers":
                interpreter = (
                    "/wrong/loader"
                    if self.fault == "loader"
                    else (
                        "/lib64/ld-linux-x86-64.so.2"
                        if self.architecture == "x86_64"
                        else "/lib/ld-linux-aarch64.so.1"
                    )
                )
                return (
                    f"[Requesting program interpreter: {interpreter}]\n".encode()
                    if name == "bin/python3.14"
                    else b""
                )
        if command[0].endswith("/bin/python3.14"):
            runtime = Path(command[-1])
            if self.fault == "probe-write":
                (runtime / "unexpected").write_bytes(b"changed")
                (runtime / "unexpected").chmod(0o600)
            return json.dumps(
                {
                    "python": "3.14.8",
                    "machine": self.architecture,
                    "prefix": "/wrong" if self.fault == "probe-identity" else str(runtime),
                    "loaded_images": self.names[1:],
                }
            ).encode()
        self.fail(f"unexpected command: {command}")

    def prepare(self):
        with patch.object(python_runtime.native, "run", side_effect=self.native):
            return python_runtime.prepare_python(
                self.archive,
                notices=self.notices,
                workspace=self.work,
                output=self.output,
                architecture=self.architecture,
            )

    def test_preparation_preserves_provenance_blocker_and_verifies_relocated_bytes(self):
        report = self.prepare()
        self.assertEqual(report["input_blockers"], [python_runtime._KNOWN_CRT_BLOCKER])
        self.assertFalse(report["release_qualified"])
        self.assertFalse(report["publication_eligible"])
        self.assertFalse(report["license_policy_approved"])
        self.assertEqual(report["changed_paths"], sorted(python_runtime.BUILD_PATHS))
        self.assertEqual(
            (self.output / "provenance/PYTHON.json").read_bytes(), self.inspection.metadata
        )
        self.assertEqual(
            (self.output / "provenance/licenses/LICENSE.cpython.txt").read_bytes(), b"Exact notice"
        )
        self.assertEqual(report["files"], python_archive.runtime_inventory(self.output / "runtime"))
        self.assertEqual(
            report["provenance_files"], python_archive.runtime_inventory(self.output / "provenance")
        )
        self.assertEqual(len(report["probes"]), 2)
        self.assertIn("relocated payload", report["probes"][1]["prefix"])
        self.assertEqual(
            report["native_images_before"][self.names[0]]["sha256"],
            report["native_images_after"][self.names[0]]["sha256"],
        )
        self.assertFalse((self.output / "runtime/desktop-runtime.json").exists())

    def test_x86_64_executable_and_libraries_survive_the_same_relocation_flow(self):
        self.select_x86_64()
        report = self.prepare()
        self.assertEqual(report["architecture"], "x86_64")
        self.assertEqual(report["changed_paths"], sorted(python_runtime.BUILD_PATHS))
        self.assertEqual([probe["machine"] for probe in report["probes"]], ["x86_64"] * 2)
        executable = report["native_images_after"]["bin/python3.14"]
        self.assertEqual(executable["interpreters"], ["/lib64/ld-linux-x86-64.so.2"])
        self.assertEqual(executable["versions"], ["GLIBC_2.17", "GLIBC_2.2.5"])

    def test_x86_64_wrong_executable_type_is_rejected(self):
        self.select_x86_64(executable_type=3)
        with self.assertRaisesRegex(ReleaseValidationError, "object type"):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_x86_64_loader_and_abi_mismatches_are_rejected(self):
        self.select_x86_64()
        for fault in ("loader", "higher-abi"):
            with self.subTest(fault=fault):
                self.fault = fault
                self.work = self.root / fault
                with self.assertRaisesRegex(ReleaseValidationError, "ELF requirements"):
                    self.prepare()
                self.assertFalse(self.output.exists())

    def test_unknown_provenance_blockers_cannot_be_ignored(self):
        for blockers in (
            [],
            [{"code": "declared_license_text_missing"}],
            [python_runtime._KNOWN_CRT_BLOCKER, {"code": "unknown"}],
        ):
            with self.subTest(blockers=blockers):
                self.inspection.report["blockers"] = blockers
                with self.assertRaisesRegex(ReleaseValidationError, "provenance"):
                    self.prepare()
                self.assertFalse(self.work.exists())
                self.assertFalse(self.output.exists())

    def test_unexpected_native_requirements_changes_and_probe_failures_never_publish(self):
        for fault in (
            "search-path",
            "dependency",
            "higher-abi",
            "loader",
            "patch-no-op",
            "patched-dependency",
            "extra-mutation",
            "probe-identity",
            "probe-write",
        ):
            with self.subTest(fault=fault):
                self.fault = fault
                self.work = self.root / fault
                with self.assertRaises(ReleaseValidationError):
                    self.prepare()
                self.assertFalse(self.output.exists())
                self.assertTrue(
                    (self.work / "payload/provenance/PYTHON.json").exists()
                    or (self.work / "relocated payload/provenance/PYTHON.json").exists()
                )

    def test_wrong_platform_or_existing_output_is_rejected_before_work(self):
        for field, value in (
            ("system", "Darwin"),
            ("machine", "x86_64"),
            ("libc_ver", ("musl", "1.2")),
        ):
            with (
                patch.object(python_runtime.platform, field, return_value=value),
                self.assertRaises(ReleaseValidationError),
            ):
                self.prepare()
            self.assertFalse(self.work.exists())
        self.output.mkdir()
        (self.output / "keep").write_bytes(b"unchanged")
        with self.assertRaises(ReleaseValidationError):
            self.prepare()
        self.assertEqual((self.output / "keep").read_bytes(), b"unchanged")


class NativeFileFactsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "native.so"
        self.contents = b"a" * (1024 * 1024 + 17)
        self.path.write_bytes(self.contents)

    def test_streamed_hash_size_and_header_cover_more_than_one_chunk(self):
        facts = native.file_facts(self.path, label="test input")
        self.assertEqual(facts.header, self.contents[:64])
        self.assertEqual(facts.sha256, hashlib.sha256(self.contents).hexdigest())
        self.assertEqual(facts.byte_count, len(self.contents))

    def test_oversize_file_is_rejected_before_content_is_read(self):
        with (
            patch.object(native, "MAX_NATIVE_INPUT_BYTES", 20),
            patch.object(native.os, "read") as read,
            self.assertRaisesRegex(ReleaseValidationError, "bounded private regular file"),
        ):
            native.file_facts(self.path, label="test input")
        read.assert_not_called()

    def test_links_and_fifo_are_rejected_without_reading(self):
        symlink, hardlink, fifo = (self.root / name for name in ("sym", "hard", "fifo"))
        symlink.symlink_to(self.path)
        os.link(self.path, hardlink)
        os.mkfifo(fifo)
        for path in (symlink, hardlink, self.path, fifo):
            with (
                self.subTest(path=path.name),
                patch.object(native.os, "read") as read,
                self.assertRaises(ReleaseValidationError),
            ):
                native.file_facts(path, label="test input")
            read.assert_not_called()

    def test_file_changed_during_read_is_rejected(self):
        original_read = os.read
        changed = False

        def read(descriptor, count):
            nonlocal changed
            chunk = original_read(descriptor, count)
            if not changed:
                changed = True
                with self.path.open("ab") as stream:
                    stream.write(b"changed")
            return chunk

        with (
            patch.object(native.os, "read", side_effect=read),
            self.assertRaisesRegex(ReleaseValidationError, "changed while"),
        ):
            native.file_facts(self.path, label="test input")


if __name__ == "__main__":
    unittest.main()
