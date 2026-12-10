"""The additive acquisition lane cannot reinterpret old published packages."""

from __future__ import annotations

import json
import unittest

from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


class ComputerArtifactAcquisitionAdrTests(unittest.TestCase):
    def test_inert_computer_steward_declares_separate_exact_acquisition_package(self) -> None:
        manifest = json.loads(
            (REPOSITORY_ROOT / "plugins/core.computer_resources/plugin.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"]["provides"], [])
        packages = parse_capability_contract_packages(manifest["capabilities"].get("contracts", []))
        selected = [
            p for p in packages if p.contract_id == COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID
        ]
        self.assertEqual(len(selected), 1)
        self.assertEqual(
            capability_contract_digest(steward_plugin_id=manifest["id"], package=selected[0]),
            COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
        )

    def test_existing_owners_declare_canonical_input_and_approval_provenance(self) -> None:
        conversations = json.loads(
            (REPOSITORY_ROOT / "plugins/core.conversations/plugin.json").read_text(encoding="utf-8")
        )
        runtime = json.loads(
            (REPOSITORY_ROOT / "plugins/core.agent_runtime/plugin.json").read_text(encoding="utf-8")
        )
        self.assertIn(
            "core.conversation.turn.acquired_artifact_version", conversations["relation_types"]
        )
        self.assertIn("kernel.conversation.turn.artifact_acquired", conversations["event_types"])
        self.assertIn("core.agent.computer_artifact_approval", runtime["brane_types"])
        self.assertIn("agent.run.computer_artifact_acquisition.v1", runtime["relation_types"])


if __name__ == "__main__":
    unittest.main()
