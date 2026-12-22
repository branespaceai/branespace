import hashlib
import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import tk_runtime as tk


def source_archive(name, *, entries=None):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        paths = (*tk.NOTICE_PATHS[name], "unix/configure")
        for member, raw in entries or [
            (tarfile.TarInfo(f"{name}{tk.VERSION}/{key}"), f"fixture {name}/{key}".encode())
            for key in paths
        ]:
            member.size = len(raw)
            archive.addfile(member, io.BytesIO(raw))
    return output.getvalue()


class TkRuntimePreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.runtime, self.work, self.provenance = (
            self.root / n for n in ("runtime", "work", "provenance")
        )
        for path in (self.runtime, self.work, self.provenance):
            path.mkdir(mode=0o700)
        (self.runtime / "lib").mkdir(mode=0o700)
        self.library = self.runtime / tk.LIBRARY
        self.library.write_bytes(b"Original Tk")
        self.tcl = self.runtime / "lib/libtcl9.0.so"
        self.tcl.write_bytes(b"Unchanged Tcl")
        self.inputs = {}
        pins = {}
        for name in ("tk", "tcl"):
            path = self.root / (name + ".tar.gz")
            raw = source_archive(name)
            path.write_bytes(raw)
            self.inputs[name] = path
            pins[name] = hashlib.sha256(raw).hexdigest()
        self.enterContext(patch.dict(tk.SOURCES, pins))
        self.enterContext(patch.object(tk.platform, "system", return_value="Linux"))
        self.enterContext(patch.object(tk.platform, "machine", return_value="aarch64"))
        self.replacement = b"Tk with Xft fixture"
        self.facts = {
            "needed": sorted(tk._NEEDED),
            "versions": ["GLIBC_2.17"],
            "search_paths": [],
            "sonames": [],
            "sha256": hashlib.sha256(self.replacement).hexdigest(),
        }
        self.calls = []
        self.fault = None

    def command(self, command, *, workspace, label, **kwargs):
        self.calls.append(command)
        if "libtcl9tk9.0.so" in command:
            (workspace / "libtcl9tk9.0.so").write_bytes(self.replacement)
            if self.fault == "base-changed":
                self.library.write_bytes(b"Other base")
        if self.fault == "compile-failed":
            raise ReleaseValidationError("fixture compile failure")
        return b"native compiler fixture\n"

    def install(self, *, architecture="aarch64"):
        with (
            patch.object(tk.native, "run", side_effect=self.command),
            patch.object(tk.native, "inspect_elf", return_value=self.facts),
        ):
            return tk.install_tk(
                self.runtime,
                tcl_source=self.inputs["tcl"],
                tk_source=self.inputs["tk"],
                workspace=self.work,
                provenance=self.provenance,
                architecture=architecture,
            )

    def test_build_replaces_only_tk_and_retains_exact_notices(self):
        result = self.install()
        self.assertEqual(self.library.read_bytes(), self.replacement)
        self.assertEqual(self.tcl.read_bytes(), b"Unchanged Tcl")
        self.assertFalse(result["release_qualified"])
        self.assertEqual(result["font_renderer"], "xft")
        self.assertEqual(result["input_library_sha256"], hashlib.sha256(b"Original Tk").hexdigest())
        raw = (self.provenance / "TCL-TK.txt").read_bytes()
        self.assertEqual(result["notices"], {"TCL-TK.txt": hashlib.sha256(raw).hexdigest()})
        self.assertEqual(raw.count(b"fixture "), 6)
        for name, paths in tk.NOTICE_PATHS.items():
            for path in paths:
                self.assertIn(f"fixture {name}/{path}".encode(), raw)
        self.assertTrue(any("--enable-xft" in call for call in self.calls))
        self.assertTrue(
            any("LD_SEARCH_FLAGS=" in call and "CC_SEARCH_FLAGS=" in call for call in self.calls)
        )

    def test_x64_build_uses_baseline_flags_and_its_measured_native_requirements(self):
        self.facts["versions"] = ["GLIBC_2.2.5", "GLIBC_2.3", "GLIBC_2.7", "GLIBC_2.14"]
        with patch.object(tk.platform, "machine", return_value="x86_64"):
            result = self.install(architecture="x86_64")
        self.assertEqual(result["architecture"], "x86_64")
        self.assertIn("CFLAGS=-O2 -march=x86-64 -mtune=generic", result["configure"])
        self.assertEqual(self.library.read_bytes(), self.replacement)
        with self.assertRaises(ReleaseValidationError):
            tk._require_library(self.facts)
        with self.assertRaises(ReleaseValidationError):
            tk._require_library({**self.facts, "versions": ["GLIBC_2.28"]}, architecture="x86_64")

    def rejected(self, expected=b"Original Tk"):
        with self.assertRaises(ReleaseValidationError):
            self.install()
        self.assertEqual(self.library.read_bytes(), expected)
        self.assertEqual(list(self.provenance.iterdir()), [])

    def test_missing_addon_notice_stops_before_compiling(self):
        raw = source_archive(
            "tcl", entries=[(tarfile.TarInfo(f"tcl{tk.VERSION}/license.terms"), b"terms")]
        )
        self.inputs["tcl"].write_bytes(raw)
        tk.SOURCES["tcl"] = hashlib.sha256(raw).hexdigest()
        self.rejected()
        self.assertFalse(self.calls)

    def test_wrong_source_pin_never_runs_a_build_or_replaces_the_library(self):
        self.inputs["tk"].write_bytes(b"tampered source")
        self.rejected()
        self.assertFalse(self.calls)
        self.assertFalse((self.work / "tk-xft").exists())

    def test_wrong_platform_fails_before_building(self):
        with patch.object(tk.platform, "machine", return_value="x86_64"):
            self.rejected()
        self.assertFalse(self.calls)

    def test_source_links_and_escaping_members_are_rejected(self):
        for name in ("../outside", "/absolute", f"tk{tk.VERSION}/../outside"):
            with self.subTest(name=name):
                raw = source_archive("tk", entries=[(tarfile.TarInfo(name), b"bad")])
                with self.assertRaises(ReleaseValidationError):
                    tk._extract(raw, "tk", self.work / "source")
                self.assertFalse((self.work / "source").exists())
        link = tarfile.TarInfo(f"tk{tk.VERSION}/redirect")
        link.type, link.linkname = tarfile.SYMTYPE, "/outside"
        with self.assertRaises(ReleaseValidationError):
            tk._extract(source_archive("tk", entries=[(link, b"")]), "tk", self.work / "source")

    def test_native_build_requires_xft_and_no_build_search_path_or_new_abi(self):
        for field, value in (
            ("needed", ["libc.so.6"]),
            ("versions", ["GLIBC_2.34"]),
            ("search_paths", ["/builder/lib"]),
            ("sonames", ["foreign.so"]),
        ):
            with self.subTest(field=field), self.assertRaises(ReleaseValidationError):
                tk._require_library({**self.facts, field: value})

    def test_compile_failure_preserves_base_and_provenance(self):
        self.fault = "compile-failed"
        self.rejected()

    def test_output_drift_prevents_replacement(self):
        self.facts["sha256"] = "0" * 64
        self.rejected()

    def test_changed_base_during_build_is_preserved(self):
        self.fault = "base-changed"
        self.rejected(b"Other base")

    def test_existing_provenance_is_not_overwritten(self):
        path = self.provenance / "tk-xft-build.json"
        path.write_bytes(b"Earlier preparation")
        with self.assertRaises(ReleaseValidationError):
            self.install()
        self.assertEqual(path.read_bytes(), b"Earlier preparation")
        self.assertEqual(self.library.read_bytes(), b"Original Tk")
