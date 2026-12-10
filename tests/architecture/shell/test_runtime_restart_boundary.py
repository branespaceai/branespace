"""The operator restart is a host recovery path, never an extension command."""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class RuntimeRestartBoundaryTests(unittest.TestCase):
    def test_restart_is_not_in_plugin_agent_or_ordinary_shell_command_contracts(self) -> None:
        source = (
            ROOT / "shell/web/src/bridge/governance/authority/trustedShellSession.ts"
        ).read_text(encoding="utf-8")
        ordinary = source.split("export interface TrustedCommandOperations", 1)[1].split(
            "export interface TrustedShellSession", 1
        )[0]
        self.assertNotIn("requestRuntimeRestart", ordinary)
        for directory in (ROOT / "plugins", ROOT / "branespace/kernel"):
            for path in directory.rglob("*"):
                if path.suffix in {".py", ".json"}:
                    self.assertNotIn(
                        "shell.runtime.restart", path.read_text(encoding="utf-8"), str(path)
                    )


if __name__ == "__main__":
    unittest.main()
