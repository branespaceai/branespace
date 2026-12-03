"""Owner-selected Windows bootstrap coordinates, without executing a payload."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.web_shell.windows.delivery.render import render_installer


class WindowsBootstrapRenderingTests(unittest.TestCase):
    def setUp(self):
        self.selection = dict(
            channel="staging",
            base_url="https://downloads.example.test/releases/0.1.0rc1/windows-x86_64",
            version="0.1.0rc1",
            architecture="x86_64",
            compatibility_sha256="a" * 64,
            archive_sha256="b" * 64,
            archive_bytes=3 * 1024**3,
            signer_sha256=["c" * 64, "d" * 64],
        )

    def test_native_updater_fixture_preserves_executables_larger_than_service_records(self):
        from tests.unit.release.web_shell_delivery.windows_bootstrap.update_fixture import prepare

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = root / "source"
        source.mkdir()
        raw = b"MZ" + b"inert" * 32768
        (source / "BranespaceInstaller.exe").write_bytes(raw)
        manifest = prepare(root / "old", source, "https://localhost:54443", "a" * 64, "0.0.1", 1)
        self.assertEqual(manifest["installer_bytes"], len(raw))
        self.assertEqual((root / "old/content/bin/Branespace.exe").read_bytes(), raw)
        self.assertLess((root / "old/content/desktop/update.ps1").stat().st_size, 64 * 1024)

    def test_named_verifier_arguments_survive_a_typed_update_selection_parameter(self):
        powershell = (
            os.environ.get("BRANESPACE_TEST_POWERSHELL")
            or shutil.which("powershell.exe")
            or shutil.which("pwsh")
        )
        if not powershell:
            self.skipTest("PowerShell argument binder required")
        script = render_installer(**self.selection)
        verification = re.search(
            r"(\$\w+=@\{Directory=\$workspace;.*?)(?=\s+\$scope=)", script, re.S
        ).group(1)
        probe = (
            """param([string]$Selection='closed-inert-update-selection')
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$workspace='inert';$ExpectedVersion='0.1.0rc1';$ExpectedArchitecture='x86_64'
$ExpectedCompatibilitySha256='a'*64;$ExpectedArchiveSha256='b'*64
[long]$ExpectedArchiveBytes=3221225472;$AllowedSignerSha256=@('c'*64);$uninstall=$false
function Get-BranespaceVerifiedPayload {
    param([string]$Directory,[string]$ExpectedVersion,[ValidateSet('x86_64')][string]$ExpectedArchitecture,
        [string]$ExpectedCompatibilitySha256,[string]$ExpectedArchiveSha256,[long]$ExpectedArchiveBytes,
        [string[]]$AllowedSignerSha256,[bool]$RetainInputs,[bool]$InstallerOnly)
    if ($Directory -cne 'inert' -or $ExpectedVersion -cne '0.1.0rc1' -or
        $ExpectedCompatibilitySha256 -cne ('a'*64) -or $ExpectedArchiveSha256 -cne ('b'*64) -or
        $ExpectedArchiveBytes -ne 3221225472 -or $AllowedSignerSha256.Count -ne 1 -or
        $AllowedSignerSha256[0] -cne ('c'*64) -or -not $RetainInputs -or $InstallerOnly) {
        throw 'Verifier inputs changed.'
    }
    return 'VERIFIER_INPUTS_BOUND'
}
"""
            + verification
            + "\nif ($verified -cne 'VERIFIER_INPUTS_BOUND') {exit 1}\n$verified\n"
        )
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "binder.ps1"
        path.write_text(probe)
        result = subprocess.run(
            [
                powershell,
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), "VERIFIER_INPUTS_BOUND")

    def test_output_is_self_contained_and_preserves_large_exact_coordinates(self):
        script = render_installer(**self.selection)
        self.assertIn("[long]$ExpectedArchiveBytes=3221225472", script)
        self.assertIn("$AllowedSignerSha256=@('" + "c" * 64 + "','" + "d" * 64 + "')", script)
        self.assertIn("public sealed class BootstrapStaging", script)
        self.assertIn("public sealed class WindowsDownloadInputs", script)
        self.assertNotIn("# EMBEDDED_", script)
        self.assertNotIn("# RELEASE_PINS", script)
        self.assertNotIn("$PSScriptRoot", script)

    def test_arm64_installer_requires_the_immutable_architecture_and_version_path(self):
        prefix = "https://downloads.example.test/downloads/windows/staging/0.1.0rc1"
        selected = self.selection | {"architecture": "arm64", "base_url": prefix + "/arm64/1"}
        script = render_installer(**selected)
        self.assertIn("$ExpectedArchitecture='arm64'", script)
        self.assertIn("::SupportedHost($ExpectedArchitecture)", script)
        self.assertIn("::IsExecutableFor($installerStream,$ExpectedArchitecture)", script)
        for path in ("/x86_64/1", "/arm64/0", "/arm64/2/chocolatey", "/arm64/latest"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "immutable"):
                render_installer(**(selected | {"base_url": prefix + path}))
        with self.assertRaisesRegex(ValueError, "immutable"):
            render_installer(**(selected | {"channel": "production"}))

    def test_first_install_guides_missing_cpp_runtime_before_creating_a_workspace(self):
        script = render_installer(**self.selection)
        start = script.index("if ($Action -eq 'Install' -and")
        end = script.index("if ($PayloadDirectory)", start)
        check = script[start:end]
        system_directory = "[Environment]::SystemDirectory"
        self.assertIn(f"[IO.Path]::Combine({system_directory},'msvcp140.dll')", check)
        self.assertLess(end, script.index("$staging=[Branespace.BootstrapStaging]::new()"))
        self.assertNotIn("$env:", check)

        powershell = (
            os.environ.get("BRANESPACE_TEST_POWERSHELL")
            or shutil.which("powershell.exe")
            or shutil.which("pwsh")
        )
        if not powershell:
            self.skipTest("PowerShell required to execute the installer prerequisite")

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "system").mkdir()
        (root / "installed").mkdir()
        # A loose DLL in the working directory cannot satisfy a system prerequisite.
        (root / "msvcp140.dll").touch()
        probe = root / "prerequisite.ps1"
        probe.write_text(
            "Set-StrictMode -Version Latest\n$ErrorActionPreference='Stop'\n"
            "$systemDirectory=Join-Path $PSScriptRoot 'system';$ExpectedArchitecture='x86_64'\n"
            "function Check([string]$Action,[string]$ApplicationDirectory) {\n"
            + check.replace(system_directory, "$systemDirectory")
            + """}
