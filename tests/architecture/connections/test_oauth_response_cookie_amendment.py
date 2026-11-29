"""ADR-160's response-cookie amendment: one Core reader discards Set-Cookie unread."""

from __future__ import annotations

import unittest

from tests.support.architecture.adr_corpus import ADR_DIRECTORY
from tools.repository.repository_paths import REPOSITORY_ROOT

ADR = "decisions/governance/ADR-160-oauth-connection-authorization-and-reauthorization-lifecycle-boundary.md"
COMPANION = "companions/2026-09-06-oauth-authorization-v1-contract.md"
STATUS_LINE = rb'rb"HTTP/1\.[01] [1-5][0-9]{2}'


def flat(path: str) -> str:
    return " ".join((ADR_DIRECTORY / path).read_text(encoding="utf-8").split())


class OAuthResponseCookieAmendmentTests(unittest.TestCase):
    def test_unused_fields_are_discarded_after_validation_in_all_core_oauth_readers(self):
        status = flat(ADR).split("## Context", 1)[0]
        self.assertIn("On 2026-11-30 the owner amended the rule for unused response fields", status)
        self.assertIn("the transport policy digests", status)
        self.assertIn("2026-09-28 response-cookie amendment", flat("README.md"))
        rule = flat(COMPANION).split("The 2026-11-30 amendment extends", 1)[1]
        rule = rule.split("User-agent navigation is separate", 1)[0]
        for fact in (
            "reject folded lines before discarding a field",
            "Reject duplicates of the first four names",
            "Combine repeated `WWW-Authenticate` values in arrival order",
            "No cookie jar or request cookie",
            "scans the complete raw response",
        ):
            self.assertIn(fact, rule)

    def test_every_core_oauth_reader_shares_the_one_amended_response_parser(self):
        parsers = sorted(
            path.relative_to(REPOSITORY_ROOT).as_posix()
            for path in (REPOSITORY_ROOT / "branespace").rglob("*.py")
            if STATUS_LINE in path.read_bytes()
        )
        self.assertEqual(parsers, ["branespace/app/runtime/oauth/metadata_http.py"])


if __name__ == "__main__":
    unittest.main()
