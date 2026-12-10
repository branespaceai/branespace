from __future__ import annotations

import unittest

from tests.support.architecture.paths import PACKAGE_ROOT, PROJECT_ROOT


class AcceptedConstructionOperatorAdrTests(unittest.TestCase):
    def test_dedicated_cli_is_the_only_production_surface(self) -> None:
        cli_path = PACKAGE_ROOT / "app/cli/commands/agentic/construction.py"
        operation_path = PACKAGE_ROOT / "app/services/construction_flows/exact_subject_operation.py"
        evidence_path = PACKAGE_ROOT / "app/services/construction_flows/exact_subject_evidence.py"
        cli = cli_path.read_text(encoding="utf-8")
        operation = operation_path.read_text(encoding="utf-8")

        self.assertIn('EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID = "local.node.operator"', operation)
        self.assertIn("allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,)", operation)
        self.assertIn("type(initiator_id) is not str", operation)
        self.assertIn("require_exact_construction_subject_command_allowed", cli)
        self.assertLess(
            cli.index("require_exact_construction_subject_command_allowed("),
            cli.index("discover_source_plugins("),
        )
        self.assertIn("_CommandOutputQuarantine", cli)
        self.assertIn("os.dup2(null_descriptor, 1", cli)
        self.assertIn("os.dup2(null_descriptor, 2", cli)
        self.assertIn("written = os.write(1, payload)", cli)

        excluded_roots = (
            PACKAGE_ROOT / "app",
            PACKAGE_ROOT / "surfaces",
            PROJECT_ROOT / "plugins",
            PROJECT_ROOT / "shell",
        )
        allowed_operation_sources = {cli_path, operation_path, evidence_path}
        for root in excluded_roots:
            for path in root.rglob("*"):
                if (
                    path not in allowed_operation_sources
                    and path.is_file()
                    and path.suffix in {".py", ".ts", ".tsx", ".js"}
                ):
                    source = path.read_text(encoding="utf-8")
                    self.assertNotIn("construct_exact_subject_command", source, path)
                    self.assertNotIn(
                        "kernel.construction_flows.construct_exact_subject", source, path
                    )
                    self.assertNotIn(
                        "app.services.construction_flows.exact_subject_operation",
                        source,
                        path,
                    )
                    self.assertNotIn("construct_exact_subject", source, path)

        bundled_provider_manifests = tuple((PROJECT_ROOT / "plugins").rglob("plugin.json"))
        self.assertTrue(bundled_provider_manifests)
        for manifest in bundled_provider_manifests:
            self.assertNotIn(
                "construction.transform", manifest.read_text(encoding="utf-8"), manifest
            )


if __name__ == "__main__":
    unittest.main()
