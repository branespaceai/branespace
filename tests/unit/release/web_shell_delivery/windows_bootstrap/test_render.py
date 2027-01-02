"""Owner-selected Windows bootstrap coordinates, without executing a payload."""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests.unit.release.web_shell_distribution.web_shell_fixtures import windows_edge_profile
from tools.web_shell.windows.chocolatey.render import VC_RUNTIME_MINIMUM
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

    def powershell(self, reason, *flags):
        powershell = (
            os.environ.get("BRANESPACE_TEST_POWERSHELL")
            or shutil.which("powershell.exe")
            or shutil.which("pwsh")
        )
        if not powershell:
            self.skipTest(reason)
        return [powershell, *flags, "-NoProfile", "-NonInteractive"]

    def production_selection(self, *, server_desktop):
        profile = windows_edge_profile()
        system = profile["operating_system"]
        system.update(
            kind="client", versions={"minimum": "10.0.22631", "maximum_exclusive": "11.0"}
        )
        if server_desktop:
            system["server_desktop_builds"] = [20348, 26100]
        record = json.dumps({"envelope": {"support_profile": profile}}).encode()
        archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "application.zip"
        with zipfile.ZipFile(archive, "x") as bundle:
            bundle.writestr("release/shell-compatibility.json", record)
        return {
            "production_archive": archive,
            "channel": "production",
            "compatibility_sha256": hashlib.sha256(record).hexdigest(),
            "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            "archive_bytes": archive.stat().st_size,
        }

    def test_production_installer_checks_only_selected_hosts_before_acquisition(self):
        for enabled, servers in ((False, ""), (True, "20348,26100")):
            with self.subTest(enabled=enabled):
                pins = self.selection | self.production_selection(server_desktop=enabled)
                script = render_installer(**pins)
                self.assertLessEqual(len(script.encode("ascii")), 65536)
                gate = script.index(
                    "if ($Action -eq 'Install') {\n    if (-not ('Branespace.WindowsHostV1'"
                )
                call = script.index(
                    "[Branespace.WindowsHostV1]::CheckWindows([version]'10.0.22631.0', "
                    f"[version]'11.0.0.0', [int[]]@({servers}))"
                )
                self.assertLess(script.index("::SupportedHost($ExpectedArchitecture)"), gate)
                self.assertLess(gate, call)
                self.assertLess(
                    call, script.index("$staging=[Branespace.BootstrapStagingV4]::new()")
                )
        self.assertNotIn("WindowsHostV1", render_installer(**self.selection))
        arm = self.selection | {
            "channel": "production",
            "architecture": "arm64",
            "base_url": "https://downloads.example.test/downloads/windows/production/0.1.0rc1/arm64/1",
        }
        self.assertNotIn("WindowsHostV1", render_installer(**arm))

    def test_production_host_selection_requires_the_pinned_profile(self):
        with self.assertRaisesRegex(ValueError, "production archive"):
            render_installer(**(self.selection | {"channel": "production"}))
        pins = self.selection | self.production_selection(server_desktop=True)
        with self.assertRaisesRegex(ValueError, "production archive"):
            render_installer(**(pins | {"archive_sha256": "0" * 64}))
        with self.assertRaisesRegex(ValueError, "compatibility record"):
            render_installer(**(pins | {"compatibility_sha256": "0" * 64}))

    @unittest.skipUnless(os.name == "nt", "Native Windows host required")
    def test_native_production_host_preflight(self):
        from branespace.app.runtime.web_shell import runtime_support

        host = runtime_support.current_host()
        if host.architecture != "AMD64":
            self.skipTest("Production x64 gate requires a native x64 host")
        for enabled in (False, True):
            script = render_installer(
                **(self.selection | self.production_selection(server_desktop=enabled))
            )
            # Run only the generated OS check. Never acquire or install a payload.
            start = script.index("if ($Action -eq 'Install') {")
            end = script.index("if ($Action -ne 'Uninstall'", start)
            probe = (
                "$ErrorActionPreference='Stop'\nfunction Check($Action) {\n"
                + script[start:end]
                + """
}
Check Repair
Check Uninstall
if ('Branespace.WindowsHostV1' -as [type]) {throw 'Unexpected host check during recovery'}
try {Check Install; 'allowed'} catch {
    if ($_.Exception.GetBaseException().Message -notlike 'This release requires Windows 11*') {throw}
    'blocked'
}
"""
            )
            command = base64.b64encode(probe.encode("utf-16le")).decode("ascii")
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
                capture_output=True,
                timeout=30,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            allowed = (
                host.windows_kind == "client"
                and (10, 0, 22631) <= runtime_support.version(host.os_version)[:3] < (11, 0, 0)
            ) or (
                enabled
                and host.windows_kind == "server_desktop"
                and runtime_support.server_desktop_version(host.os_version)
            )
            self.assertEqual(result.stdout.strip(), "allowed" if allowed else "blocked")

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
        powershell = self.powershell("PowerShell argument binder required", "-NoLogo")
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
            [*powershell, "-ExecutionPolicy", "Bypass", "-File", str(path)],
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
        self.assertIn("public sealed class BootstrapStagingV4 :", script)
        self.assertIn("public sealed class WindowsDownloadInputsV2 :", script)
        self.assertNotIn("# EMBEDDED_", script)
        self.assertNotIn("# RELEASE_PINS", script)
        self.assertNotIn("$PSScriptRoot", script)

    def test_interrupted_public_update_uses_original_pins_and_requires_a_choice(self):
        powershell = self.powershell("PowerShell required for the installer selection checks")
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        directory = Path("tools/web_shell/windows/delivery")
        report_source = (directory / "inspect_pending.ps1").read_text()
        version = "1.7.3"
        production = f"https://branespace.ai/downloads/windows/production/{version}/x86_64"
        signer = "c" * 64
        current_release = (
            self.selection
            | {
                "version": version,
                "channel": "production",
                "base_url": production + "/4",
                "signer_sha256": [signer],
            }
            | self.production_selection(server_desktop=True)
        )
        previous = (
            current_release
            | {
                "base_url": production + "/2",
                "signer_sha256": [signer, "d" * 64],
            }
            | self.production_selection(server_desktop=False)
        )
        (root / "previous.ps1").write_text(render_installer(**previous))
        probe = root / "install.ps1"
        script = render_installer(**current_release)
        # Exercise the generated entry point up through its native dispatch selection.
        # The Windows probe separately reads the real on-disk records. This fixture
        # supplies the same report on other OSes and never opens a package or network.
        script = script.replace(
            report_source,
            """
param($ApplicationDirectory)
if ($calls.Count) {return $settled}
return $observed
""",
        )
        platform_guard = "if ($env:OS -cne 'Windows_NT')"
        self.assertIn(platform_guard, script)
        script = script.replace(platform_guard, "if ($false)")
        begin = script.index("function Invoke-BranespacePackageTransaction {")
        end = script.index("if (!$original) {", begin)
        probe.write_text(
            script[:begin]
            + """
function Invoke-BranespacePackageTransaction {
    if ($repair -and $original -and $original.Historical) {
        $text = $previousText
        $signer = $AllowedSignerSha256[0]
        if ($case.badHeader -ceq 'duplicate') {$text += ([string][char]10 + $previousText)}
        if ($case.badHeader -ceq 'publisher') {$signer = 'd' * 64}
        $verifiedPins = Read-BranespaceOriginalPins $text $signer
        $ExpectedArchiveSha256 = $verifiedPins.Archive
        $ExpectedArchiveBytes = $verifiedPins.Bytes
        $AllowedSignerSha256 = $verifiedPins.Signers
    }
    $operation = if ($requireExistingApplication) {'Update'} else {$Action}
    $dispatch = [pscustomobject]@{Action=$operation; Id=$RepairRequestId; Url=$BaseUrl; Archive=$ExpectedArchiveSha256
        Size=$ExpectedArchiveBytes; Compatibility=$ExpectedCompatibilitySha256; Signers=$AllowedSignerSha256}
    $calls.Add($dispatch)
    if ($case.failure) {throw 'Original operation failed.'}
    [pscustomobject]@{completed=$true; operation=$Action.ToLowerInvariant(); request_id=$RepairRequestId
        version=$ExpectedVersion; architecture=$ExpectedArchitecture; application=$ApplicationDirectory}
}
"""
            + script[end:]
        )
        (root / "distribution.json").write_bytes(b"{}")
        request = "a57f1657-78db-4aeb-99e3-c1608c6b2613"
        original = {
            "RunningInstallers": 0,
            "Record": "branespace.windows_package_reservation.v1",
            "Owner": "direct",
            "Version": version,
            "Revision": 2,
            "Request": request,
            "Journal": "retain-old-tree",
            "Receipt": False,
            "RemovalHelper": False,
            "RecoveryInstaller": f"{production}/2/install.ps1",
            "RecoveryCompatibilitySha256": previous["compatibility_sha256"],
            "RecoveryDistributionSha256": hashlib.sha256(b"{}").hexdigest(),
            "RepairArguments": f"-Action Repair -RepairRequestId {request}",
            "Guidance": "Pause.",
        }
        cases = [
            ("Repair", {}, ""),
            (
                "Repair",
                {
                    "Revision": 4,
                    "RecoveryInstaller": f"{production}/4/install.ps1",
                    "RecoveryCompatibilitySha256": current_release["compatibility_sha256"],
                },
                "",
            ),
            ("Install", {}, "earlier update is paused"),
            ("Repair", {"RecoveryCompatibilitySha256": "0" * 64}, "original signed installer"),
            (
                "Repair",
                {"RecoveryInstaller": "https://example.test/other"},
                "original signed installer",
            ),
            ("Repair", {"Receipt": True}, "original signed installer"),
            ("Repair", {"RemovalHelper": True}, "original signed installer"),
            (
                "Repair",
                {"Record": "installer-running-with-reservation", "RunningInstallers": 1},
                "Pause.",
            ),
            ("Repair", {"Owner": "chocolatey", "RecoveryInstaller": None}, "could be confirmed"),
            ("Install", {"Record": "absent", "RecoveryInstaller": None, "Request": None}, ""),
        ]
        inputs = root / "cases.json"

        def case(action, changes, arguments=None, *, failure=False, running=0, bad_header=""):
            return {
                "action": action,
                "report": original | changes,
                "arguments": arguments or {},
                "failure": failure,
                "running": running,
                "badHeader": bad_header,
            }

        inputs.write_text(
            json.dumps(
                [case(action, changes) for action, changes, _ in cases]
                + [
                    case("Install", {}, {"Resume": True}),
                    case("Install", {}, {"Resume": True}, failure=True),
                    case("Install", {}, {"Resume": True}, running=1),
                    case("Install", {"RecoveryDistributionSha256": "0" * 64}, {"Resume": True}),
                    case("Repair", {}, {"RepairRequestId": "f40e852b-cf0a-4473-9a7a-287760674c48"}),
                    case("Install", {}, {"Resume": True, "PayloadDirectory": str(root)}),
                    case("Repair", {}, bad_header="duplicate"),
                    case("Repair", {}, bad_header="publisher"),
                ]
            )
        )
        driver = root / "check.ps1"
        driver.write_text("""
param($Installer,$Cases)
$ErrorActionPreference='Stop'
$previousText = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'previous.ps1'))
$outcomes = foreach ($case in (Get-Content -LiteralPath $Cases -Raw | ConvertFrom-Json)) {
    $observed = $case.report
    $settled = [pscustomobject]@{Record='absent'; RunningInstallers=$case.running}
    $calls = [Collections.Generic.List[object]]::new()
    $arguments = @{}
    foreach ($field in $case.arguments.PSObject.Properties) {$arguments[$field.Name]=$field.Value}
    $message = ''
    try { $null = & $Installer -Action $case.action -ApplicationDirectory $PSScriptRoot @arguments 6>$null }
    catch { $message = $_.Exception.Message }
    [pscustomobject]@{message=$message;calls=$calls}
}
ConvertTo-Json -InputObject @($outcomes) -Depth 6 -Compress
""")
        run = subprocess.run(
            [*powershell, "-File", str(driver), str(probe), str(inputs)],
            text=True,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        outcomes = json.loads(run.stdout.strip())
        basic, followup = outcomes[: len(cases)], outcomes[len(cases) :]
        for (action, changes, rejection), outcome in zip(cases, basic, strict=True):
            with self.subTest(action=action, changes=changes):
                if rejection:
                    self.assertIn(rejection, outcome["message"])
                else:
                    self.assertEqual("", outcome["message"])
        historical, current = (value["calls"][0] for value in basic[:2])
        self.assertEqual(historical["Id"], request)
        self.assertEqual(historical["Url"], production + "/2")
        self.assertEqual(historical["Compatibility"], original["RecoveryCompatibilitySha256"])
        self.assertEqual(historical["Archive"], previous["archive_sha256"])
        self.assertEqual(historical["Size"], previous["archive_bytes"])
        self.assertEqual(historical["Signers"], [signer])
        self.assertEqual(current["Url"], production + "/4")
        self.assertEqual(current["Archive"], current_release["archive_sha256"])
        self.assertEqual(basic[-1]["calls"][0]["Action"], "Install")
        combined, failed, busy, changed, wrong_id, offline, duplicate, wrong_publisher = followup
        self.assertEqual(combined["message"], "")
        self.assertEqual(
            [(c["Action"], c["Url"], c["Id"]) for c in combined["calls"]],
            [("Repair", production + "/2", request), ("Update", production + "/4", "")],
        )
        self.assertEqual(combined["calls"][1]["Archive"], current_release["archive_sha256"])
        for outcome, message, count in [
            (failed, "Original operation failed", 1),
            (busy, "no longer ready", 1),
            (changed, "installed release changed", 1),
            (wrong_id, "different update", 0),
            (duplicate, "does not match the recorded update", 0),
            (wrong_publisher, "allowed publisher", 0),
        ]:
            self.assertIn(message, outcome["message"])
            self.assertEqual(len(outcome["calls"]), count)
        self.assertEqual(offline["message"], "")
        self.assertEqual([c["Action"] for c in offline["calls"]], ["Repair"])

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

    def test_install_checks_system_cpp_runtime_version_before_creating_a_workspace(self):
        script = render_installer(**self.selection)
        start = script.index("if (-not ('Branespace.BootstrapStaging")
        end = script.index("if ($PayloadDirectory)", start)
        check = script[start:end]
        self.assertIn(VC_RUNTIME_MINIMUM, check)
        self.assertIn('Path.Combine(Environment.SystemDirectory, "msvcp140.dll")', check)
        self.assertLess(end, script.index("$staging=[Branespace.BootstrapStagingV4]::new()"))
        self.assertNotIn("$env:", check)

        powershell = self.powershell("PowerShell required to execute the installer prerequisite")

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
            + check.replace(
                "Environment.SystemDirectory", '@"' + str(root / "system") + '"'
            ).replace(
                "[Branespace.BootstrapStagingV4]::SupportedHost($ExpectedArchitecture)", "$true"
            )
            + """}
$fresh=Join-Path $PSScriptRoot 'new'
function ExpectBlocked($directory=$fresh) {
  try {Check 'Install' $directory; throw 'Unsuitable prerequisite incorrectly accepted.'} catch {
    if ($_.Exception.Message -notlike '*MSVCP140.dll*' -or
        -not $_.Exception.Message.Contains("https://aka.ms/vc14/vc_redist.$arch.exe")) {throw}
  }
}
$arch='x64'
ExpectBlocked
ExpectBlocked (Join-Path $PSScriptRoot 'installed')
$warning=Check 'Repair' $fresh 3>&1
if ("$warning" -notlike '*MSVCP140.dll*') {throw 'Repair did not explain the prerequisite.'}
if (Check 'Uninstall' $fresh 3>&1) {throw 'Uninstall must remain independent.'}
$dll=Join-Path $systemDirectory 'msvcp140.dll'
[IO.File]::WriteAllBytes($dll,[byte[]]::new(0))
ExpectBlocked
foreach ($version in '14.9.9999.0','14.29.30139.0','14.44.35227.9','14.44.35228.0','14.51.0.0') {
    $name='V'+$version.Replace('.','_')
    $code='[assembly:System.Reflection.AssemblyFileVersion("'+$version+'")] public class '+$name+' {}'
    $sample=Join-Path $PSScriptRoot ($name+'.dll')
    Add-Type -TypeDefinition $code -OutputAssembly $sample
    [IO.File]::Copy($sample,$dll,$true)
    foreach ($ExpectedArchitecture in 'x86_64','arm64') {
        $arch=if ($ExpectedArchitecture -eq 'arm64') {'arm64'} else {'x64'}
        if ([version]$version -lt [version]'14.44.35228.0') {
            ExpectBlocked
            ExpectBlocked (Join-Path $PSScriptRoot 'installed')
        } else {Check 'Install' $fresh}
    }
}
'PREREQUISITE_CHECKED'
"""
        )
        result = subprocess.run(
            [*powershell, "-ExecutionPolicy", "Bypass", "-File", str(probe)],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=45,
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
