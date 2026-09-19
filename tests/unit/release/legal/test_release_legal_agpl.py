from __future__ import annotations

import hashlib
import unittest

from tools.release_legal import ReleaseLegalError
from tools.release_legal.legal_policy import APPROVED_CORE_LEGAL_ANCHOR
from tools.release_legal.licenses import canonical_project_license, legal_path_kind, select_license
from tools.repository.repository_paths import REPOSITORY_ROOT

AGPL_3_ONLY = "AGPL-3.0-only"
PROJECT_LEGAL_DIGESTS = {
    "LICENSE": "57c8ff33c9c0cfc3ef00e650a1cc910d7ee479a8bc509f6c9209a7c2a11399d6",
    "NOTICE": "666ae43416381478c1aff5835178eb6bce932b82c66285886a669add436afc91",
    "COPYRIGHT": "c1e3e4911dd6d7218257bb156f9f54d7b0ad80103217eb83144d002a797cd579",
    "LICENSING.md": "b44d754120b72103cbc92d7c1e8a8b413ea58f605ff065e981bcdd968c5bfde6",
}


class CoreReleaseLegalAgplTests(unittest.TestCase):
    def test_repository_project_legal_anchor_matches_owner_selection(self) -> None:
        repository = REPOSITORY_ROOT
        observed = {
            name: hashlib.sha256(
                (
                    repository / ("docs/legal" if name in {"COPYRIGHT", "NOTICE"} else "") / name
                ).read_bytes()
            ).hexdigest()
            for name in PROJECT_LEGAL_DIGESTS
        }
        self.assertEqual(observed, PROJECT_LEGAL_DIGESTS)
        self.assertEqual(APPROVED_CORE_LEGAL_ANCHOR.license_sha256, observed["LICENSE"])
        self.assertEqual(APPROVED_CORE_LEGAL_ANCHOR.notice_sha256, observed["NOTICE"])
        self.assertEqual(APPROVED_CORE_LEGAL_ANCHOR.copyright_sha256, observed["COPYRIGHT"])
        self.assertEqual(APPROVED_CORE_LEGAL_ANCHOR.licensing_sha256, observed["LICENSING.md"])
        self.assertEqual(APPROVED_CORE_LEGAL_ANCHOR.declared_license, AGPL_3_ONLY)
        self.assertEqual(APPROVED_CORE_LEGAL_ANCHOR.selected_license, AGPL_3_ONLY)

    def test_project_agpl_is_distinct_from_dependency_compatibility_policy(self) -> None:
        self.assertEqual(canonical_project_license(AGPL_3_ONLY), AGPL_3_ONLY)
        self.assertEqual(legal_path_kind("licenses/LICENSING.md"), "license")
        with self.assertRaisesRegex(ReleaseLegalError, "mandatory GPL-family"):
            select_license(AGPL_3_ONLY)


if __name__ == "__main__":
    unittest.main()
