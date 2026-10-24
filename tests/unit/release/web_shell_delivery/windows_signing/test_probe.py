"""Native checks for the scanner gate; no network, credentials or signatures."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

PROBE = Path(__file__).resolve().parents[5] / "tools/web_shell/windows/signing/probe.ps1"

_SETUP = r"""Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$source=[IO.File]::ReadAllText('__PROBE__')
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput($source,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Probe syntax differs.'}
foreach($name in @('ScanPermitted','ScanCode','SignScannedFile','SignCatalog')) {
    $nodes=@($ast.FindAll({param($node)
        $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq $name
    },$true))
    if($nodes.Count -ne 1){throw 'Probe function differs.'}
    . ([ScriptBlock]::Create($nodes[0].Extent.Text))
}
"""

_GATE = r"""$root=Join-Path ([IO.Path]::GetTempPath()) ('brane-scan-gate-'+[Guid]::NewGuid())
$null=New-Item -ItemType Directory -Path $root
$file=Join-Path $root 'inert.exe'
[IO.File]::WriteAllText($file,'inert scan gate data')
$scanner=@{java=(Join-Path $root 'java.exe');directory=$root}
$env:ESIGNER_USERNAME='test account'
$env:ESIGNER_PASSWORD='literal +/= & ` $ ( ) password'
$env:ESIGNER_CREDENTIAL_ID='test-credential'
$script:report=@{scan_requests=0;vendor_exit_codes=@()}
$script:called=0
function RunQuiet([string]$executable,[string[]]$arguments,[int]$seconds,[string]$directory) {
    $script:called++
    if($executable -cne $scanner.java -or $directory -cne $root -or $seconds -ne 90 -or
       $arguments.Count -ne 8 -or $arguments[3] -cne 'scan_code' -or
       $arguments[4] -cne ('-username='+$env:ESIGNER_USERNAME) -or
       $arguments[5] -cne ('-password='+$env:ESIGNER_PASSWORD) -or
       $arguments[6] -cne ('-credential_id='+$env:ESIGNER_CREDENTIAL_ID) -or
       $arguments[7] -cne ('-input_file_path='+$file)) {throw 'Literal scan arguments differ.'}
    $script:report.vendor_exit_codes+=@{scan_permitted=($case -ne 'missing');reported_error=($case -eq 'error')}
    if($case -eq 'changed'){[IO.File]::AppendAllText($file,'changed')}
}
try {
    $accepted=$false
    try {ScanCode $scanner $file;$accepted=$true} catch {if($case -eq 'success'){throw}}
    if($called -ne 1 -or $report.scan_requests -ne 1){throw 'Scanner call was not observed.'}
    @{accepted=$accepted;scan_requests=$report.scan_requests;signatures_requested=0}|ConvertTo-Json -Compress
} finally {
    foreach($name in @('ESIGNER_USERNAME','ESIGNER_PASSWORD','ESIGNER_CREDENTIAL_ID')){
        [Environment]::SetEnvironmentVariable($name,$null)
    }
    Remove-Item -LiteralPath $root -Recurse -Force
}
"""


_CATALOG = r"""$work=Join-Path ([IO.Path]::GetTempPath()) ('brane-catalog-gate-'+[Guid]::NewGuid())
$null=New-Item -ItemType Directory -Path $work
$file=Join-Path $work 'inert.cat'
[IO.File]::WriteAllText($file,'unsigned')
$scanner=@{java=(Join-Path $work 'java.exe');directory=$work}
$env:ESIGNER_USERNAME='test account'
$env:ESIGNER_PASSWORD='literal +/= & ` $ ( ) password'
$env:ESIGNER_CREDENTIAL_ID='test-credential'
$env:ESIGNER_TOTP_SECRET='literal +/='
$script:report=@{scan_requests=0;signature_requests=0;vendor_exit_codes=@()}
$script:called=0;$script:verified=0
function RunQuiet([string]$executable,[string[]]$arguments,[int]$seconds,[string]$directory) {
    $script:called++
    if($executable -cne $scanner.java -or $directory -cne $work -or $seconds -ne 90 -or
       $arguments.Count -ne 11 -or $arguments[3] -cne 'sign' -or
       $arguments[4] -cne ('-username='+$env:ESIGNER_USERNAME) -or
       $arguments[5] -cne ('-password='+$env:ESIGNER_PASSWORD) -or
       $arguments[6] -cne ('-credential_id='+$env:ESIGNER_CREDENTIAL_ID) -or
       $arguments[7] -cne ('-totp_secret='+$env:ESIGNER_TOTP_SECRET) -or
       $arguments[8] -cne ('-input_file_path='+$file) -or
       $arguments[9] -cne ('-output_dir_path='+(Join-Path $work 'catalog-output')) -or
       $arguments[10] -cne '-malware_block') {throw 'Literal catalog arguments differ.'}
    $script:report.vendor_exit_codes+=@{reported_error=($case -eq 'error')}
    [IO.File]::WriteAllText((Join-Path $work 'catalog-output/inert.cat'),'signed')
    if($case -eq 'changed'){[IO.File]::WriteAllText($file,'changed')}
    if($case -eq 'tool-failure'){throw 'Unconfirmed remote outcome.'}
}
function VerifySigned([string]$candidate) {
    $script:verified++
    if($case -eq 'signature' -or $candidate -cne (Join-Path $work 'catalog-output/inert.cat')) {
        throw 'Native signature refused.'
    }
}
try {
    $accepted=$false
    try {SignCatalog $scanner $file;$accepted=$true} catch {if($case -eq 'success'){throw}}
    if($called -ne 1 -or $report.scan_requests -ne 1 -or $report.signature_requests -ne 1) {
        throw 'Catalog call was not observed exactly once.'
    }
    @{accepted=$accepted;published=([IO.File]::ReadAllText($file) -ceq 'signed');
      verified=$verified;calls=$called;outcome=$report.signing_outcome}|ConvertTo-Json -Compress
} finally {
    foreach($name in @('ESIGNER_USERNAME','ESIGNER_PASSWORD','ESIGNER_CREDENTIAL_ID','ESIGNER_TOTP_SECRET')) {
        [Environment]::SetEnvironmentVariable($name,$null)
    }
    Remove-Item -LiteralPath $work -Recurse -Force
}
"""


@unittest.skipUnless(sys.platform == "win32", "Native PowerShell parser required")
class SigningScanGateTests(unittest.TestCase):
    def invoke(self, script: str) -> dict:
        setup = _SETUP.replace("__PROBE__", str(PROBE).replace("'", "''"))
        encoded = base64.b64encode((setup + script).encode("utf-16le")).decode()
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

    def gate(self, case: str, expected: bool) -> None:
        observed = self.invoke("$case='" + case + "'\n" + _GATE)
        self.assertEqual(
            observed, {"accepted": expected, "scan_requests": 1, "signatures_requested": 0}
        )

    def test_exact_scan_success_preserves_literal_arguments(self):
        self.gate("success", True)

    def test_missing_positive_result_is_refused(self):
        self.gate("missing", False)

    def test_reported_error_even_with_positive_result_is_refused(self):
        self.gate("error", False)

    def test_changed_input_is_refused(self):
        self.gate("changed", False)

    def test_catalog_preserves_literal_arguments_and_requires_native_verification(self):
        observed = self.invoke("$case='success'\n" + _CATALOG)
        self.assertEqual(
            observed,
            {
                "accepted": True,
                "published": True,
                "verified": 1,
                "calls": 1,
                "outcome": "unconfirmed",
            },
        )

    def test_catalog_refusal_never_publishes_or_retries(self):
        for case in ("error", "changed", "signature", "tool-failure"):
            with self.subTest(case=case):
                observed = self.invoke("$case='" + case + "'\n" + _CATALOG)
                self.assertEqual(
                    observed,
                    {
                        "accepted": False,
                        "published": False,
                        "verified": int(case == "signature"),
                        "calls": 1,
                        "outcome": "unconfirmed",
                    },
                )

    def test_scanner_requires_the_exact_positive_vendor_line(self):
        observed = self.invoke(r"""
$positive='code object is not a malware. You can proceed signing this code object'
@{positive=(ScanPermitted ($positive+"`r`n"))
  negative=(ScanPermitted 'code object is a malware. This code object cannot be signed using eSigner')
  empty=(ScanPermitted '');embedded=(ScanPermitted ('account '+$positive))}|ConvertTo-Json -Compress
""")
        self.assertEqual(
            observed, {"positive": True, "negative": False, "empty": False, "embedded": False}
        )


if __name__ == "__main__":
    unittest.main()
