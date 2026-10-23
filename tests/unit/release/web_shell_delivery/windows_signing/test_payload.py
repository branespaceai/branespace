"""Native catalog construction and closed manifest admission, without signatures."""

import base64
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[5] / "tools/web_shell/windows/signing/payload_catalog.ps1"

SCRIPT = r"""Set-StrictMode -Version Latest
$ErrorActionPreference='Stop';$ProgressPreference='SilentlyContinue'
. '__SOURCE__'
$work=Join-Path ([IO.Path]::GetTempPath()) ('brane-payload-catalog-'+[Guid]::NewGuid())
$null=New-Item -ItemType Directory -Path $work
$script:report=@{checks=@();signing_outcome='not_attempted'};$script:calls=0
$file=Join-Path $work 'selected.json'
$document=[ordered]@{schema='branespace.windows_download.v1';version='0.1.0rc1';architecture='x86_64';
    compatibility_sha256=('a'*64);archive_sha256=('b'*64);archive_bytes=1234;
    installer_sha256=('c'*64);installer_bytes=3456}
$raw=($document|ConvertTo-Json -Compress)+"`n"
if($case -eq 'duplicate'){$raw=$raw.Replace('"schema":','"schema":"duplicate","schema":')}
if($case -eq 'unknown'){$raw=$raw.Replace('"schema":','"unknown":true,"schema":')}
if($case -eq 'lookalike'){$raw=$raw.Replace('branespace.windows_download.v1','branespaceXwindows_downloadXv1')}
if($case -eq 'size'){$raw=$raw.Replace('1234','9999999999999999999')}
if($case -eq 'boolean'){$raw=$raw.Replace('1234','true')}
if($case -eq 'extra'){$raw+='extra'}
[IO.File]::WriteAllText($file,$raw,[Text.UTF8Encoding]::new($false))
$digest=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
if($case -eq 'changed'){$digest='d'*64}
if($case -eq 'stream'){Set-Content -LiteralPath $file -Stream extra -Value data}
function SignCatalog($scanner,[string]$path) {
    $script:calls++
    if($case -eq 'sign-failure'){throw 'Unconfirmed signing outcome.'}
    if($case -eq 'manifest-change'){[IO.File]::AppendAllText((Join-Path $work 'payload/payload.json'),'changed')}
}
function VerifySigned([string]$path) {}
try {
    $accepted=$false
    try {
        $captured=CapturePayloadManifest $file $digest
        if($mode -eq 'catalog'){SignPayloadCatalog $captured @{}}
        $accepted=$true
    } catch {if($case -eq 'success'){throw}}
    @{accepted=$accepted;calls=$calls;outcome=$report.signing_outcome;
      manifest_retained=(Test-Path -LiteralPath (Join-Path $work 'payload/payload.json'))}|ConvertTo-Json -Compress
} finally {Remove-Item -LiteralPath $work -Recurse -Force}
"""


@unittest.skipUnless(sys.platform == "win32", "Native Windows catalogs required")
class PayloadCatalogTests(unittest.TestCase):
    def invoke(self, mode, case):
        program = (
            "$mode='"
            + mode
            + "';$case='"
            + case
            + "';\n"
            + SCRIPT.replace("__SOURCE__", str(SOURCE).replace("'", "''"))
        )
        encoded = base64.b64encode(program.encode("utf-16le")).decode()
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            env={key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        return json.loads(result.stdout)

    def test_selected_manifest_is_captured_without_remote_effects(self):
        self.assertEqual(
            self.invoke("capture", "success"),
            {"accepted": True, "calls": 0, "outcome": "not_attempted", "manifest_retained": False},
        )

    def test_invalid_and_changed_manifests_are_refused_before_signing(self):
        for case in (
            "duplicate",
            "unknown",
            "lookalike",
            "size",
            "boolean",
            "extra",
            "changed",
            "stream",
        ):
            with self.subTest(case=case):
                self.assertEqual(
                    self.invoke("catalog", case),
                    {
                        "accepted": False,
                        "calls": 0,
                        "outcome": "not_attempted",
                        "manifest_retained": False,
                    },
                )

    def test_native_catalog_covers_exactly_the_selected_manifest(self):
        self.assertEqual(
            self.invoke("catalog", "success"),
            {"accepted": True, "calls": 1, "outcome": "verified", "manifest_retained": True},
        )

    def test_failure_or_changed_manifest_retains_attempt_without_retry(self):
        for case in ("sign-failure", "manifest-change"):
            with self.subTest(case=case):
                self.assertEqual(
                    self.invoke("catalog", case),
                    {
                        "accepted": False,
                        "calls": 1,
                        "outcome": "not_attempted",
                        "manifest_retained": True,
                    },
                )
