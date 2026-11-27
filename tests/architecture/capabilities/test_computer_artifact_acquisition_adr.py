"""The additive acquisition lane cannot reinterpret old published packages."""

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
from tests.support.architecture.adr_corpus import ADR_DIRECTORY, adr_status
from tools.repository.repository_paths import REPOSITORY_ROOT


class ComputerArtifactAcquisitionAdrTests(unittest.TestCase):
    def test_accepted_owners_and_single_companion_record_additive_authority(self):
        for number in (122, 123, 136, 159):
            text = next(ADR_DIRECTORY.rglob(f"ADR-{number}-*.md")).read_text()
            self.assertEqual(adr_status(text), "Accepted")
            self.assertIn("2026-09-26", text)
        owner = " ".join(next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text().split())
        self.assertIn("Two separate trusted one-use reviews", owner)
        self.assertIn("Unknown dispatch or settlement stops without replay", owner)
        self.assertIn("historical selection digests and grants remain immutable", owner)
        register = (ADR_DIRECTORY / "README.md").read_text()
        self.assertIn("2026-09-26 exact-material amendment", register)
        companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        self.assertIn(COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST, companion)
        self.assertIn(
            "Initial supported human presentation is the local trusted Web Shell", companion
        )

    def test_inert_computer_steward_declares_separate_exact_acquisition_package(self):
        manifest = json.loads(
            (REPOSITORY_ROOT / "plugins/core.computer_resources/plugin.json").read_text()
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

    def test_local_preview_is_owned_by_acquisition_and_preserves_the_model_boundary(self):
        register = (ADR_DIRECTORY / "README.md").read_text()
        self.assertIn("amended ADR-159 for local file previews", register)
        companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        self.assertIn("`attached_to_conversation`", companion)
        owner = next(ADR_DIRECTORY.rglob("ADR-136-*.md")).read_text()
        self.assertIn("Inspecting the bytes requires separate disclosure approval", owner)

    def test_existing_owners_declare_canonical_input_and_approval_provenance(self):
        conversations = json.loads(
            (REPOSITORY_ROOT / "plugins/core.conversations/plugin.json").read_text()
        )
        runtime = json.loads(
            (REPOSITORY_ROOT / "plugins/core.agent_runtime/plugin.json").read_text()
        )
        self.assertIn(
            "core.conversation.turn.acquired_artifact_version", conversations["relation_types"]
        )
        self.assertIn("kernel.conversation.turn.artifact_acquired", conversations["event_types"])
        self.assertIn("core.agent.computer_artifact_approval", runtime["brane_types"])
        self.assertIn("agent.run.computer_artifact_acquisition.v1", runtime["relation_types"])
