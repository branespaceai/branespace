"""Windows assembly binds prepared bytes before any selected interpreter executes."""

import copy
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.web_shell.installed_core import canonical_json_bytes, sha256
from branespace.app.runtime.web_shell.runtime_support import RuntimeHost
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.artifact.desktop_release_inputs import create_desktop_release_inputs
from tools.web_shell.windows.preparation import application_bundle as assembly
from tools.web_shell.windows.preparation import starter, tree

from .test_python_input import image


def prepared_fixture(architecture="x86_64"):
    native = image(0xAA64 if architecture == "arm64" else 0x8664)
    contents = {
        "runtime/python.exe": native + b" selected Python",
        "runtime/pythonw.exe": native + b" windowed Python",
        "runtime/branespace-ca.d": None,
        "bin/Branespace.exe": native + b" desktop",
        "bin/BranespaceService.exe": native + b" service",
        "desktop/desktop_ui.py": b"fixed desktop entry",
        "desktop/desktop_text.json": b"{}",
        "desktop/branespace.png": b"fixture artwork",
        "plugins/runtimes/windows/plugin.json": b'{"id":"fixture"}',
        "plugin-licenses/windows/LICENSE": b"license",
    }
    sources = {
        name: raw
        for name, raw in contents.items()
        if name.startswith(("plugins/", "plugin-licenses/"))
    }
    inventory = {
        "schema": "branespace.desktop_starter_inventory.v1",
        "release_qualified": False,
        "plugins": {starter.WINDOWS_COMPUTER_PLUGIN: {}},
        "files": {
            name: {"sha256": sha256(raw), "size": len(raw), "executable": False}
            for name, raw in sources.items()
        },
    }
    contents[starter.INVENTORY] = canonical_json_bytes(inventory)
    core_wheel, lock = b"exact Core wheel", b"exact dependency lock"
    record = {
        "schema": "branespace.desktop_runtime_preparation.v1",
        "release_qualified": False,
        "publication_eligible": False,
        "architecture": architecture,
        "dependency_lock_sha256": hashlib.sha256(lock).hexdigest(),
        "starter_inventory_sha256": hashlib.sha256(contents[starter.INVENTORY]).hexdigest(),
        "packages": {
            "branespace": {"version": "0.1.0rc1", "sha256": hashlib.sha256(core_wheel).hexdigest()}
        },
        "files": tree.inventory(
            {
                name.removeprefix("runtime/"): raw
                for name, raw in contents.items()
                if name.startswith("runtime/")
            }
        ),
        "launchers": tree.inventory(
            {
                name.removeprefix("bin/"): raw
                for name, raw in contents.items()
                if name.startswith("bin/")
            }
        ),
        "desktop": {
            "desktop_source_sha256": hashlib.sha256(contents["desktop/desktop_ui.py"]).hexdigest(),
            "desktop_icon_sha256": hashlib.sha256(contents["desktop/branespace.png"]).hexdigest(),
            "desktop_text_sha256": hashlib.sha256(
                contents["desktop/desktop_text.json"]
            ).hexdigest(),
        },
    }
    contents["desktop/preparation.json"] = canonical_json_bytes(record["desktop"])
    contents["runtime/desktop-runtime.json"] = canonical_json_bytes(record)
    core_inputs = create_desktop_release_inputs(
        core_commit="a" * 40,
        core_wheel=core_wheel,
        dependency_lock=lock,
        preparation=contents["runtime/desktop-runtime.json"],
        starter_inventory=contents[starter.INVENTORY],
        observed_host=RuntimeHost(
            "windows", "10.0.26100", architecture, "CPython", "3.14.8", windows_kind="server"
        ),
    )
    shell, contract = b"selected Shell", b"integration contract"
    release = {
        "core.whl": core_wheel,
        "compatibility-lock.json": core_inputs,
        "shell.tar.gz": shell,
        "integration-contract.md": contract,
    }
    release["shell-compatibility.json"] = canonical_json_bytes(
        {
            "schema_id": "branespace.web_shell_compatibility.v2",
            "core": {"compatibility_lock_sha256": sha256(core_inputs)},
            "shell": {"artifact": {"archive_sha256": sha256(shell)}},
            "integration_contract": {"sha256": sha256(contract)},
        }
    )
    return contents, release


