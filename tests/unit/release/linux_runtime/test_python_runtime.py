import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import python_archive, python_input, python_runtime
from tools.web_shell.linux.python_notices import NoticeInputs


class LinuxPythonRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.archive = self.root / "python.tar.zst"
        self.output = self.root / "prepared"
        self.work = self.root / "work"
        self.notices = NoticeInputs(*(self.root / name for name in ("manifest", "zstd", "zlib")))
        self.names = ["bin/python3.14", *python_runtime.BUILD_PATHS]
        elf = bytearray(80)
        elf[:7] = b"\x7fELF\x02\x01\x01"
        elf[16:20] = b"\x03\x00\xb7\x00"
        with tarfile.open(self.archive, "w:zst") as archive:
            for name in self.names:
                member = tarfile.TarInfo("python/install/" + name)
                member.size, member.mode = len(elf), 0o755
                archive.addfile(member, io.BytesIO(elf))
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
                ).encode()
            if command[1] == "--program-headers":
                interpreter = (
                    "/wrong/loader" if self.fault == "loader" else "/lib/ld-linux-aarch64.so.1"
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
                    "machine": "aarch64",
                    "prefix": "/wrong" if self.fault == "probe-identity" else str(runtime),
                    "loaded_images": self.names[1:],
                }
            ).encode()
        self.fail(f"unexpected command: {command}")

    def prepare(self):
        with patch.object(python_runtime.native, "run", side_effect=self.native):
            return python_runtime.prepare_python(
                self.archive, notices=self.notices, workspace=self.work, output=self.output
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


if __name__ == "__main__":
    unittest.main()
