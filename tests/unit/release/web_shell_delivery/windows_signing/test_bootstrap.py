"""Verify original source, timestamped script and substitutions without running either file."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

VERIFY = (
    Path(__file__).resolve().parents[5] / "tools/web_shell/windows/signing/verify_bootstrap.ps1"
)


@unittest.skipUnless(os.name == "nt", "Requires Windows Authenticode and a signed CPython script")
class WindowsBootstrapSignatureTests(unittest.TestCase):
    def test_native_signature_preserves_source_and_refuses_substitution(self):
        vendor = Path(sys.base_prefix) / "Lib/venv/scripts/common/Activate.ps1"
        signed = vendor.read_bytes()
        marker = b"# SIG # Begin signature block"
        if marker not in signed:
            self.skipTest("This CPython distribution does not sign its activation script")
        body = signed[: signed.index(marker)]
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        script = root / "signed.ps1"
        unsigned = root / "reviewed.ps1"
        script.write_bytes(signed)
        unsigned.write_bytes(body)
        powershell = (
            Path(os.environ["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )
        shell = [str(powershell), "-NoProfile", "-NonInteractive"]

        # Observe the actual OS trust for this fixture, independent from the verifier.
        inspection = subprocess.run(
            [
                *shell,
                "-Command",
                """
$ErrorActionPreference='Stop'
$s=Get-AuthenticodeSignature -LiteralPath .\\signed.ps1
if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Python Software Foundation') {exit 1}
$h=[Security.Cryptography.SHA256]::Create()
try {
    $pin=[BitConverter]::ToString($h.ComputeHash($s.SignerCertificate.RawData)).Replace('-','').ToLowerInvariant()
} finally {$h.Dispose()}
$p=@(Get-ExecutionPolicy -List)
if ($p.Count -ne 5) {exit 2}
@{pin=$pin;unconfigured=(@($p | Where-Object ExecutionPolicy -ne 'Undefined').Count -eq 0)} | ConvertTo-Json -Compress
""",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        observed = json.loads(inspection.stdout)
        if observed["unconfigured"]:
            shell += ["-ExecutionPolicy", "RemoteSigned"]

        def verify(candidate, approved=body, signer=observed["pin"]):
            script.write_bytes(candidate)
            unsigned.write_bytes(approved)
            return subprocess.run(
                [
                    *shell,
                    "-File",
                    str(VERIFY),
                    "-UnsignedPath",
                    str(unsigned),
                    "-SignedPath",
                    str(script),
                    "-UnsignedSha256",
                    hashlib.sha256(approved).hexdigest(),
                    "-SignedSha256",
                    hashlib.sha256(candidate).hexdigest(),
                    "-SignerSha256",
                    signer,
                ],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=30,
            )

        result = verify(signed)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["signer_sha256"], observed["pin"])
        self.assertTrue(receipt["timestamped"])
        self.assertEqual(receipt["signed_bytes"], len(signed))
        for name, approved, suffix in (
            ("oversized source", b"#" * 65536 + b"\n", signed[len(body) :]),
            ("oversized signature", body, b"#" * 32769),
        ):
            with self.subTest(case=name):
                result = verify(approved + suffix, approved)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("size is outside the release bound", result.stderr)
        altered = b"# changed\r\n" + signed
        for name, candidate, approved, pin in (
            ("source replaced", signed, b"# changed\r\n" + body, observed["pin"]),
            ("altered signature", altered, b"# changed\r\n" + body, observed["pin"]),
            ("after signature", signed + b"Write-Output changed\r\n", body, observed["pin"]),
            ("unsigned", body, body, observed["pin"]),
            ("different publisher", signed, body, "0" * 64),
        ):
            with self.subTest(case=name):
                self.assertNotEqual(verify(candidate, approved, pin).returncode, 0)
