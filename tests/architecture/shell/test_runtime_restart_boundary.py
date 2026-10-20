"""The operator restart is a host recovery path, never an extension command."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class RuntimeRestartBoundaryTests(unittest.TestCase):
    def test_decision_spine_and_authority_anchors_record_the_operator_exception(self):
        for path in (
            "docs/adr/README.md",
            "docs/adr/decisions/surfaces/ADR-040-local-http-command-authority-and-bounded-idempotency-registry.md",
            "docs/adr/decisions/surfaces/ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md",
            "docs/adr/decisions/surfaces/ADR-164-supervisor-owned-controlled-runtime-generation-rollover.md",
            "docs/adr/companions/2026-09-05-local-shell-browser-binding-v2-contract.md",
        ):
            with self.subTest(path=path):
                self.assertIn("2026-10-04", (ROOT / path).read_text())

    def test_restart_is_not_in_plugin_agent_or_ordinary_shell_command_contracts(self):
        source = (
            ROOT / "shell/web/src/bridge/governance/authority/trustedShellSession.ts"
        ).read_text()
        ordinary = source.split("export interface TrustedCommandOperations", 1)[1].split(
            "export interface TrustedShellSession", 1
        )[0]
        self.assertNotIn("requestRuntimeRestart", ordinary)
        for directory in (ROOT / "plugins", ROOT / "branespace/kernel"):
            for path in directory.rglob("*"):
                if path.suffix in {".py", ".json"}:
                    self.assertNotIn("shell.runtime.restart", path.read_text(), str(path))
