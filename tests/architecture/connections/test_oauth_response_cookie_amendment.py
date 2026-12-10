"""One Core OAuth HTTP response reader discards unused fields unread."""

from __future__ import annotations

import unittest

from tools.repository.repository_paths import REPOSITORY_ROOT

STATUS_LINE = rb'rb"HTTP/1\.[01] [1-5][0-9]{2}'


class OAuthResponseCookieAmendmentTests(unittest.TestCase):
    def test_every_core_oauth_reader_shares_the_one_amended_response_parser(self) -> None:
        parsers = sorted(
            path.relative_to(REPOSITORY_ROOT).as_posix()
            for path in (REPOSITORY_ROOT / "branespace").rglob("*.py")
            if STATUS_LINE in path.read_bytes()
        )
        self.assertEqual(parsers, ["branespace/app/runtime/oauth/metadata_http.py"])


if __name__ == "__main__":
    unittest.main()
