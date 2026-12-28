from __future__ import annotations

import unittest
from pathlib import Path

from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.kernel.domain.relevance.query_v1 import RELEVANCE_QUERY_CAPABILITY_NAME
from tests.support.capabilities.generic_exclusion_checks import (
    assert_http_preflight_and_cli_denied,
    assert_local_http_denied,
    assert_traced_cli_denied,
)
from tests.support.capabilities.generic_exclusions import (
    GenericInvocationFixture,
)

_CALLER_PLUGIN_ID = "ai.example.relevance_consumer"
_PROVIDER_ID = "ai.example.relevance_provider"
_UNSUPPORTED_REASON = "relevance.query is not available through generic capability invocation."

_INVOCATION = GenericInvocationFixture(
    invocation_id="forged-relevance-query-invocation",
    caller_plugin_id=_CALLER_PLUGIN_ID,
    provider_id=_PROVIDER_ID,
    provider_plugin_id=_PROVIDER_ID,
    app_home=Path("/must/not-be-used"),
)


class RelevanceQueryGenericExclusionTests(unittest.TestCase):
    def test_exact_capability_is_excluded_without_reserving_neighboring_names(self) -> None:
        self.assertEqual(
            generic_capability_invocation_unsupported_reason(RELEVANCE_QUERY_CAPABILITY_NAME),
            _UNSUPPORTED_REASON,
        )
        for neighboring_name in (
            "relevance.query.v2",
            "relevance.queries",
            "relevance.query.custom",
        ):
            with self.subTest(neighboring_name=neighboring_name):
                self.assertIsNone(
                    generic_capability_invocation_unsupported_reason(neighboring_name)
                )

    def test_generic_preflight_and_invocation_stop_before_admission_or_runtime(self) -> None:
        assert_http_preflight_and_cli_denied(
            self, _INVOCATION, RELEVANCE_QUERY_CAPABILITY_NAME, _UNSUPPORTED_REASON
        )

        assert_local_http_denied(
            self, _INVOCATION, RELEVANCE_QUERY_CAPABILITY_NAME, _UNSUPPORTED_REASON
        )

        assert_traced_cli_denied(
            self,
            _INVOCATION,
            RELEVANCE_QUERY_CAPABILITY_NAME,
            _UNSUPPORTED_REASON,
            home="/must/not-be-resolved",
        )


if __name__ == "__main__":
    unittest.main()
