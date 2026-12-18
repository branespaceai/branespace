"""Execute local Windows signing fixtures in their native PowerShell host."""

import base64
import json
import os
import subprocess
from pathlib import Path

SIGNING = Path(__file__).resolve().parents[5] / "tools/web_shell/windows/signing"


def run_fixture(test, source: str, script: str, *, timeout: int) -> dict:
    program = script.replace("__SOURCE__", str(SIGNING / source).replace("'", "''"))
    encoded = base64.b64encode(program.encode("utf-16le")).decode()
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        # A pwsh -> Python -> powershell.exe chain otherwise inherits PS7 modules.
        env={key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"},
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
        check=False,
    )
    test.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
    return json.loads(result.stdout)
