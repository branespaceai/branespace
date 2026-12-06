"""Exercise build input integrity and refusal before any runtime execution."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path, PurePosixPath
from unittest.mock import Mock, patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.distribution.starter_plugins import _manifests
from tools.web_shell.windows.pipeline import inputs, native, sources

COMMIT = "a" * 40
URL = "https://files.pythonhosted.org/packages/selected.whl"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class BuildInputTests(unittest.TestCase):
    def test_published_core_wheel_uri_binds_its_release_and_filename(self):
        from tools.web_shell.windows.pipeline.sources import _wheel_source

        wheel = Path("/build/wheels/branespace-0.1.0-py3-none-any.whl")
        for tag in ("v0.1.0", "v0.1.0-hotfix.1"):
            self.assertEqual(
                _wheel_source(wheel, "0.1.0", tag),
                f"https://github.com/branespaceai/branespace/releases/download/{tag}/{wheel.name}",
            )
        self.assertEqual(_wheel_source(wheel, "0.1.0", None), wheel.as_uri())
        for tag in ("v0.1.1", "v0.1.0-hotfix.0", "v0.1.0/x"):
            with self.subTest(tag=tag), self.assertRaises(ReleaseValidationError):
                _wheel_source(wheel, "0.1.0", tag)

    def fixture(self, root, *, change=None, installation_owner="direct", revision=1):
        files = {
            "python.zip": b"python",
            "pylock.toml": b"lock",
            "windows-starter.zip": b"starter",
            "native/Branespace.exe": b"desktop",
            "native/BranespaceService.exe": b"service",
            "native/BranespaceInstaller.exe": b"installer",
            "wheels/core.whl": b"core",
        }
        if installation_owner == "chocolatey":
            files[inputs.NUGET_INPUT] = b"fixed verifier"
        record = {
            "qualified": False,
            "installation_owner": installation_owner,
            "revision": revision,
            "core_commit": COMMIT,
            "plugins_commit": "b" * 40,
            "starter_sha256": sha(b"starter"),
            "core_wheel": "core.whl",
            "files": {name: sha(raw) for name, raw in files.items()},
        }
        if change:
            change(files, record)
        archive = root / "inputs.zip"
        with zipfile.ZipFile(archive, "x") as bundle:
            for name, raw in files.items():
                bundle.writestr(name, raw)
            bundle.writestr("inputs.json", json.dumps(record))
        return archive, inputs.digest(archive), files, record

    def test_exact_archive_is_captured_without_creating_runtime_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive, digest, files, record = self.fixture(root)
            self.assertEqual(native.capture_inputs(archive, digest, COMMIT), (files, record))
            self.assertEqual(list(root.iterdir()), [archive])

    def test_changed_archive_or_source_refuses_before_zip_or_runtime_use(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive, digest, _files, _record = self.fixture(root)
            with self.assertRaises(ReleaseValidationError):
                native.capture_inputs(archive, digest, "c" * 40)
            archive.write_bytes(archive.read_bytes() + b"changed")
            with patch.object(native.zipfile, "ZipFile") as reader:
                with self.assertRaises(ReleaseValidationError):
                    native.capture_inputs(archive, digest, COMMIT)
                reader.assert_not_called()

    def test_changed_payload_omission_extra_file_or_qualification_claim_refuses(self):
        changes = (
            lambda files, record: files.update({"wheels/core.whl": b"changed"}),
            lambda files, record: files.pop("native/Branespace.exe"),
            lambda files, record: files.update({"unselected.ps1": b"code"}),
            lambda files, record: record.update({"qualified": True}),
        )
        for change in changes:
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                archive, digest, _, _ = self.fixture(Path(temporary), change=change)
                with self.assertRaises(ReleaseValidationError):
                    native.capture_inputs(archive, digest, COMMIT)

    def test_large_expansion_refuses_before_reading_payloads(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive, digest, _, _ = self.fixture(Path(temporary))
            with (
                patch.object(native.tree, "MAX_TREE_BYTES", 10),
                patch.object(zipfile.ZipFile, "read") as read,
            ):
                with self.assertRaises(ReleaseValidationError):
                    native.capture_inputs(archive, digest, COMMIT)
                read.assert_not_called()

    def test_archive_paths_cannot_escape_fresh_destination(self):
        def change(files, record):
            files["../escaped"] = b"outside"
            record["files"]["../escaped"] = sha(b"outside")

        with tempfile.TemporaryDirectory() as temporary:
            archive, digest, _, _ = self.fixture(Path(temporary), change=change)
            with self.assertRaises(ReleaseValidationError):
                native.capture_inputs(archive, digest, COMMIT)
            self.assertFalse((Path(temporary).parent / "escaped").exists())

    def test_download_checks_bytes_and_preserves_mismatch_without_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "input.whl"
            with patch.object(inputs.urllib.request, "build_opener") as factory:
                factory.return_value.open.return_value = io.BytesIO(b"changed")
                with self.assertRaises(ReleaseValidationError):
                    inputs.download(URL, sha(b"selected"), path)
                self.assertEqual(path.read_bytes(), b"changed")
                factory.return_value.open.assert_called_once()

    def test_existing_download_is_not_opened_overwritten_or_contacted_again(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "input.whl"
            path.write_bytes(b"retained")
            with patch.object(inputs.urllib.request, "build_opener") as factory:
                with self.assertRaises(FileExistsError):
                    inputs.download(URL, sha(b"selected"), path)
                factory.assert_not_called()
            self.assertEqual(path.read_bytes(), b"retained")

    def test_download_refuses_credentials_redirects_and_unselected_hosts(self):
        for url in (
            "http://files.pythonhosted.org/packages/a",
            "https://user@files.pythonhosted.org/packages/a",
            URL + "?token=value",
            "https://example.org/packages/a",
            URL + "#fragment",
        ):
            with self.subTest(url=url), self.assertRaises(ReleaseValidationError):
                inputs.public_url(url)
        with self.assertRaises(ReleaseValidationError):
            inputs._NoRedirect().redirect_request(None, None, 302, None, None, URL)

    def test_native_source_change_requires_new_signed_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "tools/web_shell/windows/example.c"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"line\r\n")
            (root / "native-inputs.json").write_text(
                json.dumps({"sources_lf_sha256": {"example.c": sha(b"line\n")}})
            )
            with patch.object(inputs, "HERE", root):
                inputs.native_selection(root)
                source.write_bytes(b"changed\r\n")
                with self.assertRaises(ReleaseValidationError):
                    inputs.native_selection(root)

    def test_native_icon_must_match_the_selected_bytes_including_crlf(self):
        name = "launchers/Branespace.ico"
        original = (inputs.HERE.parent / name).read_bytes()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            icon = root / "tools/web_shell/windows" / name
            icon.parent.mkdir(parents=True)
            icon.write_bytes(original)
            (root / "native-inputs.json").write_text(
                json.dumps({"sources_lf_sha256": {name: sha(original)}})
            )
            with patch.object(inputs, "HERE", root):
                inputs.native_selection(root)
                icon.write_bytes(original.replace(b"\r\n", b"\n", 1))
                with self.assertRaises(ReleaseValidationError):
                    inputs.native_selection(root)

    def test_selected_signed_image_cannot_be_replaced_by_another_valid_image(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            entries = {"Branespace.exe": {"bytes": 4, "sha256": sha(b"good")}}
            value = {
                "schema": "branespace.windows_signed_entries.v1",
                "qualified": False,
                "publication_eligible": False,
                "source_revision": COMMIT,
                "signer_sha256": "d" * 64,
                "entries": entries,
            }
            artifact = root / "branespace-application-signing/signed-native"
            artifact.mkdir(parents=True)
            (artifact / "native-inputs.json").write_text(json.dumps(value))
            (artifact / "Branespace.exe").write_bytes(b"evil")
            with (
                patch.object(inputs, "native_selection", return_value=value),
                self.assertRaises(ReleaseValidationError),
            ):
                inputs.native_images(root, root)

    def test_failed_build_command_retains_actual_child_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root / "build.log"
            with self.assertRaises(ReleaseValidationError):
                sources.command(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        "-c",
                        "import sys; print('phase reached', flush=True); sys.exit(3)",
                    ],
                    cwd=root,
                    report=report,
                )
            self.assertEqual(report.read_text().strip(), "phase reached")

    def test_existing_command_log_prevents_reexecution(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root / "build.log"
            report.write_text("prior attempt")
            marker = root / "executed"
            with self.assertRaises(FileExistsError):
                sources.command(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        "-c",
                        "from pathlib import Path; Path('executed').touch()",
                    ],
                    cwd=root,
                    report=report,
                )
            self.assertEqual(report.read_text(), "prior attempt")
            self.assertFalse(marker.exists())

    def test_source_selection_reaches_nested_windows_manifest_exactly_once(self):
        windows = PurePosixPath(
            "agentic_computer_resource_local/plugins/provider.computer.local_windows/plugin.json"
        )
        files = {windows, PurePosixPath("provider.openai/plugin.json")}
        root = Path("/selected-plugins")
        selected = sources._starter_sources(Path("/selected-core"), COMMIT, root, "b" * 40)
        observed = [
            manifest
            for source in selected
            if source.root == root
            for manifest in _manifests(source, files)
        ]
        self.assertEqual(observed.count(windows), 1)
        self.assertEqual(observed.count(PurePosixPath("provider.openai/plugin.json")), 1)


class BuilderSystemToolTests(unittest.TestCase):
    def test_native_verifier_respects_configured_policy_and_allows_a_local_script_on_clean_windows(
        self,
    ):
        workspace = Path("private-build")
        base = ["powershell.exe", "-NoProfile", "-NonInteractive"]
        for output, expected in (
            (b"DEFAULT\r\n", base + ["-ExecutionPolicy", "RemoteSigned"]),
            (b"CONFIGURED\r\n", base),
            (b"", None),
        ):
            with (
                self.subTest(policy=output),
                patch.object(native, "_powershell", return_value=Path("powershell.exe")),
                patch.object(native.commands, "run_step", return_value=output) as inspect,
            ):
                if expected is None:
                    with self.assertRaises(ReleaseValidationError):
                        native._verifier_command(workspace)
                else:
                    self.assertEqual(native._verifier_command(workspace), expected)
                command = inspect.call_args.args[0]
                self.assertEqual(command[:4], [*base, "-Command"])
                self.assertIn("Get-ExecutionPolicy -List", command[4])
                self.assertNotIn("Set-ExecutionPolicy", command[4])
                self.assertEqual(inspect.call_args.kwargs["workspace"], workspace)

    def test_powershell_uses_os_directory_without_desktop_or_environment_authority(self):
        kernel = Mock()

        def system_directory(value, _capacity):
            value.value = r"C:\Windows\System32"
            return len(value.value)

        kernel.GetSystemDirectoryW.side_effect = system_directory
        with (
            patch.object(native.c, "WinDLL", return_value=kernel, create=True) as library,
            patch.dict(os.environ, {"SYSTEMROOT": r"D:\untrusted", "PATH": r"D:\untrusted"}),
        ):
            selected = native._powershell()
        self.assertEqual(
            str(selected), r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        )
        library.assert_called_once_with("kernel32", use_last_error=True)

    def test_system_directory_failure_does_not_fall_back_to_environment(self):
        for status, spelling in ((0, ""), (32768, ""), (6, "System")):
            with self.subTest(status=status, spelling=spelling):
                kernel = Mock()

                def system_directory(value, _capacity, spelling=spelling, status=status):
                    value.value = spelling
                    return status

                kernel.GetSystemDirectoryW.side_effect = system_directory
                with (
                    patch.object(native.c, "WinDLL", return_value=kernel, create=True),
                    self.assertRaises(ReleaseValidationError),
                ):
                    native._powershell()

    def test_shared_start_menu_sources_and_arm64_patch_stay_wired_into_installer_build(self):
        import subprocess

        from tools.web_shell.windows.preparation import tree

        windows_root = inputs.HERE.parent
        for rel in ("removal/start_menu.h", "removal/start_menu.c"):
            self.assertTrue((windows_root / rel).is_file(), rel)
        installer_ps1 = (windows_root / "preparation/installer.ps1").read_text(encoding="utf-8")
        self.assertIn("'removal/start_menu.c'", installer_ps1)
        self.assertIn("'removal/start_menu.h'", installer_ps1)
        self.assertIn("ole32.lib", installer_ps1)
        for rel, symbols in (
            ("installation/candidate.c", ("bw_start_menu_preflight", "bw_start_menu_publish")),
            (
                "installation/owner_group.c",
                ("bw_start_menu_preflight(application)", "bw_start_menu_publish(g->application)"),
            ),
            ("removal/files.c", ("bw_start_menu_remove",)),
            (
                "removal/start_menu.c",
                (
                    "start_menu_account_delete_sid",
                    "IShellLinkW_SetWorkingDirectory(link, canonical_app)",
                    "IShellLinkW_GetWorkingDirectory",
                ),
            ),
        ):
            source = (windows_root / rel).read_text(encoding="utf-8")
            for symbol in symbols:
                self.assertIn(symbol, source)

        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary) / "stage"
            stage.mkdir()
            for folder in ("custody", "installation", "launchers", "removal"):
                for path in (windows_root / folder).rglob("*"):
                    if path.is_file() and path.name != "README.md":
                        relative = path.relative_to(windows_root).as_posix()
                        destination = stage / relative
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes(
                            tree.native_source_bytes(relative, path.read_bytes())
                        )
            script = stage / "preparation/installer.ps1"
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_bytes(
                tree.native_source_bytes(
                    "preparation/installer.ps1",
                    (windows_root / "preparation/installer.ps1").read_bytes(),
                )
            )
            patch_bytes = (windows_root / "arm64/native.patch").read_bytes()
            applied = subprocess.run(
                ["git", "apply", "--no-index", "--whitespace=error", "-"],
                input=patch_bytes,
                cwd=stage,
                capture_output=True,
                timeout=15,
            )
            self.assertEqual(applied.returncode, 0, applied.stderr.decode("utf-8", "replace"))
