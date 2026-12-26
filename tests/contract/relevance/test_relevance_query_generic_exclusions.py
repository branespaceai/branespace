from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.app.services.governance.capabilities.invocations import (
    invoke_prepared_capability_provider,
)
from branespace.app.services.governance.capabilities.invocations import (
    membrane as invocation_membrane,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from branespace.kernel.domain.relevance.query_v1 import RELEVANCE_QUERY_CAPABILITY_NAME
from tests.contract.capabilities.generic_exclusion_checks import (
    assert_http_preflight_and_cli_denied,
    assert_local_http_denied,
    assert_traced_cli_denied,
)
from tests.support.capabilities.generic_exclusions import (
    GenericInvocationFixture,
    three_identity_cases,
)

_CALLER_PLUGIN_ID = "ai.example.relevance_consumer"
_PROVIDER_ID = "ai.example.relevance_provider"
_OTHER_CAPABILITY_NAME = "fixture.echo"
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

    def test_forged_prepared_or_handler_identity_never_reaches_context_or_callback(self) -> None:
        identity_cases = three_identity_cases(
            RELEVANCE_QUERY_CAPABILITY_NAME, _OTHER_CAPABILITY_NAME
        )
        for preparation_name, request_name, selected_name in identity_cases:
            prepared = _INVOCATION.prepared(
                preparation_capability_name=preparation_name,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            with (
                self.subTest(
                    preparation_name=preparation_name,
                    request_name=request_name,
                    selected_name=selected_name,
                ),
                patch.object(
                    invocation_queries,
                    "_invoke_untyped_prepared_capability_provider",
                ) as raw_invoke,
            ):
                result = invoke_prepared_capability_provider(prepared)

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, _UNSUPPORTED_REASON)
            raw_invoke.assert_not_called()

        handler = MagicMock()
        for request_name, selected_name, handler_name in identity_cases:
            prepared = _INVOCATION.prepared(
                preparation_capability_name=_OTHER_CAPABILITY_NAME,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            reference = ProviderHandlerReference(
                provider_id=_PROVIDER_ID,
                provider_plugin_id=_PROVIDER_ID,
                capability_name=handler_name,
                handler=handler,
            )
            with (
                self.subTest(
                    request_name=request_name,
                    selected_name=selected_name,
                    handler_name=handler_name,
                ),
                patch.object(
                    invocation_membrane,
                    "default_secret_vault_registry",
                ) as vault_registry,
                patch.object(
                    invocation_membrane,
                    "ProviderInvocationContext",
                ) as context_constructor,
            ):
                result = invocation_queries.invoke_provider_handler(
                    preparation=prepared.preparation,
                    request_envelope=prepared.request_envelope,
                    handler_ref=reference,
                    plugin_source_roots=(),
                    vault=None,
                )

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, _UNSUPPORTED_REASON)
            vault_registry.assert_not_called()
            context_constructor.assert_not_called()
        handler.assert_not_called()


if __name__ == "__main__":
    unittest.main()