class ApplicationAssemblyTests(unittest.TestCase):
    def test_arm_release_reopens_its_native_python_launchers_and_lock(self):
        contents, release = prepared_fixture("arm64")
        assembly.validate_prepared_release(contents, release, architecture="arm64")
        with self.assertRaises(ReleaseValidationError):
            assembly.validate_prepared_release(contents, release, architecture="x86_64")
        _x64, wrong_release = prepared_fixture("x86_64")
        with self.assertRaises(ReleaseValidationError):
            assembly.validate_prepared_release(contents, wrong_release, architecture="arm64")

    def test_exact_preparation_and_release_are_accepted_without_mutation(self):
        contents, release = prepared_fixture()
        original = copy.deepcopy((contents, release))
        assembly.validate_prepared_release(contents, release)
        self.assertEqual((contents, release), original)
        self.assertIn("runtime/branespace-ca.d", contents)

    def test_changed_runtime_launchers_desktop_and_plugin_sources_are_refused(self):
        contents, release = prepared_fixture()
        for name in (
            "runtime/python.exe",
            "runtime/branespace-ca.d",
            "bin/Branespace.exe",
            "desktop/desktop_ui.py",
            "desktop/branespace.png",
            "plugins/runtimes/windows/plugin.json",
            "plugin-licenses/windows/LICENSE",
        ):
            changed = dict(contents)
            changed[name] = b"changed bytes"
            with self.subTest(name=name), self.assertRaises(ReleaseValidationError):
                assembly.validate_prepared_release(changed, release)
        changed = {name: raw for name, raw in contents.items() if name != "runtime/branespace-ca.d"}
        with self.assertRaises(ReleaseValidationError):
            assembly.validate_prepared_release(changed, release)

    def test_self_consistent_substituted_runtime_cannot_rewrite_selected_release(self):
        contents, release = prepared_fixture()
        changed = dict(contents)
        changed["runtime/python.exe"] += b"substituted interpreter"
        preparation = json.loads(changed["runtime/desktop-runtime.json"])
        preparation["files"]["python.exe"] = tree.inventory(
            {"python.exe": changed["runtime/python.exe"]}
        )["python.exe"]
        changed["runtime/desktop-runtime.json"] = canonical_json_bytes(preparation)
        assembly.validate_prepared_contents(changed)  # Its internal hashes agree.
        with self.assertRaisesRegex(ReleaseValidationError, "selected release"):
            assembly.validate_prepared_release(changed, release)

    def test_extra_plugin_sources_or_previously_assembled_inputs_are_refused(self):
        contents, release = prepared_fixture()
        for name in (
            "plugins/runtimes/windows/extra.py",
            "bin/unprepared.exe",
            "desktop/extra.py",
            "unprepared.py",
            "release/old.json",
            "desktop.json",
            "distribution.json",
            "desktop/update.ps1",
            "application-assembly.json",
        ):
            with self.subTest(name=name), self.assertRaises(ReleaseValidationError):
                assembly.validate_prepared_release({**contents, name: b"extra"}, release)

    def test_mixed_release_files_are_refused_before_interpreter_verification(self):
        contents, release = prepared_fixture()
        for name in (
            "core.whl",
            "compatibility-lock.json",
            "shell.tar.gz",
            "integration-contract.md",
        ):
            with self.subTest(name=name), self.assertRaises(ReleaseValidationError):
                assembly.validate_prepared_release(
                    contents, {**release, name: release[name] + b" "}
                )

    def test_capture_requires_the_explicit_compatibility_digest(self):
        _, release = prepared_fixture()
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            for name, content in release.items():
                (root / name).write_bytes(content)
            digest = sha256(release["shell-compatibility.json"])
            self.assertEqual(assembly.capture_release_inputs(root, digest), release)
            with self.assertRaises(ReleaseValidationError):
                assembly.capture_release_inputs(root, "sha256:" + "0" * 64)
            self.assertEqual({path.name: path.read_bytes() for path in root.iterdir()}, release)

    def test_build_verifier_checks_bundle_and_release_without_desktop_identity(self):
        from branespace.app.runtime.desktop import application, selection
        from branespace.app.runtime.web_shell import release_custody

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            app, home = root / "app", root / "assembled-release-unused-instance"
            fields = {
                key: app / "release" / name for key, name in application.RELEASE_FILES.items()
            }
            fields["expected_compatibility_record_sha256"] = "sha256:" + "a" * 64

            def bundled_probe(command, **_):
                self.assertEqual(command[1:4], ["-I", "-B", "-c"])
                output = io.StringIO()
                with patch("sys.argv", ["-c", *command[5:]]), redirect_stdout(output):
                    exec(command[4], {})
                return output.getvalue().encode()

            with (
                patch.object(assembly.commands, "run_step", side_effect=bundled_probe),
                patch.object(
                    application, "app_spec", return_value=SimpleNamespace(**fields)
                ) as spec,
                patch.object(release_custody, "verify_web_shell_release") as verify,
                patch.object(
                    selection, "paths_for", side_effect=AssertionError("desktop identity")
                ),
            ):
                assembly.verify_application(app, root, "assembled-release")
                spec.assert_called_once_with(app, home)
                verify.assert_called_once_with(**fields)
                self.assertFalse(home.exists())
                verify.side_effect = ValueError("changed release")
                with self.assertRaisesRegex(ValueError, "changed release"):
                    assembly.verify_application(app, root, "assembled-release")

    def test_verification_cannot_claim_success_after_creating_an_instance(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()

            def unexpected_initialization(command, **_):
                Path(command[-1]).mkdir()
                return b'{"state":"verified"}'

            with (
                patch.object(assembly.commands, "run_step", side_effect=unexpected_initialization),
                self.assertRaisesRegex(ReleaseValidationError, "without creating an instance"),
            ):
                assembly.verify_application(root / "app", root, "assembled-release")
            self.assertTrue((root / "assembled-release-unused-instance").is_dir())


if __name__ == "__main__":
    unittest.main()
