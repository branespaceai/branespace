"""Native signing admission and partial-set refusal without remote effects."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

SOURCE = (
    Path(__file__).resolve().parents[5] / "tools/web_shell/windows/signing/application_inputs.ps1"
)

_SETUP = r"""Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
. '__SOURCE__'
$work=Join-Path ([IO.Path]::GetTempPath()) ('brane-native-signing-'+[Guid]::NewGuid())
$null=New-Item -ItemType Directory -Path $work
$env:GITHUB_SHA='a'*40
$pin='b'*64
$script:report=@{checks=@();signature_requests=0;scan_requests=0;signing_outcome='not_attempted'}
"""

_CAPTURE = r"""$inputDirectory=Join-Path $work 'inputs'
$null=New-Item -ItemType Directory -Path $inputDirectory
function Get-AuthenticodeSignature {param([string]$LiteralPath)
    @{Status=$(if($case -eq 'signed'){'Valid'}else{'NotSigned'})}
}
function PutNumber([byte[]]$bytes,[int]$at,$number) {
    [BitConverter]::GetBytes($number).CopyTo($bytes,$at)
}
foreach($name in @('Branespace.exe','BranespaceService.exe','BranespaceInstaller.exe')) {
    $image=[byte[]]::new(512)
    PutNumber $image 0 ([uint16]0x5a4d);PutNumber $image 60 ([int]128)
    PutNumber $image 128 ([int]0x4550);PutNumber $image 132 ([uint16]0x8664)
    PutNumber $image 152 ([uint16]0x20b);PutNumber $image 222 ([uint16]0x4160)
    PutNumber $image 220 ([uint16]$(if($name -eq 'BranespaceInstaller.exe'){3}else{2}))
    if($case -eq 'architecture'){PutNumber $image 132 ([uint16]0x14c)}
    if($case -eq 'subsystem'){PutNumber $image 220 ([uint16]3)}
    [IO.File]::WriteAllBytes((Join-Path $inputDirectory $name),$image)
}
if($case -eq 'extra'){[IO.File]::WriteAllText((Join-Path $inputDirectory 'other.exe'),'other')}
if($case -eq 'stream'){Set-Content -LiteralPath (Join-Path $inputDirectory 'Branespace.exe') -Stream extra -Value data}
$accepted=$false;$count=0
try {$captured=CaptureApplicationInputs $inputDirectory;$count=$captured.Count;$accepted=$true}
catch {if($case -eq 'success'){throw}}
@{accepted=$accepted;captured=$count;signatures_requested=$report.signature_requests}|ConvertTo-Json -Compress
"""

_SIGN = r"""$file=Join-Path $work 'entry.exe'
[IO.File]::WriteAllText($file,'unsigned')
$script:scans=0;$script:signs=0;$script:verifications=0
function ScanCode($scanner,[string]$path) {
    $script:scans++
    if($case -eq 'scan'){throw 'Scan refused.'}
}
function RunQuiet([string]$tool,[string[]]$arguments) {
    $script:signs++
    if($tool -cne 'signtool.exe' -or $arguments[-1] -cne $file -or
        $arguments[-2] -cne 'exact certificate' -or $arguments[-3] -cne '/sha1') {throw 'Signer selection differs.'}
    if($case -eq 'tool'){throw 'Unconfirmed outcome.'}
}
function VerifySigned([string]$path) {
    $script:verifications++
    if($case -eq 'signature'){throw 'Wrong signature.'}
}
$accepted=$false
try {SignExecutable @{} 'signtool.exe' @{Thumbprint='exact certificate'} $file;$accepted=$true}
catch {if($case -eq 'success'){throw}}
@{accepted=$accepted;scans=$scans;signs=$signs;verifications=$verifications;
  requested=$report.signature_requests;outcome=$report.signing_outcome}|ConvertTo-Json -Compress
"""

_BATCH = r"""$captured=@{}
foreach($name in @('Branespace.exe','BranespaceService.exe','BranespaceInstaller.exe')) {
    $captured[$name]=@{bytes=[Text.Encoding]::UTF8.GetBytes('unsigned');sha256=('c'*64)}
}
$script:calls=@()
function SignExecutable($scanner,[string]$tool,$certificate,[string]$file) {
    $script:calls+=[IO.Path]::GetFileName($file)
    if($case -eq 'failure' -and $calls.Count -eq 2){throw 'Unconfirmed outcome.'}
    [IO.File]::WriteAllText($file,'signed')
}
$accepted=$false
try {SignApplicationEntries $captured @{} 'signtool.exe' @{};$accepted=$true}
catch {if($case -eq 'success'){throw}}
$record=Join-Path $work 'signed-native/native-inputs.json'
@{accepted=$accepted;calls=$calls;record_published=(Test-Path -LiteralPath $record);
  remaining_diagnostics=@(Get-ChildItem -LiteralPath (Join-Path $work 'signed-native') -File).Count
}|ConvertTo-Json -Compress
"""


@unittest.skipUnless(sys.platform == "win32", "Native Windows PowerShell required")
class ApplicationSigningTests(unittest.TestCase):
    def invoke(self, script: str, case: str) -> dict:
        setup = _SETUP.replace("__SOURCE__", str(SOURCE).replace("'", "''"))
        program = setup + "\n$case='" + case + "'\ntry {\n" + script
        program += "\n} finally {Remove-Item -LiteralPath $work -Recurse -Force}"
        encoded = base64.b64encode(program.encode("utf-16le")).decode()
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            # A pwsh -> Python -> powershell.exe chain otherwise inherits PS7 modules.
            env={key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"},
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        return json.loads(result.stdout)

    def test_exact_unsigned_native_inputs_are_captured_without_signing(self):
        self.assertEqual(
            self.invoke(_CAPTURE, "success"),
            {"accepted": True, "captured": 3, "signatures_requested": 0},
        )

    def test_changed_inventory_stream_signed_image_and_wrong_profile_are_refused(self):
        for case in ("extra", "stream", "signed", "architecture", "subsystem"):
            with self.subTest(case=case):
                self.assertEqual(
                    self.invoke(_CAPTURE, case),
                    {"accepted": False, "captured": 0, "signatures_requested": 0},
                )

    def test_executable_requires_scan_and_exact_signer_without_retries(self):
        for case in ("success", "scan", "tool", "signature"):
            with self.subTest(case=case):
                requested = int(case != "scan")
                self.assertEqual(
                    self.invoke(_SIGN, case),
                    {
                        "accepted": case == "success",
                        "scans": 1,
                        "signs": requested,
                        "verifications": int(case in {"success", "signature"}),
                        "requested": requested,
                        "outcome": "unconfirmed" if requested else "not_attempted",
                    },
                )

    def test_complete_set_records_all_three_verified_outputs(self):
        self.assertEqual(
            self.invoke(_BATCH, "success"),
            {
                "accepted": True,
                "calls": ["Branespace.exe", "BranespaceService.exe", "BranespaceInstaller.exe"],
                "record_published": True,
                "remaining_diagnostics": 4,
            },
        )

    def test_partial_set_keeps_evidence_without_publishing_a_completion_record(self):
        self.assertEqual(
            self.invoke(_BATCH, "failure"),
            {
                "accepted": False,
                "calls": ["Branespace.exe", "BranespaceService.exe"],
                "record_published": False,
                "remaining_diagnostics": 2,
            },
        )
