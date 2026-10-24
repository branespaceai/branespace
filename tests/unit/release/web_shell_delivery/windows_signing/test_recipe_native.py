"""Windows signing input custody checks; no credentials or signing requests."""

import base64
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[5] / "tools/web_shell/windows/signing/nuget_package.ps1"
SCRIPT = r"""$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
Add-Type -AssemblyName System.IO.Compression.FileSystem
. '__SOURCE__'
$work=Join-Path ([IO.Path]::GetTempPath()) ('brane-recipe-gate-'+[Guid]::NewGuid())
$null=New-Item -ItemType Directory -Path $work
$file=Join-Path $work 'branespace.0.1.0-rc0001r0002.nupkg'
[IO.File]::WriteAllText($file,'captured recipe fixture')
$hash=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
$manifest=@{sha256=('a'*64);bytes=[Text.Encoding]::UTF8.GetBytes('{"version":"0.1.0rc1","compatibility_sha256":"'+('b'*64)+'"}')}
$script:calls=0
function SignNugetPackage { $script:calls++;throw 'Unexpected signing dispatch.' }
try {
    if($case -ceq 'changed'){[IO.File]::AppendAllText($file,'changed')}
    if($case -ceq 'stream'){Set-Content -LiteralPath $file -Stream extra -Value hidden}
    if($case -ceq 'hash'){$hash='c'*64}
    $revision=if($case -ceq 'revision'){3}else{2}
    $accepted=$false
    try {
        $captured=CaptureNugetRecipe $file $hash $manifest $revision
        if($case -ceq 'changed-after') {
            [IO.File]::AppendAllText($file,'changed after selection')
            SignChocolateyRecipe $captured @{} 'unused.exe'
        }
        $accepted=$true
    } catch {if($case -ceq 'success'){throw}}
    @{accepted=$accepted;signing_calls=$calls}|ConvertTo-Json -Compress
} finally {Remove-Item -LiteralPath $work -Recurse -Force}
"""


@unittest.skipUnless(sys.platform == "win32", "Native Windows file stream checks required")
class NativeRecipeInputTests(unittest.TestCase):
    def invoke(self, case):
        script = (
            "$case='" + case + "'\n" + SCRIPT.replace("__SOURCE__", str(SOURCE).replace("'", "''"))
        )
        encoded = base64.b64encode(script.encode("utf-16le")).decode()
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

    def test_exact_capture_makes_no_signing_request(self):
        self.assertEqual(self.invoke("success"), {"accepted": True, "signing_calls": 0})

    def test_changed_inputs_and_streams_are_refused_without_signing(self):
        for case in ("changed", "stream", "hash", "revision", "changed-after"):
            with self.subTest(case=case):
                self.assertEqual(self.invoke(case), {"accepted": False, "signing_calls": 0})