$fresh=Join-Path $PSScriptRoot 'new'
try {Check 'Install' $fresh; throw 'Missing prerequisite incorrectly accepted.'} catch {
    if ($_.Exception.Message -notlike '*MSVCP140.dll*' -or
        -not $_.Exception.Message.Contains('https://aka.ms/vc14/vc_redist.x64.exe')) {throw}
}
Check 'Repair' $fresh
Check 'Uninstall' $fresh
Check 'Install' (Join-Path $PSScriptRoot 'installed')
[IO.File]::WriteAllBytes((Join-Path $systemDirectory 'msvcp140.dll'),[byte[]]::new(0))
Check 'Install' $fresh
'PREREQUISITE_CHECKED'
"""
        )
        result = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(probe),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(result.stdout.strip(), "PREREQUISITE_CHECKED")

    def test_untrusted_url_components_cannot_become_powershell_or_another_protocol(self):
        for url in (
            "http://downloads.example.test/release",
            "https://user:password@downloads.example.test/release",
            "https://downloads.example.test/release?token=value",
            "https://downloads.example.test/release#fragment",
            "https://downloads.example.test/../release",
            "https://downloads.example.test/release/",
            "https://downloads.example.test/a'; Write-Host injected; '",
            "https://downloads.example.test:65536/release",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                render_installer(**(self.selection | {"base_url": url}))

    def test_explicit_private_https_port_is_preserved(self):
        url = "https://localhost:49217/releases/0.1.0rc1"
        self.assertIn(
            "$BaseUrl='" + url + "'", render_installer(**(self.selection | {"base_url": url}))
        )

    def test_incomplete_or_ambiguous_coordinates_are_rejected(self):
        for changes in (
            {"version": "latest"},
            {"version": "0.1.0';exit"},
            {"channel": "latest"},
            {"architecture": "any"},
            {"compatibility_sha256": "A" * 64},
            {"archive_sha256": "b" * 63},
            {"archive_bytes": 0},
            {"archive_bytes": True},
            {"archive_bytes": 2**63},
            {"signer_sha256": []},
            {"signer_sha256": ["c" * 64] * 2},
            {"signer_sha256": ["signed publisher"]},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                render_installer(**(self.selection | changes))


if __name__ == "__main__":
    unittest.main()
