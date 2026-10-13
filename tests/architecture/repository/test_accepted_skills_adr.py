import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    legacy_records,
    markdown_section,
)


class AcceptedSkillsAdrTests(unittest.TestCase):
    def test_resource_boundary_is_accepted_and_reciprocal(self):
        records = {number: contents for number, _, contents in adr_records()}
        self.assertEqual(adr_status(records["165"]), "Accepted")
        targets = {"004", "007", "012", "118", "123", "147", "159"}
        self.assertEqual(adr_declared_amendment_targets(records["165"]), targets)
        for target in targets:
            self.assertIn("Amended by ADR-165", markdown_section(records[target], "Status"))
        register = (ADR_DIRECTORY / "README.md").read_text()
        self.assertIn("ADR-165", markdown_section(register, "Current Decision Spine"))
        self.assertNotIn("ADR-165", markdown_section(register, "Proposed Decisions"))
        reserved = {int(number) for number in records}
        reserved.update(int(number) for number, _, _, _ in legacy_records())
        self.assertIn(f"The next eligible number is `{max(reserved) + 1}`", register)
