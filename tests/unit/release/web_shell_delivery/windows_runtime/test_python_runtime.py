"""Native extraction and relocation use fresh private outputs only."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from branespace.bootstrap.windows.custody import create_private_directory, private_directory
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import python_input, python_runtime

from .test_python_input import archive_bytes


class HostRefusalTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "Requires a non-Windows host")
    def test_host_refusal_precedes_read_or_output_creation(self):
        with (
            patch.object(python_input, "inspect_python_input") as capture,
            self.assertRaisesRegex(ReleaseValidationError, "native Windows x86_64"),
        ):
            python_runtime.prepare_runtime(archive=Path("missing.zip"), output=Path("unused"))
        capture.assert_not_called()

    def test_native_host_and_interpreter_abi_must_both_match_before_capture(self):
        for selected, machine, abi in (
            ("arm64", "ARM64", "win-amd64"),
            ("arm64", "AMD64", "win-arm64"),
            ("x86_64", "ARM64", "win-amd64"),
            ("x86_64", "", "win-amd64"),
        ):
            with (
                self.subTest(selected=selected, machine=machine, abi=abi),
                patch.object(python_runtime.sys, "platform", "win32"),
                patch.object(python_runtime.sysconfig, "get_platform", return_value=abi),
                patch.object(python_runtime, "host_architecture", return_value=machine),
                patch.object(python_input, "inspect_python_input") as capture,
                self.assertRaisesRegex(ReleaseValidationError, "native Windows"),
            ):
                python_runtime.prepare_runtime(
                    archive=Path("missing.zip"), output=Path("unused"), architecture=selected
                )
            capture.assert_not_called()


@unittest.skipUnless(sys.platform == "win32", "Native Windows file custody")
class NativeExtractionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        archive = self.root / "fixture.zip"
        raw = archive_bytes(extra=(("empty/", b""),))
        archive.write_bytes(raw)
        with patch.object(python_input, "SOURCE_SHA256", hashlib.sha256(raw).hexdigest()):
            self.captured = python_input.inspect_python_input(archive)
        self.output = self.root / "private output"
        create_private_directory(self.output)

    def test_real_handles_preserve_zero_byte_modules_and_explicit_empty_directories(self):
        runtime = self.output / "runtime"
        python_runtime.extract_runtime(self.captured, runtime)
        expected = {
            **self.captured.files,
            **{p: {"directory": True} for p in self.captured.directories},
        }
        self.assertEqual(python_runtime.runtime_inventory(runtime), expected)
        moved = runtime.rename(self.output / "moved runtime")
        self.assertEqual(python_runtime.runtime_inventory(moved), expected)

    def test_existing_output_is_not_adopted_or_overwritten(self):
        runtime = self.output / "runtime"
        create_private_directory(runtime)
        with self.assertRaises(RuntimeError):
            python_runtime.extract_runtime(self.captured, runtime)
        self.assertEqual(list(runtime.iterdir()), [])

    def test_released_native_lock_relocates_without_replaying_either_python_probe(self):
        output = self.output / "attempt"
        held = self.enterContext(ExitStack())
        labels = []

        def probe(args, *, workspace, label, timeout):
            labels.append(label)
            if label == "python-before-relocation":
                held.enter_context(private_directory(Path(args[-1])))
            return json.dumps({"prefix": args[-1]})

        with (
            patch.object(python_input, "inspect_python_input", return_value=self.captured),
            patch.object(python_runtime.commands, "run_step", side_effect=probe),
            patch.object(python_runtime.time, "sleep", side_effect=lambda _: held.close()) as wait,
        ):
            moved = python_runtime.prepare_runtime(archive=self.root / "fixture.zip", output=output)
        self.assertEqual(labels, ["python-before-relocation", "python-after-relocation"])
        wait.assert_called_once_with(0.05)
        self.assertTrue((moved / "python.exe").is_file())
        self.assertFalse((output / "extracted").exists())

    def test_persistent_native_lock_preserves_source_and_bounds_attempts(self):
        source, destination = self.output / "source", self.output / "destination"
        python_runtime.extract_runtime(self.captured, source)
        before = python_runtime.runtime_inventory(source)
        with (
            private_directory(source),
            patch.object(python_runtime.time, "sleep") as wait,
            self.assertRaises(RuntimeError) as failure,
        ):
            python_runtime.relocate_runtime(source, destination)
        self.assertIn(failure.exception.__cause__.errno, {5, 32, 33})
        self.assertEqual(wait.call_count, 10)
        self.assertFalse(destination.exists())
        self.assertEqual(python_runtime.runtime_inventory(source), before)

    def test_replaced_source_and_occupied_destination_are_preserved(self):
        source, destination = self.output / "source", self.output / "destination"
        python_runtime.extract_runtime(self.captured, source)
        before = python_runtime.runtime_inventory(source)
        saved = self.output / "original"
        held = self.enterContext(ExitStack())
        held.enter_context(private_directory(source))

        def replace_source(_):
            held.close()
            source.rename(saved)
            create_private_directory(source)

        with (
            patch.object(python_runtime.time, "sleep", side_effect=replace_source),
            self.assertRaisesRegex(ReleaseValidationError, "changed before relocation"),
        ):
            python_runtime.relocate_runtime(source, destination)
        self.assertFalse(destination.exists())
        self.assertEqual(list(source.iterdir()), [])
        with (
            patch.object(python_runtime.time, "sleep") as wait,
            self.assertRaisesRegex(ReleaseValidationError, "destination exists"),
        ):
            python_runtime.relocate_runtime(source, saved)
        wait.assert_not_called()
        self.assertEqual(list(source.iterdir()), [])
        self.assertEqual(python_runtime.runtime_inventory(saved), before)

    def test_failed_probe_retains_materialized_files_and_rejects_replay(self):
        output = self.output / "attempt"
        with (
            patch.object(python_input, "inspect_python_input", return_value=self.captured),
            patch.object(python_runtime.commands, "run_step", side_effect=RuntimeError("probe")),
            self.assertRaisesRegex(RuntimeError, "probe"),
        ):
            python_runtime.prepare_runtime(archive=self.root / "fixture.zip", output=output)
        self.assertTrue((output / "extracted/python.exe").is_file())
        self.assertTrue(json.loads((output / "stopped.json").read_bytes())["files_retained"])
        self.assertFalse((output / "python-base.json").exists())
        with self.assertRaisesRegex(ReleaseValidationError, "fresh output"):
            python_runtime.prepare_runtime(archive=self.root / "fixture.zip", output=output)


@unittest.skipUnless(
    sys.platform == "win32" and os.environ.get("BRANESPACE_WINDOWS_PYTHON_ARCHIVE"),
    "Explicit official Windows ZIP required; no test downloads",
)
class OfficialRuntimeTests(unittest.TestCase):
    def test_official_python_runs_tk_tls_sqlite_and_compression_after_relocation(self):
        # Retain diagnostics on the disposable host even if preparation fails.
        parent = Path(tempfile.mkdtemp(prefix="brane-python-base-")).resolve()
        output = parent / "preparation"
        try:
            runtime = python_runtime.prepare_runtime(
                archive=Path(os.environ["BRANESPACE_WINDOWS_PYTHON_ARCHIVE"]),
                output=output,
            )
        except BaseException:
            for path in sorted(output.glob("*/stderr.log")):
                print(path.name, path.read_bytes()[-8192:].decode("utf-8", errors="replace"))
            print("Retained Python preparation diagnostics:", output)
            raise
        report = json.loads((output / "python-base.json").read_bytes())
        self.assertEqual(report["python"]["sha256"], python_input.SOURCE_SHA256)
        self.assertTrue(report["after"]["module_origins_inside_runtime"])
        self.assertEqual(report["after"]["python_platform"], "win-amd64")
        self.assertEqual(runtime, output / "prepared runtime")
        self.assertFalse((output / "extracted").exists())
        self.assertFalse(report["qualified"])
        self.assertFalse(report["dependency_closure_prepared"])
        print(json.dumps(report, indent=2))
