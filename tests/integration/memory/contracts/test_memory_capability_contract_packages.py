from __future__ import annotations

import json
import unittest

from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from tests.support.capabilities.capability_contract_fixture import (
    MATERIALIZE_SEMANTIC_PROFILE,
    PROJECT_SEMANTIC_PROFILE,
    memory_capability_contract_package_values,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class MemoryCapabilityContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.package_values = memory_capability_contract_package_values()
        cls.packages = parse_capability_contract_packages(cls.package_values)
        cls.by_contract_id = {package.contract_id: package for package in cls.packages}
        cls.materialize = cls.by_contract_id["memory.materialize.v1"]
        cls.project = cls.by_contract_id["memory.project.v1"]

    def test_both_inert_packages_parse_together(self) -> None:
        self.assertEqual(
            tuple(package.contract_id for package in self.packages),
            ("memory.materialize.v1", "memory.project.v1"),
        )
        self.assertEqual(
            tuple(package.capability_name for package in self.packages),
            ("memory.materialize", "memory.project"),
        )

    def test_semantic_profile_bytes_are_exact_and_have_no_terminal_lf(self) -> None:
        self.assertEqual(len(MATERIALIZE_SEMANTIC_PROFILE.encode("utf-8")), 3583)
        self.assertEqual(len(PROJECT_SEMANTIC_PROFILE.encode("utf-8")), 5120)
        self.assertFalse(MATERIALIZE_SEMANTIC_PROFILE.endswith("\n"))
        self.assertFalse(PROJECT_SEMANTIC_PROFILE.endswith("\n"))

    def test_fixture_has_no_production_manifest_runtime_or_rejected_memory_authority(
        self,
    ) -> None:
        contract_ids = {"memory.materialize.v1", "memory.project.v1"}
        for manifest_path in sorted((PROJECT_ROOT / "plugins").rglob("plugin.json")):
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            declared = {
                contract["contract_id"]
                for contract in manifest.get("capabilities", {}).get("contracts", [])
            }
            self.assertTrue(
                contract_ids.isdisjoint(declared),
                f"pre-acceptance Memory package leaked into {manifest_path}",
            )

        production_sources = tuple((PROJECT_ROOT / "branespace").rglob("*.py")) + tuple(
            (PROJECT_ROOT / "plugins").rglob("*.py")
        )
        fixture_imports = [
            path
            for path in production_sources
            if "capability_contract_fixture" in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(fixture_imports, [])

        kernel_root = PROJECT_ROOT / "branespace" / "kernel"
        kernel_capability_authority = [
            path.relative_to(kernel_root)
            for path in kernel_root.rglob("*.py")
            if any(
                token in path.read_text(encoding="utf-8")
                for token in ("memory.materialize", "memory.project")
            )
        ]
        self.assertEqual(kernel_capability_authority, [])


if __name__ == "__main__":
    unittest.main()
