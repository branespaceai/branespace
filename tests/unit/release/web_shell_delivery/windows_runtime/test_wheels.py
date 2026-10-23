"""Pip output must match the selected wheels before it becomes executable input."""

import base64
import csv
import hashlib
import io
import unittest

from tests.unit.release.foundation.test_python_environment import _demo_wheel_bytes, _locked_wheel
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import tree, wheels


def installed_files(*, wrapper=True):
    wheel = _locked_wheel("demo", "1.0", _demo_wheel_bytes())
    dist, payloads = wheels.wheel_payloads({"demo": wheel})["demo"]
    files = {**payloads, f"{dist}/INSTALLER": b"pip\n", f"{dist}/REQUESTED": b""}
    if wrapper:
        files["bin/demo.exe"] = b"MZ disposable generated wrapper"
    record = f"{dist}/RECORD"
    refresh_record(files, record)
    return wheel, files, record


def refresh_record(files, record):
    rows = []
    for path, raw in sorted(files.items()):
        if path == record:
            continue
        digest = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()
        name = "../../" + path if path.startswith("bin/") else path
        rows.append((name, "sha256=" + digest, str(len(raw))))
    rows.append((record, "", ""))
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(rows)
    files[record] = stream.getvalue().encode()


def with_directories(files):
    return {**files, **{name: None for name in tree.tree_paths(files)}}


class WindowsWheelOutputTests(unittest.TestCase):
    def test_exact_payloads_and_empty_marker_survive_while_owned_wrappers_are_removed(self):
        wheel, files, record = installed_files()
        result = wheels.verify_installation(with_directories(files), {"demo": wheel})
        self.assertEqual(result["demo/__init__.py"], b"VALUE = 'locked'\n")
        self.assertEqual(result["demo-1.0.dist-info/REQUESTED"], b"")
        self.assertNotIn("bin/demo.exe", result)
        self.assertNotIn(b"../../bin", result[record])
        self.assertEqual(
            wheels.verify_installation(with_directories(result), {"demo": wheel}), result
        )

    def test_changed_payload_is_rejected_even_with_matching_recomputed_record(self):
        wheel, files, record = installed_files()
        files["demo/__init__.py"] = b"unselected runtime code"
        refresh_record(files, record)
        with self.assertRaisesRegex(ReleaseValidationError, "locked wheel"):
            wheels.verify_installation(with_directories(files), {"demo": wheel})

    def test_extra_missing_or_unowned_payload_and_directory_are_rejected(self):
        for case in ("extra", "missing", "unowned", "directory", "record"):
            wheel, files, record = installed_files()
            if case in {"extra", "unowned"}:
                files["foreign.py"] = b"foreign"
                if case == "extra":
                    refresh_record(files, record)
            elif case == "missing":
                del files["demo/__init__.py"]
            elif case == "record":
                files[record] = files[record].replace(b"sha256=", b"sha512=", 1)
            captured = with_directories(files)
            if case == "directory":
                captured["empty-unclaimed"] = None
            with self.subTest(case=case), self.assertRaises(ReleaseValidationError):
                wheels.verify_installation(captured, {"demo": wheel})

    def test_external_record_paths_cannot_claim_an_arbitrary_file(self):
        for path in (
            b"../bin/demo.exe",
            b"../../../bin/demo.exe",
            b"../../bin/sub/demo.exe",
            b"C:/demo.exe",
        ):
            wheel, files, record = installed_files()
            files[record] = files[record].replace(b"../../bin/demo.exe", path)
            with self.subTest(path=path), self.assertRaises(ReleaseValidationError):
                wheels.verify_installation(with_directories(files), {"demo": wheel})

    def test_startup_overrides_and_case_aliases_are_rejected_before_installation(self):
        for name in (
            "sitecustomize.py",
            "nested/hidden.pth",
            "demo/extra.pyc",
            "Demo/other.py",
            "bin/data.exe",
        ):
            wheel = _locked_wheel("demo", "1.0", _demo_wheel_bytes(extra_payloads={name: b"code"}))
            with self.subTest(path=name), self.assertRaises(ReleaseValidationError):
                wheels.wheel_payloads({"demo": wheel})

    def test_direct_script_payloads_are_rejected_before_installation(self):
        wheel = _locked_wheel(
            "demo", "1.0", _demo_wheel_bytes(script_payloads={"standalone": b"script"})
        )
        with self.assertRaisesRegex(ReleaseValidationError, "standalone"):
            wheels.wheel_payloads({"demo": wheel})

    def test_tree_path_aliases_collisions_and_bounds_precede_native_writes(self):
        for value in (
            {"dir/a": b"", "DIR/b": b""},
            {"dir": b"", "dir/a": b""},
            {"a:stream": b""},
            {"nul.txt": b""},
        ):
            with self.subTest(value=value), self.assertRaises(ReleaseValidationError):
                tree.tree_paths(value)
