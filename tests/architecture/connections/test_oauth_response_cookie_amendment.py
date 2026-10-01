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
    def test_the_amendment_is_owner_approved_and_keeps_every_other_field_rule(self):
        status = flat(ADR).split("## Context", 1)[0]
        self.assertIn("Further amended on 2026-09-28 with the owner's approval", status)
        self.assertIn("Every other repeated or folded field still rejects.", status)
        self.assertIn("pinned policy values and digests are unchanged", status)
        self.assertIn("2026-09-28 response-cookie amendment", flat("README.md"))
        rule = flat(COMPANION).split("The response-cookie amendment on 2026-09-28", 1)[1]
        rule = rule.split("The independent MCP data-plane policy is not changed.", 1)[0]
        for fact in (
            "then discards the field before the duplicate rule",
            "never stored, returned, logged or sent back",
            "no reader keeps a cookie jar",
            "Every other duplicate or folded field still rejects",
            "`WWW-Authenticate` keeps its combining rule",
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
